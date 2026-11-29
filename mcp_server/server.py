"""MARES MCP server: lets any MCP-aware AI assistant (Claude Desktop, etc.)
query the live MARES news database during a normal conversation.

This is the same "brain" as the Ask MARES chat, exposed through a second door.
Where the dashboard chat retrieves stories and then writes the answer itself,
here the AI assistant on the other end does the writing. This server's only job
is to hand back real, stored news so the assistant answers from facts instead of
guessing.

Transport: stdio. Claude Desktop launches this file as a subprocess and talks to
it over stdin/stdout, so nothing is hosted online and nothing costs money.

Three tools are exposed:
  - search_news(query)              : meaning-based search across recent news
  - get_latest_news(ticker)         : newest stories for one company
  - get_filings(ticker, form_type)  : recent SEC filings for one company

The database connection should be the READ-ONLY dashboard role (least privilege):
set MARES_DATABASE_URL to the DASHBOARD_DATABASE_URL you already created. If that
is not set, DATABASE_URL is used as a fallback.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

# Make the newshub package importable no matter where the server is launched from.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from newshub import db  # noqa: E402
from newshub.embeddings import FastEmbedder  # noqa: E402

# Reuse the dashboard's vector search so search_news behaves exactly like the chat.
sys.path.insert(0, str(ROOT / "dashboard"))
import chat  # noqa: E402

mcp = FastMCP("mares")

# Load a .env next to the repo if one is present, so the user can keep the
# database URL in a file instead of exporting it by hand every time.
try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except Exception:  # noqa: BLE001 - python-dotenv is optional
    pass


def _database_url() -> str:
    # Prefer the read-only role. DASHBOARD_DATABASE_URL already lives in the
    # project's .env, so the server works with no extra setup; MARES_DATABASE_URL
    # is an optional override, and DATABASE_URL (read-write) is the last resort.
    url = (
        os.environ.get("MARES_DATABASE_URL")
        or os.environ.get("DASHBOARD_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
    )
    if not url:
        raise RuntimeError(
            "No database URL found. Set DASHBOARD_DATABASE_URL (your read-only role) "
            "in the project's .env file, or export MARES_DATABASE_URL."
        )
    return url


# One connection and one embedder per process, created on first use. The embedder
# loads a ~90 MB model the first time it runs, so we only pay that once.
_conn = None
_embedder: FastEmbedder | None = None


def _get_conn():
    """Return a live connection, reconnecting if the pooler dropped the last one."""
    global _conn
    if _conn is not None:
        try:
            _conn.execute("select 1")
            return _conn
        except Exception:  # noqa: BLE001 - connection went stale; rebuild it
            try:
                _conn.close()
            except Exception:  # noqa: BLE001
                pass
            _conn = None
    conn = db.connect(_database_url())
    # Autocommit: every query ends its own transaction straight away. Without it,
    # the first query opens a transaction that this long-lived connection never
    # closes, holding a read lock on news_items for as long as the server is awake
    # and blocking the ingest job's schema step (it timed out after 2 minutes).
    conn.autocommit = True
    _conn = conn
    return _conn


def _get_embedder() -> FastEmbedder:
    global _embedder
    if _embedder is None:
        _embedder = FastEmbedder()
    return _embedder


# ---- formatting -----------------------------------------------------------

def _fmt_when(when: datetime) -> str:
    return when.strftime("%d %b %Y") if when else "date unknown"


def _fmt_stories(stories) -> str:
    """Render chat.Story objects as a numbered, link-carrying list."""
    if not stories:
        return "No matching news is stored for that right now."
    lines = []
    for i, s in enumerate(stories, start=1):
        kind = "SEC filing" if s.is_filing else f"{s.articles} article(s), {len(s.sources)} source(s)"
        src = ", ".join(s.sources) if s.sources else "unknown source"
        lines.append(
            f"[{i}] {s.title}\n"
            f"    {s.ticker} | {_fmt_when(s.published_at)} | {kind}\n"
            f"    sources: {src}\n"
            f"    link: {s.url}"
        )
    return "\n\n".join(lines)


# ---- tools ----------------------------------------------------------------

@mcp.tool()
def search_news(query: str, days: int = 10, limit: int = 8) -> str:
    """Search recent US market news by meaning (not just keywords).

    Use this for topic or event questions like "CEO changes this week",
    "layoffs in tech", or "anything about chip export rules". Results are the
    stored stories closest in meaning to the query, each with its source and a
    link back to the original article.

    Args:
        query: What to look for, in plain language.
        days: How many days back to search (default 10).
        limit: Maximum number of stories to return (default 8, max 20).
    """
    limit = max(1, min(limit, 20))
    conn = _get_conn()
    stories = chat.retrieve(conn, _get_embedder(), query, days=days, k=limit)
    return _fmt_stories(stories)


LATEST_SQL = """
with items as (
    select coalesce(cluster_id, id) as story_id, ticker, source, source_name,
           title, url, published_at
    from news_items
    where ticker = %(ticker)s
      and published_at > now() - make_interval(days => %(days)s)
)
select story_id, ticker,
       0.0                                               as distance,
       (array_agg(title order by published_at desc))[1]  as title,
       (array_agg(url order by published_at desc))[1]    as url,
       max(published_at)                                 as published_at,
       bool_or(source = 'sec_edgar')                     as is_filing,
       count(*)                                          as articles,
       array_agg(distinct source_name)                   as sources
