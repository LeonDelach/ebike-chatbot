"""Conversation log without personal data we don't need (playbook 8.3).

One JSON line per customer message in logs/conversations.jsonl: what was said (redacted),
which tools ran, the flags returned and the time taken. Used to review conversations and
find failures after the fact. Phone numbers, e-mail addresses and street addresses are
replaced before anything is written; order numbers and postcodes are kept because the case
needs them and they are not a full address. Tool results (order data) are never logged.

Config: LOG_CONVERSATIONS=0 turns logging off; LOG_DIR changes the folder (default logs/).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_LOCK = threading.Lock()   # the eval notebook plays conversations in parallel

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
# 9 or more digits, with optional +, spaces, dots, dashes or brackets; not part of an order number.
_PHONE = re.compile(r"(?<![\w-])\+?\(?\d(?:[\s().-]*\d){8,}(?![\w-])")
_STREET_WORDS = (r"straat|str\.|strasse|straße|gasse|weg|laan|plein|kade|dreef|steenweg|"
                 r"street|st\.|road|rd\.|avenue|ave\.|lane|rue|boulevard|bd\.|chemin|place|allee|allée|platz|ring")
# "Kerkstraat 12", "Main Street 5" ... and "12 rue de la Paix", "5 Main Street".
_STREET = re.compile(rf"\b[\w'.-]*(?:{_STREET_WORDS})\b\.?\s*\d+\s?[a-z]?\b"
                     rf"|\b\d+\s?[a-z]?\s+(?:[^\W\d][\w'-]*\s+){{0,2}}?(?:{_STREET_WORDS})\b(?:\s+[^\W\d][\w'-]*){{0,3}}",
                     re.IGNORECASE)


def redact(text: str | None) -> str:
    """Replace e-mails, phone numbers and street addresses with placeholders."""
    text = _EMAIL.sub("[email]", text or "")
    text = _STREET.sub("[address]", text)
    return _PHONE.sub("[phone]", text)


def _enabled() -> bool:
    return os.getenv("LOG_CONVERSATIONS", "1").lower() not in ("0", "false", "no")


def log_turn(session_id: str, *, model: str, user_message: str, result: dict, tools: list[str],
             seconds: float, error: str | None = None):
    """Append one customer message and the bot's answer to the log. Never raises."""
    if not _enabled():
        return
    record = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "session": hashlib.sha256(session_id.encode()).hexdigest()[:12],   # no link to the browser id
        "model": model,
        "user": redact(user_message),
        "reply": redact(result.get("reply")),
        "tools": tools,                                     # all tools, internal ones included
        "flags": {k: result.get(k) for k in ("escalated", "escalation_reason", "refused",
                                             "recommendation", "warranty_decision")},
        "seconds": round(seconds, 1),
        "error": error,
    }
    try:
        folder = Path(os.getenv("LOG_DIR") or ROOT / "logs")
        folder.mkdir(parents=True, exist_ok=True)
        with _LOCK, (folder / "conversations.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass   # logging must never break the conversation
