"""Minimal web chat for the e-bike chatbot (Streamlit), deployable on Streamlit Community Cloud.

Local run:  streamlit run streamlit_app.py
Cloud:      put OPENROUTER_API_KEY (and optionally MODEL_NAME and the handover e-mail settings)
            in the app's Secrets.
A public demo spends real API credit, so each conversation is capped in length and number of messages.
"""
import os
import traceback
import uuid

import streamlit as st

# Copy cloud secrets into environment variables before llm_bot reads them.
try:
    for name in ("OPENROUTER_API_KEY", "MODEL_NAME", "HANDOVER_EMAIL_TO", "HANDOVER_EMAIL_FROM",
                 "SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD"):
        if name in st.secrets and not os.getenv(name):
            os.environ[name] = str(st.secrets[name])
except Exception:
    pass  # no secrets file locally: llm_bot falls back to or-key.txt

from bot import llm_bot  # noqa: E402

st.set_page_config(page_title="E-bike assistant")
st.title("E-bike assistant")
st.caption("I can help you choose an e-bike, or with a problem on the bike you bought.")

MAX_MESSAGES = 30        # customer messages per conversation
MAX_CHARS = 1000         # characters per message

QUICK_STARTS = {"I want to buy an e-bike": "Hi, I would like a new e-bike.",
                "I have a problem with my e-bike": "Hi, I have a problem with my e-bike."}

# One bot session per browser tab.
if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())
    st.session_state.history = []

if st.button("New conversation"):
    llm_bot.reset(st.session_state.session_id)
    st.session_state.session_id = str(uuid.uuid4())
    st.session_state.history = []

for role, text in st.session_state.history:
    st.chat_message(role).write(text)

# Optional quick-start buttons: they only send a first message, the bot
# still works out the stage itself (as in the test interface).
message = None
quick_start = st.empty()
if not st.session_state.history:
    with quick_start.container():
        for col, (label, text) in zip(st.columns(len(QUICK_STARTS)), QUICK_STARTS.items()):
            if col.button(label, use_container_width=True):
                message = text

n_sent = len(st.session_state.history) // 2
if n_sent >= MAX_MESSAGES:
    st.info("This conversation has reached its length limit. Start a new conversation to continue.")
    message = None
elif typed := st.chat_input("Type your message", max_chars=MAX_CHARS):
    message = typed[:MAX_CHARS]   # max_chars is only enforced in the browser

if message:
    quick_start.empty()
    st.chat_message("user").write(message)
    with st.spinner("Thinking..."):
        try:
            reply = llm_bot.chat(st.session_state.session_id, message)["reply"]
        except Exception:
            traceback.print_exc()  # visible in the app logs, not to the customer
            reply = "Sorry, something went wrong on our side. Please try again in a moment."
    st.chat_message("assistant").write(reply)
    st.session_state.history += [("user", message), ("assistant", reply)]