from items
group by story_id, ticker
order by max(published_at) desc
limit %(limit)s
"""


@mcp.tool()
def get_latest_news(ticker: str, days: int = 14, limit: int = 10) -> str:
    """Get the newest stored news for one company, most recent first.

    Use this when the question names a specific company, like "what's the latest
    on Nvidia" or "recent news for AAPL". Pass the stock ticker (NVDA, AAPL,
    MSFT). Duplicate articles about the same event are grouped into one story.

    Args:
        ticker: Stock ticker of a Nasdaq-100 company (e.g. NVDA).
        days: How many days back to look (default 14).
        limit: Maximum number of stories to return (default 10, max 20).
    """
    limit = max(1, min(limit, 20))
    ticker = ticker.strip().upper()
    conn = _get_conn()
    rows = conn.execute(LATEST_SQL, {"ticker": ticker, "days": days, "limit": limit}).fetchall()
    stories = chat._to_stories(rows)
    if not stories:
        return f"No news stored for {ticker} in the last {days} days. Check the ticker is in the Nasdaq-100."
    return _fmt_stories(stories)


FILINGS_SQL = """
select title, url, published_at, form_type, sec_items
from news_items
where ticker = %(ticker)s
  and source = 'sec_edgar'
  and (%(form_type)s::text is null or form_type = %(form_type)s)
order by published_at desc
limit %(limit)s
"""


@mcp.tool()
def get_filings(ticker: str, form_type: str = "", limit: int = 10) -> str:
    """Get recent SEC filings for one company (8-K, 10-Q, 10-K, etc.).

    Use this for regulatory-filing questions like "has Tesla filed an 8-K
    lately" or "show me Apple's recent filings". An 8-K is a material-event
    report (leadership changes, earnings, mergers); 10-Q is quarterly, 10-K is
    annual.

    Args:
        ticker: Stock ticker of a Nasdaq-100 company (e.g. TSLA).
        form_type: Optional filter such as "8-K". Leave empty for all forms.
        limit: Maximum number of filings to return (default 10, max 20).
    """
    limit = max(1, min(limit, 20))
    ticker = ticker.strip().upper()
    form = form_type.strip().upper() or None
    conn = _get_conn()
    rows = conn.execute(
        FILINGS_SQL, {"ticker": ticker, "form_type": form, "limit": limit}
    ).fetchall()
    if not rows:
        extra = f" of type {form}" if form else ""
        return f"No SEC filings{extra} stored for {ticker}. Check the ticker is in the Nasdaq-100."
    lines = []
    for i, (title, url, published, form_type_val, sec_items) in enumerate(rows, start=1):
        items = f" | items: {', '.join(sec_items)}" if sec_items else ""
        lines.append(
            f"[{i}] {form_type_val or 'filing'} | {_fmt_when(published)}{items}\n"
            f"    {title}\n"
            f"    link: {url}"
        )
    return "\n\n".join(lines)


if __name__ == "__main__":
    # Default transport is stdio: Claude Desktop runs this file and talks to it
    # over stdin/stdout.
    mcp.run()
