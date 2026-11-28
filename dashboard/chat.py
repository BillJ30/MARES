"""The "Ask MARES" chat: retrieval-augmented answers from the stored news.

How a question is answered:
  1. Embed the question with the same model used for the headlines (so the
     vectors are comparable).
  2. Ask pgvector for the nearest stored stories, within a recent time window.
  3. Hand ONLY those stories to the language model and have it answer from them.
  4. If nothing relevant is stored, say so without calling the model (saves quota).

The model never sees anything beyond the retrieved stories, so it cannot invent
news. The system prompt also forbids price predictions and buy/sell advice.

The language model is reached through an OpenAI-compatible endpoint, so the same
code works with Google Gemini (the default), Groq, or any compatible provider by
changing LLM_BASE_URL and LLM_MODEL.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from newshub.embeddings import to_pgvector  # noqa: E402

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
DEFAULT_MODEL = "gemini-flash-lite-latest"  # alias for the current fast "lite" Flash model
# Newer Gemini Flash models "think" before answering, which took about two minutes
# for a three sentence summary. Thinking is turned off by default: these answers are
# summaries of supplied text, not hard reasoning. Set LLM_THINKING_BUDGET=-1 to leave
# the model's own default alone, or to a token count to allow some thinking.
THINKING_BUDGET = int(os.environ.get("LLM_THINKING_BUDGET", "-1"))
REQUEST_TIMEOUT = 60  # seconds

RETRIEVE_DAYS = 10
RETRIEVE_POOL = 40   # nearest articles pulled before collapsing to stories
RETRIEVE_K = 8       # stories handed to the model

SYSTEM_PROMPT = """You are MARES, an assistant that answers questions about recent US stock market news.

Rules you must follow:
- Answer ONLY using the numbered stories provided in the user's message. Treat them as your only knowledge.
- If the stories do not contain what is needed to answer, say you do not have news on that and suggest the person check the dashboard. Do not use any outside knowledge.
- Cite the stories you use by their number in square brackets, like [1] or [2, 3].
- Never predict prices or price direction. Never give buy, sell, hold or any financial advice. If asked for advice, say you only summarise news and are not a financial adviser.
- Be concise: three or four sentences, plain language. No preamble.
- The stories are public news headlines and filings. Report what they say; do not speculate beyond them."""

NO_NEWS = (
    "I don't have any recent news stored on that. Try a company in the Nasdaq-100, "
    "or browse the dashboard for the latest stories."
)
NOT_CONFIGURED = (
    "The chat isn't switched on here yet (no language-model key is set). "
    "The rest of the dashboard works, and the code is on GitHub."
)

RETRIEVE_SQL = """
with ranked as (
    select coalesce(cluster_id, id) as story_id, ticker, source, source_name,
           title, url, published_at,
           embedding <=> %(vec)s::vector as distance
    from news_items
    where embedding is not null
      and published_at > now() - make_interval(days => %(days)s)
    order by embedding <=> %(vec)s::vector
    limit %(pool)s
)
select story_id, ticker,
       min(distance)                                   as distance,
       (array_agg(title order by distance))[1]          as title,
       (array_agg(url order by distance))[1]            as url,
       (array_agg(published_at order by distance))[1]   as published_at,
       bool_or(source = 'sec_edgar')                    as is_filing,
       count(*)                                         as articles,
       array_agg(distinct source_name)                  as sources
