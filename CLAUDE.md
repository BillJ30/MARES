# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

MARES: a news desk for the Nasdaq-100 (98 companies in `config/watchlist.yaml`). Two parts share one Postgres (Supabase + pgvector) database:

- **`newshub/`**: the ingestion job. It collects SEC EDGAR filings, RSS headlines (Google News, Yahoo Finance, company IR feeds) and optional Finnhub news, deduplicates them, tags event types, and groups duplicate stories across outlets using embeddings.
- **`dashboard/`**: a public Streamlit app (front page, companies, market pulse, pipeline health), deployed on Streamlit Community Cloud.

Everything has to stay on free tiers (GitHub Actions, Supabase, Streamlit Cloud, cron-job.org). The job stores only headlines, short summaries and links, never full articles. Roadmap step 4 (summaries, FinBERT tone, Telegram alerts) has not been started.

## Commands

```bash
pip install -r requirements.txt                     # ingestion job
pip install -r dashboard/requirements.txt           # dashboard (also needed for tests/test_dashboard.py)
cp .env.example .env                                # DATABASE_URL, SEC_USER_AGENT, FINNHUB_API_KEY (optional)

python -m newshub.ingest --dry-run                  # fetch and print, no database needed
python -m newshub.ingest                            # fetch, store, embed + cluster
python -m newshub.ingest --sources edgar -v         # one source (edgar,rss,finnhub), with logging
python -m newshub.ingest --all-news                 # ignore news rotation, fetch news for every company
python -m newshub.ingest --skip-clustering          # store without embedding/grouping

python -m newshub.cluster --recluster-days 3 --threshold 0.82   # re-group with stored embeddings (no model)
python -m newshub.tagging --retag-days 60                       # re-apply keyword tags after changing RULES

streamlit run dashboard/app.py

pytest -q                                           # parser/pipeline tests; DB tests skipped
TEST_DATABASE_URL=postgresql://... pytest -q        # plus end-to-end + dashboard tests (needs pgvector)
pytest tests/test_parsers.py::test_name -q          # single test
```

**The DB tests run `drop table ... cascade` on `TEST_DATABASE_URL`.** Never point it at the real Supabase database. CI (`tests.yml`) installs both requirements files and runs on Python 3.12 against the `pgvector/pgvector:pg16` image.

## Architecture

### Ingestion run (`newshub/ingest.py`)
`run()` does the following in order: connect, apply `db/schema.sql`, upsert companies, `_run_edgar` → `_run_rss` → `_run_finnhub`, insert items, prune rows older than `retention_days`, `cluster.assign_clusters`, then write an `ingest_runs` row. The exit code is 1 only when the status is `failed`.

- **Schema has no migrations.** `db/schema.sql` is re-applied on every run (and by `newshub.cluster`), so every statement must be idempotent (`if not exists`, `create or replace view`, `add column if not exists`).
- **Fault isolation is a core rule.** Every per-company/per-feed fetch is wrapped in `try/except` and reported through `Tracker` (`ok`/`fail`/`error`). One failure must never stop the run. Clustering failures are also caught (rollback + error) so saved news survives. `Tracker.status` is `ok`, `partial` (any failure or error) or `failed` (zero successful requests).
- **News rotation:** EDGAR is checked for every company on every run. RSS/Finnhub only cover a slice chosen by `news_batch()` from `news_batch_size` and the current time slot. `RUN_INTERVAL_SECONDS` (10 min) must match the trigger cadence. Some comments/docstrings still say "15 minutes" or "batches of 25", which are stale.
- **Scheduling:** cron-job.org calls the GitHub `workflow_dispatch` API every 10 minutes. The `schedule:` cron in `ingest.yml` is only a backup because GitHub's scheduler is unreliable. The workflow caches the fastembed model in `.cache/fastembed`.

### Sources (`newshub/sources/`)
Each source has a thin HTTP client class (`EdgarClient`, `RssClient`, `FinnhubClient`) and pure `parse_*` functions that turn raw JSON/XML into `NewsItem`s. Tests run the parsers on fixtures in `tests/fixtures/` and swap clients through the `Clients` dataclass (`FakeEdgar`, `FakeRss`, `FakeFinnhub`, plus `FakeEmbedder` in `tests/conftest.py`). Keep that split. A new source also needs to be added to `ALL_SOURCES`, `Clients`/`build_clients`, and the `news_items.source` check constraint (which, since the schema is re-applied rather than migrated, needs an idempotent drop/re-add).

