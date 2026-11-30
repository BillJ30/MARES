"""Tests for the voice agent: the floating button (every page) and the Talk page."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

DASHBOARD = Path(__file__).resolve().parent.parent / "dashboard"
sys.path.insert(0, str(DASHBOARD))
streamlit_testing = pytest.importorskip("streamlit.testing.v1", reason="dashboard requirements not installed")

GOOD_ID = "agent_01abcdEFGH2345"


def _set_agent(monkeypatch, agent_id):
    if agent_id is None:
        monkeypatch.delenv("ELEVENLABS_AGENT_ID", raising=False)
    else:
        monkeypatch.setenv("ELEVENLABS_AGENT_ID", agent_id)


def _run_page(monkeypatch, agent_id):
    _set_agent(monkeypatch, agent_id)
    at = streamlit_testing.AppTest.from_file(str(DASHBOARD / "page_talk.py"), default_timeout=30).run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def _floating_app():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path.cwd() / "dashboard"))
    import talk

    talk.render_floating_widget()


def _run_floating(monkeypatch, agent_id):
    _set_agent(monkeypatch, agent_id)
    at = streamlit_testing.AppTest.from_function(_floating_app, default_timeout=30).run()
    assert not at.exception, [e.value for e in at.exception]
    return [el for el in at.get("html")]


# ---- the floating button --------------------------------------------------

def test_floating_button_added_when_configured(monkeypatch):
    htmls = _run_floating(monkeypatch, GOOD_ID)
    assert len(htmls) == 1
    body = htmls[0].proto.body
    assert htmls[0].proto.unsafe_allow_javascript is True
    assert f'"agent-id": "{GOOD_ID}"' in body
    assert '"variant": "compact"' in body
    assert "<elevenlabs-convai" not in body  # the tag itself would be stripped by st.html's sanitiser


def test_floating_button_absent_without_agent(monkeypatch):
    assert _run_floating(monkeypatch, None) == []


def test_floating_button_absent_for_malformed_id(monkeypatch):
    assert _run_floating(monkeypatch, 'abc"><script>alert(1)</script>') == []


def test_widget_html_has_no_page_wide_styles():
    import talk

    html = talk.widget_html(GOOD_ID)
    assert "<style" not in html  # it is injected into the real page, so it must not restyle it
    assert talk.WIDGET_SCRIPT in html
    assert 'createElement("elevenlabs-convai")' in html


def test_widget_html_rejects_bad_ids():
    import talk

    with pytest.raises(ValueError):
        talk.widget_html('x" onload="evil')


# ---- the Talk to MARES page -----------------------------------------------

def test_page_without_agent_shows_not_configured(monkeypatch):
    at = _run_page(monkeypatch, None)
    assert any("isn't switched on" in i.value for i in at.info)


def test_page_points_to_corner_button_and_fallback(monkeypatch):
    at = _run_page(monkeypatch, GOOD_ID)
    text = " ".join(m.value for m in at.markdown)
    assert "bottom-right corner" in text
    assert f"talk-to?agent_id={GOOD_ID}" in text
    assert "What's the latest on Nvidia?" in text
