"""Keyword triggers that hand a conversation to a human, checked by code before the LLM answers.

Covers EN, NL, FR and DE. This is a safety net: the LLM can also escalate on its own.
"""
from __future__ import annotations

import re

TRIGGERS = {
    "safety_event": [
        r"\bsmok(e|ing)\b", r"\brook\b", r"\bfum[ée]e\b", r"\brauch\b",
        r"burning smell|smells? (of )?burn|brandgeur|odeur de br[uû]l|brandgeruch",
        r"swollen|swelling|bulging|gezwollen|opgezwollen|gonfl[ée]|aufgebl[äa]ht",
        r"\bcrack(ed)?\b.*\bframe\b|\bframe\b.*\bcrack|gebarsten|scheur in|fissur|riss im rahmen|rahmen.*riss",
        r"brakes?\b.{0,40}(fail|leak|not work|don't work|doesn't work|stopped working)",
        r"(leak|fail)\w*\b.{0,40}\bbrakes?\b|\bbrake (fluid|oil)\b|remvloeistof|liquide de frein|bremsfl[üu]ssigkeit",
        r"brake failure|remmen werken niet|freins? ne fonctionnent|bremsen? (versag|funktionier)",
    ],
    "refund_request": [
        r"refund|money back|geld terug|terugbetal|rembours|r[üu]ckerstatt|geld zur[üu]ck",
    ],
    "legal_or_media_threat": [
        r"lawyer|legal action|\bsue\b|court|advocaat|rechtszaak|avocat|tribunal|anwalt|klage",
        r"\bmedia\b|\bpress\b|journalist|social media|twitter|facebook|instagram|tiktok|\breview\b.*online|post (this|it) online",
    ],
}


def detect_escalation_triggers(message: str) -> list[str]:
    """Reasons (keys of TRIGGERS) found in one customer message."""
    text = (message or "").strip().lower()
    return [reason for reason, patterns in TRIGGERS.items()
            if any(re.search(p, text) for p in patterns)]
