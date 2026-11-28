import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import FakeEmbedder

from newshub import cluster, db
from newshub.models import Company, NewsItem

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "dashboard"))
import chat  # noqa: E402

DB_URL = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB_URL, reason="set TEST_DATABASE_URL to run database tests")

NOW = datetime.now(timezone.utc)


class FakeLLM:
    """Stand-in for the OpenAI client: records the messages and returns a canned answer."""

    def __init__(self, reply="Nvidia named a new COO [1]."):
        self.reply = reply
        self.seen = None
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, model, messages, **kwargs):
        self.seen = messages
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.reply))])


# ---------------------------------------------------------------- pure logic (no DB)

def test_build_messages_has_guardrails_and_numbered_context():
    stories = [
        chat.Story("NVDA", "Nvidia names new COO", "https://x.test/1", NOW, False, 4, ["Reuters", "CNBC"]),
        chat.Story("AAPL", "Apple faces EU probe", "https://x.test/2", NOW, False, 2, ["Bloomberg"]),
    ]
    messages = chat.build_messages("What's new with Nvidia?", stories, today=date(2026, 11, 26))
    assert messages[0]["role"] == "system"
    system = messages[0]["content"].lower()
    assert "only using the numbered stories" in system
    assert "never predict prices" in system
    assert "not a financial adviser" in system
    user = messages[1]["content"]
    assert "[1]" in user and "[2]" in user
    assert "Nvidia names new COO" in user
    assert "What's new with Nvidia?" in user
    assert "26 Nov 2026" in user


def test_broad_questions_get_the_rundown_instruction():
    stories = [chat.Story("MU", "Micron up 7.6%", "https://x.test/1", NOW, False, 3, ["Benzinga"])]
    broad = chat.build_messages("how's the market doing?", stories, broad=True)[1]["content"]
    specific = chat.build_messages("what about Micron?", stories)[1]["content"]
    assert "rundown" in broad and "Do not refuse" in broad
    assert "rundown" not in specific


def test_llm_config_reads_environment(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "secret-key")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    key, base, model = chat.llm_config()
    assert key == "secret-key"
    assert base == chat.DEFAULT_BASE_URL
    assert model == chat.DEFAULT_MODEL


def test_generate_passes_messages_and_returns_text():
    llm = FakeLLM(reply="  Here is the answer.  ")
    out = chat.generate(llm, "some-model", [{"role": "user", "content": "hi"}])
    assert out == "Here is the answer."
    assert llm.seen == [{"role": "user", "content": "hi"}]


# ---------------------------------------------------------------- with the database

@pytest.fixture
def conn():
    c = db.connect(DB_URL)
    c.execute("drop table if exists news_items, ingest_runs, companies cascade")
    c.commit()
    db.apply_schema(c)
    db.upsert_companies(c, [Company("NVDA", "Nvidia"), Company("AAPL", "Apple")])
    items = [
        NewsItem("NVDA", "rss", "Reuters", "Nvidia names new chief operating officer", "https://x.test/1", NOW - timedelta(hours=2)),
        NewsItem("NVDA", "rss", "CNBC", "Nvidia appoints new COO in leadership change", "https://x.test/2", NOW - timedelta(hours=1)),
        NewsItem("AAPL", "rss", "Bloomberg", "Apple faces antitrust probe in Europe", "https://x.test/3", NOW - timedelta(hours=3)),
        NewsItem("NVDA", "rss", "Old Times", "Nvidia names new chief operating officer", "https://x.test/old", NOW - timedelta(days=40)),
    ]
    db.insert_items(c, items)
    cluster.assign_clusters(c, FakeEmbedder(), threshold=0.78)
    yield c
    c.close()


@needs_db
def test_retrieve_finds_relevant_recent_stories(conn):
    stories = chat.retrieve(conn, FakeEmbedder(), "Who is Nvidia's new operating chief?", days=10, k=5)
    assert stories, "expected at least one story"
    assert stories[0].ticker == "NVDA"             # the leadership story is nearest
    assert all(s.published_at > NOW - timedelta(days=10) for s in stories)  # the 40-day-old row is excluded


@needs_db
def test_retrieve_empty_window_returns_nothing(conn):
    assert chat.retrieve(conn, FakeEmbedder(), "anything", days=0, k=5) == []


@needs_db
def test_ask_happy_path_calls_model_and_returns_sources(conn):
    llm = FakeLLM()
    answer, stories = chat.ask(conn, FakeEmbedder(), llm, "m", "What leadership changes at Nvidia?")
    assert answer == "Nvidia named a new COO [1]."
    assert stories and stories[0].ticker == "NVDA"
    # The model was given the stories as numbered context.
    assert "[1]" in llm.seen[1]["content"]


def test_is_broad_distinguishes_vague_from_specific():
    for q in ["what's up in the market?", "anything happening today?", "catch me up", "top news"]:
        assert chat.is_broad(q), q
    for q in ["what happened with Nvidia this week?", "did Intel change its CEO?", "any news on Apple's antitrust case"]:
        assert not chat.is_broad(q), q


@needs_db
def test_broad_question_uses_top_covered_stories(conn, monkeypatch):
    # retrieve_top is used for a broad question; the embedder is never called.
    embedder = FakeEmbedder()
    llm = FakeLLM(reply="Here's the rundown [1].")
    answer, stories = chat.ask(conn, embedder, llm, "m", "what's happening in the market today?")
    assert stories, "broad question should still return stories"
    assert embedder.calls == 0  # no vector search, so the question model was not used


def test_ask_without_matches_skips_the_model(monkeypatch):
    # When retrieval finds nothing, ask() returns the fallback and never calls the model.
    monkeypatch.setattr(chat, "retrieve", lambda *a, **k: [])
    llm = FakeLLM()
    answer, stories = chat.ask(None, FakeEmbedder(), llm, "m", "news about a company we don't track")
    assert answer == chat.NO_NEWS
    assert stories == []
    assert llm.seen is None


# ---------------------------------------------------------------- thinking / speed

def test_thinking_is_off_by_default_and_can_be_left_alone():
    body = chat.thinking_body(0)
    assert body["extra_body"]["google"]["thinking_config"]["thinking_budget"] == 0
    assert chat.thinking_body(-1) is None          # -1 means "use the model's own default"
    assert chat.thinking_body(512)["extra_body"]["google"]["thinking_config"]["thinking_budget"] == 512


class PickyLLM(FakeLLM):
    """Rejects the thinking option once (like a provider that doesn't support it)."""

    def __init__(self):
        super().__init__()
        self.attempts = []

    def _create(self, model, messages, **kwargs):
        self.attempts.append(kwargs.get("extra_body"))
        if kwargs.get("extra_body") is not None:
            err = Exception("Error code: 400 - unknown field")
            err.status_code = 400
            raise err
        return super()._create(model, messages, **kwargs)


def test_generate_retries_without_the_option_if_refused(monkeypatch):
    monkeypatch.setattr(chat, "THINKING_BUDGET", 0)  # force the option on, so the fallback is exercised
    llm = PickyLLM()
    out = chat.generate(llm, "m", [{"role": "user", "content": "hi"}])
    assert out == "Nvidia named a new COO [1]."
    assert len(llm.attempts) == 2                  # first with the option, then without
    assert llm.attempts[0] is not None and llm.attempts[1] is None