- **EDGAR:** CIKs are resolved once from the SEC ticker map and cached in `companies.cik` (or set with `cik:` in the watchlist). 8-K item codes map to titles and tags via `ITEM_DESCRIPTIONS` / `ITEM_TAGS` in `edgar.py`. Requires `SEC_USER_AGENT` (name + email). Without it, EDGAR is skipped with an error. Stay under 10 req/s (`http.RateLimiter`). Foreign issuers use 6-K/20-F/40-F.
- **Tagging (`tagging.py`):** RSS/Finnhub headlines get keyword-regex tags from `RULES`, always including `news`. Tag names intentionally match the EDGAR item tags so one filter covers filings and news. `holdings` marks auto-generated fund-position reports, which the dashboard hides by default (`queries.HIDDEN_BY_DEFAULT`). If you add a tag, also add it to `dashboard/queries.EVENT_TAGS`.

### Dedup and story clustering
- **Exact dedup:** uniqueness is `(ticker, url_hash)`, where `url_hash` is sha256 of `text.normalize_url` (lowercased host, `utm_*`-style params stripped, no fragment or trailing slash). Inserts use `on conflict do nothing`.
- **Story clustering (`cluster.py`, `embeddings.py`):** rows with `embedding is null` are embedded with `all-MiniLM-L6-v2` via fastembed (384-dim, normalised, so dot product = cosine). Candidates for the same tickers and time window are loaded in **one** query and compared in numpy in memory. The DB is in Ireland and the runner in the US, so per-row round trips are avoided on purpose. If similarity ≥ `cluster_threshold` within `cluster_window_hours`, the item takes the matched `cluster_id`. Otherwise `cluster_id = its own id`. SEC filings are embedded but always stay in their own cluster. The `story_clusters` view aggregates per cluster.

### Database (`newshub/db.py`, `db/`)
- psycopg 3 with `prepare_threshold=None`, because Supabase's PgBouncer pooler doesn't support prepared statements. Use the Supabase **Session pooler** URL (the direct connection is IPv6-only and unreachable from GitHub runners). `connect()` sets `search_path to public, extensions` because pgvector lives in the `extensions` schema.
- Row level security is enabled with no policies, on purpose, to block Supabase's public REST API. The job connects as the table owner. The dashboard connects as `dashboard_reader` (`db/dashboard_role.sql`, run once by hand): select-only grants plus read policies. If the dashboard needs a new table or view, add a grant (and a policy for tables) there. Views use `security_invoker = true`.
- All `published_at` timestamps are timezone-aware UTC.

### Dashboard (`dashboard/`)
- `app.py` uses `st.navigation` over `page_*.py`. Modules import each other as top-level names (`import queries`, `import ui`). `queries.py` adds the repo root to `sys.path` to reuse `newshub.db`.
- All SQL lives in `queries.py`, is read-only, and is cached with `st.cache_data(ttl=120)`. The DB URL comes from Streamlit secrets, then the env/`.env` (`DASHBOARD_DATABASE_URL` takes precedence over `DATABASE_URL`).
- Rendering helpers and HTML escaping (`ui.esc`) are in `ui.py`, and styles are in `style.css` plus `.streamlit/config.toml` (dark theme). Escape any DB text injected with `unsafe_allow_html`.
- `tests/test_dashboard.py` fills a test DB through `run()` with fakes and renders every page with `streamlit.testing`. Add new pages to its `PAGES` list.

## Config
`config/watchlist.yaml` holds `settings` (lookback/retention days, `news_batch_size`, `cluster_threshold`, `cluster_window_hours`, `sec_forms`), `rss_templates` (with `{query}`/`{ticker}` placeholders), and `companies` (ticker, name, optional `cik`, `news_query`, `feeds`). Tickers that YAML would misread (`"ON"`, `"NO"`) must be quoted. The loader raises an error on non-string tickers and on duplicates. Secrets come only from env / `.env` (`newshub/config.py`).
