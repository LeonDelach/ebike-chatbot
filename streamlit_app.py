"""Minimal web chat for the e-bike chatbot (Streamlit), deployable on Streamlit Community Cloud.

Local run:  streamlit run streamlit_app.py
Cloud:      put OPENROUTER_API_KEY (and optionally MODEL_NAME) in the app's Secrets.
"""
import os
import traceback
import uuid

import streamlit as st

# Copy cloud secrets into environment variables before llm_bot reads them.
try:
    for name in ("OPENROUTER_API_KEY", "MODEL_NAME"):
        if name in st.secrets and not os.getenv(name):
            os.environ[name] = str(st.secrets[name])
except Exception:
    pass  # no secrets file locally: llm_bot falls back to or-key.txt

import llm_bot  # noqa: E402

st.set_page_config(page_title="E-bike assistant")
st.title("E-bike assistant")
st.caption("Ask me for help choosing an e-bike.")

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

if message := st.chat_input("Type your message"):
    st.chat_message("user").write(message)
    with st.spinner("Thinking..."):
        try:
            reply = llm_bot.chat(st.session_state.session_id, message)["reply"]
        except Exception:
            traceback.print_exc()  # visible in the app logs, not to the customer
            reply = "Sorry, something went wrong on our side. Please try again in a moment."
    st.chat_message("assistant").write(reply)
    st.session_state.history += [("user", message), ("assistant", reply)]
