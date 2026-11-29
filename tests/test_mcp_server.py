"""Tests for the MCP server that need no live database.

They check that the tools are registered, that story formatting carries the
links, and that the ticker tools build and shape results correctly with a fake
connection standing in for Postgres.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

import server  # noqa: E402


class FakeCursorResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class FakeConn:
    """Returns canned rows for any query; records the params it was given."""

    def __init__(self, rows):
        self._rows = rows
        self.last_params = None

    def execute(self, _sql, params=None):
        self.last_params = params
        return FakeCursorResult(self._rows)


def _latest_row(ticker="NVDA", title="Nvidia reinstates CEO"):
    # Shape matches chat._to_stories: (story_id, ticker, dist, title, url,
    # published, is_filing, articles, sources).
    when = datetime(2026, 11, 27, tzinfo=timezone.utc)
    return (1, ticker, 0.0, title, "https://example.com/story", when, False, 3,
            ["Google News: Reuters", "Yahoo Finance"])


def test_tools_are_registered():
    names = {t.name for t in server.mcp._tool_manager.list_tools()}
    assert {"search_news", "get_latest_news", "get_filings"} <= names


def test_format_carries_links_and_sources():
    stories = server.chat._to_stories([_latest_row()])
    out = server._fmt_stories(stories)
    assert "Nvidia reinstates CEO" in out
    assert "https://example.com/story" in out
    assert "Reuters" in out  # the "Google News: " prefix is stripped by _to_stories


def test_format_handles_no_stories():
    assert "No matching news" in server._fmt_stories([])


def test_get_latest_news_uppercases_ticker_and_formats(monkeypatch):
    conn = FakeConn([_latest_row()])
    monkeypatch.setattr(server, "_get_conn", lambda: conn)
    out = server.get_latest_news("nvda", days=14, limit=5)
    assert conn.last_params["ticker"] == "NVDA"  # lowercased input is normalised
    assert conn.last_params["limit"] == 5
    assert "Nvidia reinstates CEO" in out


def test_get_latest_news_empty_is_helpful(monkeypatch):
    monkeypatch.setattr(server, "_get_conn", lambda: FakeConn([]))
    out = server.get_latest_news("ZZZZ")
    assert "No news stored for ZZZZ" in out


def test_limit_is_capped(monkeypatch):
    conn = FakeConn([_latest_row()])
    monkeypatch.setattr(server, "_get_conn", lambda: conn)
    server.get_latest_news("AAPL", limit=999)
    assert conn.last_params["limit"] == 20  # capped at 20


def test_get_filings_filters_by_form(monkeypatch):
    when = datetime(2026, 11, 26, tzinfo=timezone.utc)
    rows = [("Apple 8-K filing", "https://example.com/8k", when, "8-K", ["2.02", "9.01"])]
    conn = FakeConn(rows)
    monkeypatch.setattr(server, "_get_conn", lambda: conn)
    out = server.get_filings("aapl", form_type="8-k", limit=3)
    assert conn.last_params["ticker"] == "AAPL"
    assert conn.last_params["form_type"] == "8-K"  # normalised to upper
    assert "8-K" in out
    assert "2.02" in out
    assert "https://example.com/8k" in out


def _run_asgi(app, scope):
    """Drive an ASGI app once and collect the response status and body."""
    import asyncio

    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    async def go():
        await app(scope, receive, send)

    asyncio.run(go())
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, body


def _http_scope(path="/mcp", headers=None, query=b""):
    return {"type": "http", "path": path, "query_string": query, "headers": headers or []}


def test_token_gate_health_is_open():
    from server import mcp  # a real inner app to wrap
    import remote

    gate = remote.TokenGate(mcp.streamable_http_app(), "secret")
    status, body = _run_asgi(gate, _http_scope(path="/health"))
    assert status == 200 and b"ok" in body


def test_token_gate_blocks_without_token():
    import remote

    async def inner(scope, receive, send):  # should never be reached
        raise AssertionError("inner app called despite missing token")

    gate = remote.TokenGate(inner, "secret")
    status, body = _run_asgi(gate, _http_scope())
    assert status == 401 and b"unauthorized" in body


def test_token_gate_accepts_query_and_header():
    import remote

    reached = {"n": 0}

    async def inner(scope, receive, send):
        reached["n"] += 1
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"through"})

    gate = remote.TokenGate(inner, "secret")
    s1, b1 = _run_asgi(gate, _http_scope(query=b"token=secret"))
    s2, b2 = _run_asgi(gate, _http_scope(headers=[(b"authorization", b"Bearer secret")]))
    assert s1 == 200 and b1 == b"through"
    assert s2 == 200 and b2 == b"through"
    assert reached["n"] == 2


def test_search_news_uses_retrieve(monkeypatch):
    sentinel = [server.chat.Story("NVDA", "A story", "https://example.com/s",
                                   datetime(2026, 11, 27, tzinfo=timezone.utc), False, 2, ["Reuters"])]
    monkeypatch.setattr(server, "_get_conn", lambda: object())
    monkeypatch.setattr(server, "_get_embedder", lambda: object())
    monkeypatch.setattr(server.chat, "retrieve", lambda *a, **k: sentinel)
    out = server.search_news("chip exports", days=10, limit=4)
    assert "A story" in out
    assert "https://example.com/s" in out


def test_connection_uses_autocommit(monkeypatch):
    """A long-lived connection must not hold a transaction (and its locks) open."""

    class Conn:
        autocommit = False

        def execute(self, *_a, **_k):
            return None

    monkeypatch.setattr(server, "_conn", None)
    monkeypatch.setattr(server, "_database_url", lambda: "postgresql://example")
    monkeypatch.setattr(server.db, "connect", lambda _url: Conn())
    conn = server._get_conn()
    assert conn.autocommit is True
    monkeypatch.setattr(server, "_conn", None)
