"""Quick self-test for the MARES MCP server, run outside Claude Desktop.

It calls each tool once against your live database and prints the result, so you
can confirm the server works before wiring it into Claude Desktop.

    python mcp_server/check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import server  # noqa: E402  (the MCP server module next to this file)


def main() -> int:
    print("Checking MARES MCP server...\n")
    try:
        server._get_conn()
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED to connect to the database: {exc}")
        return 1
    print("Database connection: OK\n")

    print("search_news('CEO change'):")
    print(server.search_news("CEO change", days=30, limit=3))
    print("\n" + "-" * 60 + "\n")

    print("get_latest_news('NVDA'):")
    print(server.get_latest_news("NVDA", days=30, limit=3))
    print("\n" + "-" * 60 + "\n")

    print("get_filings('AAPL'):")
    print(server.get_filings("AAPL", limit=3))
    print("\nAll three tools ran. If you saw news above, the server is ready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
