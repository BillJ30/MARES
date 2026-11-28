# MARES MCP server: setup

This exposes your live MARES news database to any MCP-aware AI assistant
(Claude Desktop, for example). Once it's connected, you can ask the assistant a
market-news question in a normal chat and it will pull real stories from your
database instead of guessing.

It runs locally (stdio): Claude Desktop starts the server on your own machine and
talks to it directly. Nothing is hosted online, nothing costs money.

## What it exposes

Three tools:

| Tool | What it does |
| --- | --- |
| `search_news(query)` | Meaning-based search across recent news |
| `get_latest_news(ticker)` | Newest stories for one company (e.g. NVDA) |
| `get_filings(ticker, form_type)` | Recent SEC filings for one company |

It connects with your read-only `DASHBOARD_DATABASE_URL`, the same least-privilege
role the public dashboard uses. The assistant can read your news, never change it.

## Step 1: install the dependencies

Open a terminal in your project folder and activate the virtual environment you
already use, then install:

```
pip install -r mcp_server/requirements.txt
```

This adds the `mcp` package. Everything else (psycopg, fastembed) you already have.

## Step 2: check your .env has the read-only URL

The server reads `DASHBOARD_DATABASE_URL` from the `.env` file in your project
root. You set this up in Step 3b, so it should already be there. Open `.env` and
confirm the line exists:

```
DASHBOARD_DATABASE_URL=postgresql://dashboard_reader:...@...supabase.com:5432/postgres
```

No secret gets pasted anywhere else. `.env` is gitignored, so it never leaves your
machine.

## Step 3: test the server on its own (optional but smart)

Before wiring it into Claude Desktop, confirm it starts and can reach the database:

```
python mcp_server/check.py
```

This runs each tool once and prints a few real stories. If you see news, the
server works. If you see a database error, fix the connection first.

## Step 4: connect it to Claude Desktop

Claude Desktop reads a config file that tells it which MCP servers to launch.

1. Open Claude Desktop.
2. Go to **Settings > Developer > Edit Config** (this opens the folder with
   `claude_desktop_config.json`).
3. Open `claude_desktop_config.json` in a text editor.
4. Copy the contents of `mcp_server/claude_desktop_config.example.json` into it.
   If the file already has other servers, just add the `"mares"` block inside the
   existing `"mcpServers"` object.
5. Fix the two paths so they point at **your** machine. The example uses:
   - Python:
     `D:\MarRes\market-news-hub\market-news-hub\.venv\Scripts\python.exe`
   - Server:
     `D:\MarRes\market-news-hub\market-news-hub\mcp_server\server.py`

   Use the `python.exe` inside your `.venv`, not a system Python, so it has the
   installed packages. Note the double backslashes: JSON needs `\\`, not `\`.
6. Save the file and **fully quit and reopen Claude Desktop** (not just close the
   window).

## Step 5: try it

In a new Claude Desktop chat, you should see a tools icon (a small hammer or
slider). Ask something like:

- "Using MARES, what's the latest on Nvidia?"
- "Search MARES for any CEO changes this week."
- "Has Tesla filed an 8-K recently? Use MARES."

Claude will call the tool, your server will query Supabase, and the answer comes
back grounded in your real news, with links.

## Troubleshooting

- **No tools icon / server not listed:** the config path or JSON is wrong. Check
  for single backslashes (must be double) and that the paths exist. Claude
  Desktop has a developer log under Settings > Developer that shows startup
  errors.
- **"No database URL found":** `DASHBOARD_DATABASE_URL` is missing from `.env`, or
  the server can't find `.env`. Run `python mcp_server/check.py` to see the error
  directly.
- **Server starts but returns no news:** confirm the ticker is one of the 98
  Nasdaq-100 companies, and that your ingestion has been running.
