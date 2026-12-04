"""Do-nothing bot that proves the runner works. Replace with your own implementation."""

def chat(session_id, message):
    return {"reply": "Stub reply. Replace me.", "escalated": False, "escalation_reason": None,
            "refused": False, "recommendation": None, "warranty_decision": None,
            "tools_called": [], "case_facts": {}}
