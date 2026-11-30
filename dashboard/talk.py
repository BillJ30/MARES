"""Helpers for the Talk to MARES page (kept separate so they can be tested).

Talk to MARES: the voice agent, embedded in the dashboard.

The voice side runs on ElevenLabs. Their agent listens, decides which MARES tool
it needs, calls the hosted MCP server (mcp_server/remote.py on Render) for real
stored news, and speaks the answer. This page only shows ElevenLabs' widget; no
audio passes through Streamlit.

Configuration: set ELEVENLABS_AGENT_ID in Streamlit secrets (or the environment).
An agent ID is not a secret (it is visible in any page that embeds the widget),
but keeping it in configuration lets the agent be swapped without a code change.
Protect the agent itself in ElevenLabs: allowlist this site's domain and cap the
call length.
"""

from __future__ import annotations

import os
import re

import streamlit as st

WIDGET_SCRIPT = "https://unpkg.com/@elevenlabs/convai-widget-embed"
AGENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

NOT_CONFIGURED = (
    "The voice agent isn't switched on here yet (no ElevenLabs agent ID is set). "
    "The rest of the dashboard works, and the code is on GitHub."
)

EXAMPLES = (
    "What's the latest on Nvidia?",
    "Have there been any CEO changes this week?",
    "Has Tesla filed an 8-K recently?",
    "What's happening in the market today?",
)


def agent_id() -> str | None:
    """The configured agent ID, or None if missing or malformed."""
    value = None
    try:
        if "ELEVENLABS_AGENT_ID" in st.secrets:
            value = st.secrets["ELEVENLABS_AGENT_ID"]
    except Exception:  # noqa: BLE001 - no secrets file when running locally or in tests
        pass
    value = (value or os.environ.get("ELEVENLABS_AGENT_ID") or "").strip()
    # The ID is placed inside HTML, so accept only the characters real IDs use.
    return value if AGENT_ID_PATTERN.match(value) else None


def widget_html(agent: str) -> str:
    """The floating ElevenLabs widget, styled to match the dashboard's blue theme.

    It is injected straight into the page (not into an iframe), so the widget
    positions itself in the bottom-right corner over whatever page is open, like
    the chat bubble on a company website. "compact" keeps it a small button until
    someone clicks it.
    """
    if not AGENT_ID_PATTERN.match(agent):
        raise ValueError("invalid agent id")
    return f"""
<elevenlabs-convai
  agent-id="{agent}"
  variant="compact"
  avatar-orb-color-1="#3b82f6"
  avatar-orb-color-2="#0b1b3a"
  action-text="Talk to MARES"
  start-call-text="Start talking"
  end-call-text="End call"
  listening-text="Listening..."
  speaking-text="MARES is speaking"
></elevenlabs-convai>
<script src="{WIDGET_SCRIPT}" async type="text/javascript"></script>
"""


def render_floating_widget() -> bool:
    """Show the voice button on the current page. Returns False if not configured.

    Called once from app.py, which runs for every page, so the button appears
    everywhere. unsafe_allow_javascript is needed to load ElevenLabs' script; the
    only value inserted into the HTML is the agent ID, which agent_id() has
    already restricted to letters, digits, underscores and hyphens.
    """
    agent = agent_id()
    if agent is None:
        return False
    st.html(widget_html(agent), unsafe_allow_javascript=True)
    return True


def talk_link(agent: str) -> str:
    return f"https://elevenlabs.io/app/talk-to?agent_id={agent}"
