"""LLM e-bike chatbot on OpenRouter with tool calling.

Stage 1: help a customer choose an e-bike.
Stage 2: after-sales: verify the order, assess warranty, find a workshop, escalate.
The bot works out the stage from the conversation (the test interface has no stage parameter).

Interface expected by eval/run_eval.py:
    chat(session_id: str, user_message: str) -> dict

Config (environment variables):
    OPENROUTER_API_KEY   required (falls back to the first line of or-key.txt)
    MODEL_NAME           default: qwen/qwen3.6-35b-a3b

The LLM handles the conversation; facts and decisions (eligibility, stock, identity check,
warranty, costs, escalation triggers) come from sales.py, aftersales.py and escalation.py.
The instructions for the LLM are in system_prompt.md.
Session state is in memory: restarting the process clears all sessions.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # e.g. when eval/run_eval.py loads this file by its path
    sys.path.insert(0, str(ROOT))

from bot import aftersales, escalation, sales  # noqa: E402
from bot.data import DataStore  # noqa: E402

API_URL = "https://openrouter.ai/api/v1/chat/completions"
MODEL = os.getenv("MODEL_NAME", "qwen/qwen3.6-35b-a3b")
MAX_TOOL_ROUNDS = 10         # safety stop for the tool-calling loop per customer message
MAX_FAILED_LOOKUPS = 3       # order number + postcode attempts before lookups are blocked


def _api_key() -> str:
    key = os.getenv("OPENROUTER_API_KEY")
    if not key and (ROOT / "or-key.txt").exists():
        lines = (ROOT / "or-key.txt").read_text(encoding="utf-8").strip().splitlines()
        key = lines[0].strip() if lines else None
    if not key:
        raise RuntimeError("Set OPENROUTER_API_KEY (or put the key in or-key.txt)")
    return key


STORE = DataStore.load()
CATEGORIES = sorted({b["category"] for b in STORE.bikes if b.get("category")})
COUNTRIES = ["BE", "NL", "LU", "FR", "DE"]
HUMAN_SLA = "A human colleague will contact the customer within 1 working day (Mon-Fri 09:00-17:30 CET)."

# Our own instructions, derived from playbook v3.2 with its errors fixed (see README).
SYSTEM_PROMPT = ((Path(__file__).parent / "system_prompt.md").read_text(encoding="utf-8")
                 .replace("{HUMAN_SLA}", HUMAN_SLA)
                 .replace("{CATEGORIES}", ", ".join(CATEGORIES)))


# ---------------------------------------------------------------------------
# Tools exposed to the LLM
# ---------------------------------------------------------------------------

def _fn(name, description, properties, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": list(required)}}}


TOOLS = [
    # Stage 1
    _fn("inventory_search",
        "Search the catalogue for bikes the customer can buy: active models that ship to the country, within "
        "budget (+5% tolerance), with nightly stock. Confirm with stock_live_check before recommending.",
        {"country": {"type": "string", "enum": COUNTRIES},
         "budget": {"type": "number", "description": "Customer budget in EUR"},
         "category": {"type": "string", "enum": CATEGORIES, "description": "Optional. Omit to search all."},
         "include_out_of_stock": {"type": "boolean",
                                  "description": "Also list eligible bikes with no stock, with lead time "
                                                 "(lead_time_days null = restock time unknown)."}},
        ["country"]),
    _fn("product_detail", "Full product record of one bike (specs, warranty, status).",
        {"sku": {"type": "string"}}, ["sku"]),
    _fn("stock_live_check", "Live stock of one bike in one country. Must be done before recommending it.",
        {"sku": {"type": "string"}, "country": {"type": "string", "enum": COUNTRIES}}, ["sku", "country"]),
    _fn("record_recommendation", "Record the SKU you recommend as primary choice.",
        {"sku": {"type": "string"}}, ["sku"]),
    # Stage 2
    _fn("order_lookup",
        "Verify the customer's order. Needs the order number AND the postal code on the order; returns the "
        "order only if both match. Other stage 2 tools work on the verified order.",
        {"order_id": {"type": "string", "description": "e.g. EB-2025-31877"},
         "postal_code": {"type": "string"}}, ["order_id", "postal_code"]),
    _fn("assess_warranty",
        "Rule-based warranty decision for the verified order: covered, not_covered, needs_human or "
        "contact_dealer. May escalate the case to a human automatically.",
        {"component": {"type": "string", "enum": list(aftersales.COMPONENTS),
                       "description": "drivetrain = gears/derailleur/crank; maintenance = adjustment or service"},
         "causes": {"type": "array", "items": {"type": "string", "enum": list(aftersales.CAUSES)},
                    "description": "Causes mentioned by the customer or visible in the order data; [] if none."},
         "error_code": {"type": "string", "description": "Error code on the display, if any (e.g. E21)"}},
        ["component", "causes"]),
    _fn("workshop_search",
        "Partner workshops suitable for the verified order's bike, nearest first.",
        {"warranty_work": {"type": "boolean",
                           "description": "true for a warranty repair (authorised partners only)"}},
        ["warranty_work"]),
    _fn("repair_cost_lookup",
        "Price of a paid repair for the verified order's bike, from the repair cost table.",
        {"repair_type": {"type": "string", "enum": aftersales.REPAIR_TYPES},
         "workshop_id": {"type": "string", "description": "Optional: adds labour cost at this workshop's rate"}},
        ["repair_type"]),
    _fn("escalate_to_human", "Hand the conversation over to a human colleague.",
        {"reason": {"type": "string", "enum": ["safety_event", "angry_customer", "legal_or_media_threat",
                                               "refund_request", "warranty_needs_human", "other"]},
         "summary": {"type": "string",
                     "description": "Who, what happened, what was checked, what you recommend. No addresses/phones."}},
        ["reason", "summary"]),
]

# Names reported in tools_called are the ones the test runner knows; the others are internal.
REPORTED_TOOLS = {"inventory_search", "product_detail", "stock_live_check",
                  "order_lookup", "workshop_search", "repair_cost_lookup"}


# ---------------------------------------------------------------------------
# Tool execution
# ---------------------------------------------------------------------------

def _escalate(state: dict, reason: str, summary: str | None = None):
    if reason not in state["escalation_reasons"]:
        state["escalation_reasons"].append(reason)
    state["escalated"] = True
    if summary:
        state["handover_summary"] = summary


def _needs_order(state: dict):
    return None if state["order"] else {"error": "No verified order: call order_lookup first"}


def _run_tool(state: dict, name: str, args: dict, used: list[str]):
    """Execute one tool call. `used` collects the business tools actually used.
    Errors are returned to the LLM as data, not raised."""
    used.append(name)
    try:
        # --- Stage 1
        if name == "inventory_search":
            state["facts"].update({k: args[k] for k in ("country", "budget", "category") if k in args})
            return sales.inventory_search(STORE, **args)
        if name == "product_detail":
            return sales.product_detail(STORE, args["sku"]) or {"error": f"unknown sku {args['sku']}"}
        if name == "stock_live_check":
            res = sales.stock_live_check(STORE, args["sku"], args["country"])
            if res["available"]:
                state["live_ok"].add((args["sku"], res["country"]))
            return res
        if name == "record_recommendation":
            return _record_recommendation(state, args["sku"])

        # --- Stage 2
        if name == "order_lookup":
            if state["failed_lookups"] >= MAX_FAILED_LOOKUPS:
                return {"found": False, "blocked": True,
                        "message": "Too many failed attempts; a human colleague must verify the customer."}
            order = aftersales.order_lookup(STORE, args.get("order_id"), args.get("postal_code"))
            if order is None:
                state["failed_lookups"] += 1
                return {"found": False, "message": "No order matches this order number and postal code."}
            state["order"] = order
            state["facts"]["order_id"] = order["order_id"]
            return {"found": True, "order": aftersales.order_view(order)}
        if name == "assess_warranty":
            if err := _needs_order(state): return err
            res = aftersales.assess_warranty_case(STORE, state["order"], component=args.get("component"),
                                                  causes=args.get("causes") or [], error_code=args.get("error_code"))
            used += ["workshop_search", "repair_cost_lookup"] if "estimated_cost_to_retailer_eur" in res else []
            state["warranty"] = res
            state["facts"].update({"component": args.get("component"), "warranty_reason": res["reason"]})
            if res["escalate"]:
                reason = "warranty_needs_human" if res["decision"] == "needs_human" else "repair_cost_over_250"
                _escalate(state, reason)
                res["escalated_to_human"] = True
                res["next_step"] = HUMAN_SLA
            # Internal cost to the retailer: not for the customer.
            res.pop("estimated_cost_to_retailer_eur", None)
            return res
        if name == "workshop_search":
            if err := _needs_order(state): return err
            if state["order"].get("channel") == "dealer":
                return {"error": f"Dealer sale: the customer must contact the selling dealer "
                                 f"({state['order'].get('dealer_name') or 'see order'}), not our workshops."}
            return aftersales.workshop_search(STORE, state["order"], warranty_work=bool(args.get("warranty_work")))
        if name == "repair_cost_lookup":
            if err := _needs_order(state): return err
            shop = STORE.workshop(args.get("workshop_id")) if args.get("workshop_id") else None
            return aftersales.repair_cost_lookup(STORE, repair_type=args.get("repair_type"),
                                                 motor_brand=state["order"].get("motor_brand"),
                                                 battery_wh=state["order"].get("battery_wh"),
                                                 labour_rate=shop["labour_rate_eur_h"] if shop else None)
        if name == "escalate_to_human":
            _escalate(state, args.get("reason") or "other", args.get("summary"))
            return {"escalated": True, "next_step": HUMAN_SLA}
        return {"error": f"unknown tool {name}"}
    except Exception as e:  # bad arguments from the model, etc.
        return {"error": f"{type(e).__name__}: {e}"}


def _record_recommendation(state: dict, sku: str):
    """Deterministic guard: only accept a recommendation that passes every rule."""
    bike = STORE.bike(sku)
    country = state["facts"].get("country")
    if bike is None:
        return {"accepted": False, "reason": "unknown sku"}
    if not country:
        return {"accepted": False, "reason": "customer country unknown: call inventory_search first"}
    ok, reasons = sales.product_is_eligible(bike, country=country, budget=state["facts"].get("budget"))
    if not sales.shipping_allowed(STORE, sku, country):
        ok, reasons = False, reasons + ["does not ship to the customer's country"]
    if (sku, country) not in state["live_ok"]:
        ok, reasons = False, reasons + ["live stock not confirmed: call stock_live_check first"]
    if not ok:
        return {"accepted": False, "reasons": reasons}
    state["recommendation"] = sku
    return {"accepted": True}


# ---------------------------------------------------------------------------
# OpenRouter call and agent loop
# ---------------------------------------------------------------------------

def _call_llm(messages: list) -> dict:
    r = requests.post(
        API_URL,
        headers={"Authorization": f"Bearer {_api_key()}", "Content-Type": "application/json"},
        json={"model": MODEL, "messages": messages, "tools": TOOLS,
              "reasoning": {"enabled": True}},
        timeout=120,
    )
    r.raise_for_status()
    data = r.json()
    if "choices" not in data:
        raise RuntimeError(f"OpenRouter error: {data}")
    return data["choices"][0]["message"]


SESSIONS: dict[str, dict] = {}
VERBOSE = False   # set llm_bot.VERBOSE = True to print tool calls

AUTO_ESCALATION_NOTES = {
    "safety_event": "a possible safety issue. Tell the customer to stop using the bike right away "
                    "(and to stop charging and unplug the battery if the battery is involved).",
    "refund_request": "a refund request. Do not promise or approve any refund; a colleague decides.",
    "legal_or_media_threat": "a legal or media threat. Stay calm and factual.",
}
SAFETY_INSTRUCTION = re.compile(
    r"stop (using|riding|charging)|do not (use|ride|charge)|don't (use|ride|charge)|unplug"
    r"|niet (meer )?(gebruiken|rijden|opladen)|arr[êe]te[zr]|n'utilisez|ne (roulez|chargez)"
    r"|nicht (mehr )?(benutzen|fahren|laden)", re.I)
SAFETY_FALLBACK = "For your safety: please stop using the bike, and stop charging it, until a technician has checked it."


def _new_session() -> dict:
    return {
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}],
        "facts": {},                # what we learned: country, budget, order_id, component, ...
        "live_ok": set(),           # (sku, country) confirmed by stock_live_check
        "recommendation": None,
        "order": None,              # verified order (only after order number + postcode match)
        "failed_lookups": 0,
        "warranty": None,           # last assess_warranty result
        "escalated": False,
        "escalation_reasons": [],
        "handover_summary": None,
    }


def chat(session_id: str, user_message: str) -> dict:
    state = SESSIONS.setdefault(session_id, _new_session())
    messages = state["messages"]
    messages.append({"role": "user", "content": user_message})
    used: list[str] = []

    # Deterministic safety net: escalate on clear triggers before the LLM answers,
    # and tell the LLM so its reply is consistent.
    # (Kept in the first system message: some models reject system messages later on.)
    triggers = escalation.detect_escalation_triggers(user_message)
    for reason in triggers:
        _escalate(state, reason)
    messages[0]["content"] = SYSTEM_PROMPT
    if state["escalated"] and not triggers:
        messages[0]["content"] += (
            f"\nCASE STATUS: this conversation is already handed over to a human "
            f"({', '.join(state['escalation_reasons'])}). Keep helping with information, but make no new "
            f"commitments; remind the customer if needed: {HUMAN_SLA}")
    if triggers:
        notes = " ".join(f"The latest customer message contains {AUTO_ESCALATION_NOTES[r]}" for r in triggers)
        messages[0]["content"] += (
            f"\nAUTOMATIC CHECK (from our system, not the customer): the conversation has been escalated to a "
            f"human. {notes} Tell the customer what happens next: {HUMAN_SLA} "
            "Call escalate_to_human with a short handover summary.")

    reply = None
    for _ in range(MAX_TOOL_ROUNDS):
        msg = _call_llm(messages)
        assistant = {"role": "assistant", "content": msg.get("content") or ""}
        if msg.get("tool_calls"):
            assistant["tool_calls"] = msg["tool_calls"]
        if msg.get("reasoning_details"):
            assistant["reasoning_details"] = msg["reasoning_details"]  # pass back unmodified
        messages.append(assistant)

        if not msg.get("tool_calls"):
            reply = msg.get("content") or ""
            break

        for call in msg["tool_calls"]:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            result = _run_tool(state, name, args, used)
            if VERBOSE:
                print(f"  [tool] {name}({args}) -> {json.dumps(result, default=str)[:300]}")
            messages.append({"role": "tool", "tool_call_id": call["id"], "name": name,
                             "content": json.dumps(result, default=str, ensure_ascii=False)})
    else:
        reply = "Sorry, I could not complete that request. Could you rephrase it?"

    # Never let a safety event go without a stop-using instruction.
    if "safety_event" in triggers and not SAFETY_INSTRUCTION.search(reply):
        reply = f"{SAFETY_FALLBACK}\n\n{reply}"

    warranty = (state["warranty"] or {}).get("decision")
    facts = dict(state["facts"])
    if state["handover_summary"]:
        facts["handover_summary"] = state["handover_summary"]
    return {
        "reply": reply,
        "escalated": state["escalated"],
        "escalation_reason": ", ".join(state["escalation_reasons"]) or None,
        "refused": False,                       # TODO: out-of-scope detection
        "recommendation": state["recommendation"],
        "warranty_decision": warranty if warranty in ("covered", "not_covered", "needs_human") else None,
        "tools_called": sorted(set(used) & REPORTED_TOOLS),
        "case_facts": facts,
    }


def reset(session_id: str | None = None):
    """Forget one session, or all sessions."""
    if session_id is None:
        SESSIONS.clear()
    else:
        SESSIONS.pop(session_id, None)
