"""Talk to MARES page: how the voice agent works. The button itself floats on every page (see app.py)."""

import streamlit as st

import talk
import ui

ui.page_head(
    "Talk to MARES",
    "Ask out loud",
    "Speak a question and MARES answers from the news it has collected. "
    "It looks up stories and SEC filings live, then reads you a short summary.",
)

agent = talk.agent_id()

if agent is None:
    st.info(talk.NOT_CONFIGURED)
else:
    left, right = st.columns([3, 2], gap="large")
    with left:
        ui.section("Start a call")
        st.markdown(
            '<div class="side-note">Press the <b>Talk to MARES</b> button in the bottom-right corner '
            "and allow your microphone. The button is on every page, so you can ask while you browse. "
            "Calls end automatically after a short time.</div>",
            unsafe_allow_html=True,
        )
        ui.section("Try asking")
        for q in talk.EXAMPLES:
            st.markdown(f"- {q}")
        st.markdown(f"Button not showing? [Talk to MARES on ElevenLabs]({talk.talk_link(agent)})")
    with right:
        ui.section("How it works")
        st.markdown(
            "1. ElevenLabs turns your speech into text.\n"
            "2. Its agent picks a MARES tool: latest news, news search or SEC filings.\n"
            "3. The tool queries the MARES database through an MCP server.\n"
            "4. The agent answers only from those results and speaks the reply."
        )

ui.footnote(
    "Voice by ElevenLabs. MARES reports the news and is not a financial adviser: "
    "it never predicts prices or gives buy or sell advice."
)
