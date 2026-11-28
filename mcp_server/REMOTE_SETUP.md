# MARES MCP server: hosted (online) setup

This puts the MCP server online so an AI assistant anywhere can connect to MARES,
not just your own machine. It's also the same service your voice agent will call
on Sunday, so this one deploy does double duty.

Host: Render (free). Transport: Streamable HTTP. Auth: a secret token.

The local server (`server.py`) and this hosted one (`remote.py`) share the exact
same three tools. The hosted one just adds internet transport and the token check.

## How it's protected

The endpoint is guarded by a secret token. Anyone connecting must present it, as
either a header or a `?token=` in the URL. Without it they get 401. The server
also only ever uses your read-only database role, so even a leaked token can read
news, never change anything.

## Step 1: push the code to GitHub

Extract this step's zip into your repo and push, so Render can see `remote.py`,
`render.yaml`, and the updated `mcp_server/requirements.txt`.

## Step 2: create the service on Render

1. Go to https://render.com and sign in with GitHub (free, no card).
2. Click **New > Web Service**, then pick your **MARES** repo.
3. Render should read `render.yaml` and pre-fill most fields. If it doesn't, set
   these by hand:
   - **Runtime:** Python
   - **Build command:** `pip install -r mcp_server/requirements.txt`
   - **Start command:** `python mcp_server/remote.py`
   - **Health check path:** `/health`
   - **Instance type:** Free
4. Before clicking create, open **Environment** and add:
   - `DASHBOARD_DATABASE_URL` = your read-only connection string (the same one in
     your `.env`). Paste it here in Render, not into any file.
   - `MARES_MCP_TOKEN` = leave it if Render generated one, or generate your own
     with `python mcp_server/gen_token.py` and paste it.
   - `PYTHON_VERSION` = `3.12.7`
5. Click **Create Web Service**. The first build takes a few minutes (it installs
   the embedding model's libraries).

When it's live, Render gives you a URL like `https://mares-mcp.onrender.com`.

## Step 3: get your token and build the connector URL

1. In Render, open your service, go to **Environment**, and copy the value of
   `MARES_MCP_TOKEN`.
2. Your connector URL is the service URL, plus `/mcp`, plus the token:

   ```
   https://mares-mcp.onrender.com/mcp?token=YOUR_TOKEN_HERE
   ```

Treat that whole URL like a password. Anyone with it can query your news.

## Step 4: quick check

Open the health URL in a browser: `https://mares-mcp.onrender.com/health`. You
should see `{"status":"ok"}`. That confirms the service is up.

## Step 5: connect an assistant

In Claude (Desktop or web, Settings > Connectors > Add custom connector), add a
remote MCP server and paste your connector URL from Step 3. Once it connects
you'll see the three MARES tools, and you can ask the same questions as the local
version, from anywhere.

## Two things to know about the free tier

- **It sleeps.** Render's free service spins down after about 15 minutes of no
  traffic, so the first request after a nap takes 30 to 60 seconds to wake up
  (and the first search also downloads the embedding model). You can keep it warm
  by pointing your existing cron-job.org at the `/health` URL every 10 minutes,
  the same trick you used for the dashboard.
- **Memory is tight.** The free box has 512 MB. The two database tools
  (`get_latest_news`, `get_filings`) are light and always fine. `search_news`
  loads the embedding model, which is close to the limit. If search ever errors
  out, the fix is a bigger instance, but the local server has no such limit, so
  keep that as your backup for demos.
