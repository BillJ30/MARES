from datetime import date

import streamlit as st

import chat
import queries
import ui

ui.page_head(
    "Ask MARES",
    "Ask the news",
    "Type a question and get an answer built only from the stories MARES has collected, with the sources it used.",
)

# Soft daily cap on questions, shared across everyone on this server, kept in
# memory (the dashboard logs in read-only, so it cannot write a counter to the
# database). Protects the free language-model quota.
DAILY_LIMIT = 200


@st.cache_resource(show_spinner=False)
def _counter() -> dict:
    return {"day": date.today(), "count": 0}


def _within_limit() -> bool:
    c = _counter()
    today = date.today()
    if c["day"] != today:
        c["day"], c["count"] = today, 0
    if c["count"] >= DAILY_LIMIT:
        return False
    c["count"] += 1
    return True


@st.cache_resource(show_spinner="Loading the question model...")
def _embedder():
    from newshub.embeddings import FastEmbedder

    e = FastEmbedder()
    e.embed(["warm up"])  # trigger the one-time model download now, not on the first question
    return e


@st.cache_resource(show_spinner=False)
def _client_and_model():
    key, base_url, model = chat.llm_config()
    if not key:
        return None, model
    from openai import OpenAI

    # Fail within ~30 s instead of the library default (10 minutes plus retries).
    return OpenAI(api_key=key, base_url=base_url, timeout=chat.REQUEST_TIMEOUT, max_retries=1), model


client, model = _client_and_model()

if client is None:
    st.info(chat.NOT_CONFIGURED)
    st.stop()

st.caption(
    "Answers come only from stored news, with links to the sources. "
    "MARES summarises news and is not a financial adviser: no prices, no buy or sell calls."
)

EXAMPLES = [
    "What happened with Nvidia this week?",
    "Any leadership changes lately?",
    "What's the latest on AI chip companies?",
    "Were there any big acquisitions?",
]

if "chat_history" not in st.session_state:
    st.session_state.chat_history = []

# Example chips (only before the first question, to save space).
if not st.session_state.chat_history:
    st.write("Try one of these:")
    cols = st.columns(2)
    for i, ex in enumerate(EXAMPLES):
        if cols[i % 2].button(ex, width="stretch"):
            st.session_state.pending = ex
            st.rerun()

for turn in st.session_state.chat_history:
    with st.chat_message("user"):
        st.write(turn["question"])
    with st.chat_message("assistant"):
        st.write(turn["answer"])
        if turn.get("error"):
            st.caption(turn["error"])
        if turn["stories"]:
            with st.expander(f"Sources used ({len(turn['stories'])})"):
                for i, s in enumerate(turn["stories"], start=1):
                    st.markdown(f"{i}. [{s.title}]({s.url}) · {s.ticker} · {', '.join(s.sources[:3])}")

question = st.chat_input("Ask about a Nasdaq-100 company...") or st.session_state.pop("pending", None)

if question:
    if not _within_limit():
        st.warning("The chat has hit today's question limit. Try again tomorrow, or browse the dashboard.")
        st.stop()
    try:
        conn = queries.db.connect(queries.database_url())
    except Exception as exc:  # noqa: BLE001
        ui.database_error(exc)
        st.stop()
    try:
        with st.spinner("Reading the news..."):
            answer, stories = chat.ask(conn, _embedder(), client, model, question)
        detail = ""
    except Exception as exc:  # noqa: BLE001 - the model call can fail (rate limit, timeout, network)
        answer, stories = (
            "Sorry, I couldn't answer that just now (the language model didn't respond). Please try again.",
            [],
        )
        detail = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        conn.close()
    st.session_state.chat_history.append(
        {"question": question, "answer": answer, "stories": stories, "error": detail}
    )
    st.rerun()