from ranked
group by story_id, ticker
order by distance
limit %(k)s
"""


@dataclass
class Story:
    ticker: str
    title: str
    url: str
    published_at: datetime
    is_filing: bool
    articles: int
    sources: list[str]


def llm_config() -> tuple[str | None, str, str]:
    """(api_key, base_url, model) from Streamlit secrets or the environment."""
    key = base = model = None
    try:
        import streamlit as st

        if "LLM_API_KEY" in st.secrets:
            key = st.secrets["LLM_API_KEY"]
        base = st.secrets.get("LLM_BASE_URL")
        model = st.secrets.get("LLM_MODEL")
    except Exception:  # noqa: BLE001 - no secrets file when running locally or in tests
        pass
    key = key or os.environ.get("LLM_API_KEY")
    base = base or os.environ.get("LLM_BASE_URL") or DEFAULT_BASE_URL
    model = model or os.environ.get("LLM_MODEL") or DEFAULT_MODEL
    return key, base, model


def _to_stories(rows) -> list[Story]:
    out = []
    for _story_id, ticker, _dist, title, url, published, is_filing, articles, sources in rows:
        out.append(Story(ticker, title, url, published, is_filing, articles, [s.split(": ", 1)[-1] for s in sources]))
    return out


def retrieve(conn, embedder, question: str, days: int = RETRIEVE_DAYS, k: int = RETRIEVE_K) -> list[Story]:
    """Vector search: the stored stories closest in meaning to the question."""
    vec = to_pgvector(embedder.embed([question])[0])
    rows = conn.execute(RETRIEVE_SQL, {"vec": vec, "days": days, "pool": RETRIEVE_POOL, "k": k}).fetchall()
    return _to_stories(rows)


# A broad question ("what's up in the market?") has no specific words to match on,
# so vector search does poorly. These hints catch that case; then we answer from
# the biggest stories instead (the ones the most outlets covered).
BROAD_HINTS = (
    "market", "happening", "going on", "what's up", "whats up", "what is up",
    "anything", "latest", "today", "overview", "big news", "top news", "headlines",
    "what's new", "whats new", "catch me up", "rundown", "summary",
)


def is_broad(question: str) -> bool:
    q = question.lower()
    return len(q.split()) <= 8 and any(h in q for h in BROAD_HINTS)


TOP_SQL = """
with items as (
    select coalesce(cluster_id, id) as story_id, ticker, source_name, title, url, published_at
    from news_items
    where source <> 'sec_edgar'
      and not ('holdings' = any(tags))
      and published_at > now() - make_interval(days => %(days)s)
)
select story_id, ticker,
       0.0                                            as distance,
       (array_agg(title order by published_at desc))[1] as title,
       (array_agg(url order by published_at desc))[1]   as url,
       max(published_at)                               as published_at,
       false                                           as is_filing,
       count(*)                                        as articles,
       array_agg(distinct source_name)                 as sources
from items
group by story_id, ticker
order by count(distinct source_name) desc, max(published_at) desc
limit %(k)s
"""


def retrieve_top(conn, days: int = 2, k: int = RETRIEVE_K) -> list[Story]:
    """The most-covered recent stories, for broad 'what's happening' questions."""
    rows = conn.execute(TOP_SQL, {"days": days, "k": k}).fetchall()
    return _to_stories(rows)


BROAD_INSTRUCTION = (
    "This is a general question about the market. The stories below are the most covered news right now, "
    "so treat them as the answer: give a short rundown of the main things happening, citing each story you use. "
    "Do not refuse because the stories are about individual companies; that is what the market news is. "
    "Do not describe the overall market's direction beyond what the stories themselves say."
)


def build_messages(question: str, stories: list[Story], today: date | None = None, broad: bool = False) -> list[dict]:
    today = today or datetime.now(timezone.utc).date()
    lines = []
    for i, s in enumerate(stories, start=1):
        kind = "SEC filing" if s.is_filing else f"{s.articles} article(s), {len(s.sources)} source(s)"
        when = s.published_at.strftime("%d %b %Y")
        lines.append(f"[{i}] ({s.ticker}, {when}, {kind}) {s.title}")
    context = "\n".join(lines)
    user = (
        f"Today is {today:%d %b %Y}.\n\n"
        f"Stories you may use:\n{context}\n\n"
        + (f"{BROAD_INSTRUCTION}\n\n" if broad else "")
        + f"Question: {question}"
    )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def thinking_body(budget: int = THINKING_BUDGET) -> dict | None:
    """Google's OpenAI-compatible endpoint takes its own options under a nested extra_body."""
    if budget < 0:
        return None
    return {"extra_body": {"google": {"thinking_config": {"thinking_budget": budget, "include_thoughts": False}}}}


def _rejected_the_option(exc: Exception) -> bool:
    return getattr(exc, "status_code", None) == 400 or "BadRequest" in type(exc).__name__


def generate(client, model: str, messages: list[dict]) -> str:
    """Ask the model, with thinking turned off. Retries once plainly if the option is refused."""
    kwargs = {"model": model, "messages": messages, "temperature": 0.2, "max_tokens": 400}
    extra = thinking_body(THINKING_BUDGET)
    try:
        resp = client.chat.completions.create(**kwargs, extra_body=extra) if extra else client.chat.completions.create(**kwargs)
    except Exception as exc:  # noqa: BLE001
        if extra is None or not _rejected_the_option(exc):
            raise
        resp = client.chat.completions.create(**kwargs)
    return (resp.choices[0].message.content or "").strip()


def ask(conn, embedder, client, model: str, question: str) -> tuple[str, list[Story]]:
    """Return (answer, stories_used). Skips the model when nothing relevant is found."""
    question = question.strip()
    if not question:
        return "Ask me about recent news for a Nasdaq-100 company.", []
    broad = is_broad(question)
    if broad:
        # Lead with the biggest recent stories; fall back to vector search if the
        # last couple of days are quiet (e.g. a weekend).
        stories = retrieve_top(conn) or retrieve(conn, embedder, question)
    else:
        stories = retrieve(conn, embedder, question)
    if not stories:
        return NO_NEWS, []
    answer = generate(client, model, build_messages(question, stories, broad=broad))
    return answer, stories
