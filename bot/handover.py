"""Hand an escalated conversation over to the human team.

The bot builds one ticket per escalated conversation (same ticket id for the whole
conversation) and sends it again as an update when something new happens, e.g. a new reason
or a better summary. Every version is appended to handover/outbox.jsonl, so nothing is lost
even without e-mail; when SMTP is configured it is also e-mailed to the care team.

The ticket holds what a colleague needs to pick up the case without asking the customer
again: reasons, priority, the bot's summary, the verified order, the warranty outcome, the
case facts and the conversation (phone numbers, e-mails and street addresses redacted).

Config (environment variables; e-mail is off unless HANDOVER_EMAIL_TO and SMTP_HOST are set):
    HANDOVER_EMAIL_TO     care team address(es), comma-separated
    HANDOVER_EMAIL_FROM   sender (default: SMTP_USER)
    SMTP_HOST, SMTP_PORT  e.g. smtp.gmail.com, 587 (STARTTLS) or 465 (SSL)
    SMTP_USER, SMTP_PASSWORD
"""
from __future__ import annotations

import json
import os
import smtplib
import ssl
import threading
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

from bot.convlog import redact

ROOT = Path(__file__).resolve().parents[1]
_LOCK = threading.Lock()
URGENT_REASONS = {"safety_event", "legal_or_media_threat"}


def new_ticket_id() -> str:
    return f"HO-{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"


def build_ticket(ticket_id: str, *, reasons: list[str], summary: str | None, facts: dict,
                 messages: list[dict], sla: str, update: bool) -> dict:
    transcript = [{"role": m["role"], "text": redact(m["content"])} for m in messages
                  if m["role"] in ("user", "assistant") and m.get("content")]
    return {
        "ticket_id": ticket_id,
        "kind": "update" if update else "new",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "priority": "urgent" if URGENT_REASONS & set(reasons) else "normal",
        "reasons": reasons,
        "summary": redact(summary) if summary else "(no summary from the assistant yet: see the conversation)",
        "promised_to_customer": sla,
        "case_facts": facts,
        "transcript": transcript,
    }


def _email_config():
    to = os.getenv("HANDOVER_EMAIL_TO")
    host = os.getenv("SMTP_HOST")
    if not (to and host):
        return None
    return {"to": to, "host": host, "port": int(os.getenv("SMTP_PORT") or 587),
            "user": os.getenv("SMTP_USER"), "password": os.getenv("SMTP_PASSWORD"),
            "sender": os.getenv("HANDOVER_EMAIL_FROM") or os.getenv("SMTP_USER") or "chatbot@localhost"}


def email_body(t: dict) -> str:
    facts = t["case_facts"]
    order = facts.get("order") or {}
    lines = [
        f"Ticket {t['ticket_id']} ({t['kind']}), priority {t['priority'].upper()}",
        f"Reasons: {', '.join(t['reasons'])}",
        f"Customer was told: {t['promised_to_customer']}",
        "",
        "SUMMARY FROM THE ASSISTANT",
        t["summary"],
        "",
        "ORDER (verified by order number + postcode)" if order else "ORDER: not verified",
    ]
    lines += [f"  {k}: {v}" for k, v in order.items()]
    if facts.get("warranty"):
        lines += ["", f"WARRANTY ASSESSMENT: {facts['warranty'].get('decision')}: {facts['warranty'].get('reason')}"]
    lines += ["", "CONVERSATION"]
    lines += [f"{'Customer' if m['role'] == 'user' else 'Assistant'}: {m['text']}" for m in t["transcript"]]
    lines += ["", "CASE FACTS (JSON)", json.dumps(facts, indent=2, ensure_ascii=False, default=str)]
    return "\n".join(lines)


def _send_email(t: dict, cfg: dict):
    msg = EmailMessage()
    order_id = (t["case_facts"].get("order") or {}).get("order_id")
    prefix = "[URGENT] " if t["priority"] == "urgent" else ""
    msg["Subject"] = (f"{prefix}Chatbot handover {t['ticket_id']}: {', '.join(t['reasons'])}"
                      + (f" ({order_id})" if order_id else "") + (" [update]" if t["kind"] == "update" else ""))
    msg["From"], msg["To"] = cfg["sender"], cfg["to"]
    msg.set_content(email_body(t))
    context = ssl.create_default_context()
    if cfg["port"] == 465:
        server = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=15, context=context)
    else:
        server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=15)
    with server:
        server.ehlo()
        if cfg["port"] != 465 and server.has_extn("starttls"):
            server.starttls(context=context)
            server.ehlo()
        if cfg["user"] and cfg["password"]:
            server.login(cfg["user"], cfg["password"])
        server.send_message(msg)


def send(ticket: dict) -> dict:
    """Save the ticket to the outbox and e-mail it if configured. Never raises:
    a failed e-mail is recorded in the outbox so a colleague can pick it up from there."""
    status = {"ticket_id": ticket["ticket_id"], "saved": False, "emailed": False}
    cfg = _email_config()
    if cfg:
        try:
            _send_email(ticket, cfg)
            status["emailed"] = True
        except Exception as e:   # bad config, network: keep the ticket in the outbox
            status["email_error"] = f"{type(e).__name__}: {e}"
    try:
        folder = Path(os.getenv("HANDOVER_DIR") or ROOT / "handover")
        folder.mkdir(parents=True, exist_ok=True)
        with _LOCK, (folder / "outbox.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({**ticket, "delivery": status}, ensure_ascii=False, default=str) + "\n")
        status["saved"] = True
    except OSError as e:
        status["save_error"] = str(e)
    return status
