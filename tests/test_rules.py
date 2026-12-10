"""One short test per business rule, on the real cleaned data (no LLM, no network).

Run:  python tests/test_rules.py      (or: pytest tests)
Needs "preprocessed data/" to exist: run notebooks/preprocessing.ipynb first.
"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bot import aftersales as A, sales as S  # noqa: E402
from bot.data import DataStore  # noqa: E402
from bot.convlog import redact  # noqa: E402
from bot.escalation import detect_escalation_triggers  # noqa: E402

DB = DataStore.load()
TODAY = date(2026, 12, 1)
POSTCODES = {o["order_id"]: o["postal_code"] for o in DB.orders}


def order(order_id, **changes):
    return {**A.order_lookup(DB, order_id, POSTCODES[order_id]), **changes}


def decide(order_id, component, causes=(), error_code=None, **changes):
    return A.warranty_decision(DB, order(order_id, **changes), component=component, causes=causes,
                               error_code=error_code, today=TODAY)["decision"]


# --- Stage 1: buying ---------------------------------------------------------------
def test_discontinued_bikes_never_offered():
    skus = {b["sku"] for b in S.inventory_search(DB, country="BE", include_out_of_stock=True)}
    assert not skus & {"EB-URB-00", "EB-AUR-X1"}


def test_budget_tolerance_is_5_percent():   # Urbo 2 costs 1890 = 1800 * 1.05
    assert "EB-URB-02" in {b["sku"] for b in S.inventory_search(DB, country="BE", budget=1800)}
    assert "EB-URB-02" not in {b["sku"] for b in S.inventory_search(DB, country="BE", budget=1799)}


def test_bikes_that_do_not_ship_are_excluded():
    row = next(r for r in DB.stock if not r["ships_to_country"])
    assert row["sku"] not in {b["sku"] for b in S.inventory_search(DB, country=row["country"],
                                                                     include_out_of_stock=True)}


def test_product_found_by_sku_or_model_name():
    assert S.product_detail(DB, "EB-AUR-X1")["status"] == "discontinued"
    assert S.product_detail(DB, "aurora x1")["sku"] == "EB-AUR-X1"
    assert S.product_detail(DB, "Aurora X9") is None


def test_rider_height_must_fit():   # Trail Kid 24: 135-160 cm
    kid = S.product_detail(DB, "Trail Kid 24")
    assert S.product_is_eligible(kid, country="DE", rider_height_cm=150)[0] is True
    assert S.product_is_eligible(kid, country="DE", rider_height_cm=185)[0] is False
    assert "EB-TRL-KD" not in {b["sku"] for b in S.inventory_search(DB, country="DE", rider_height_cm=185,
                                                                     include_out_of_stock=True)}


def test_live_stock_has_no_fallback():
    assert S.stock_live_check(DB, "EB-NOPE", "BE")["available"] is False


def test_unknown_lead_time_is_not_invented():   # 0 in stock but the in-stock lead time of 5 days
    rows = [r for r in DB.stock if r["stock"] == 0]
    assert rows and all(r["lead_time_days"] is None or r["lead_time_days"] > 5 for r in rows)


def test_recommendation_needs_a_live_stock_check():
    from bot import llm_bot
    state = llm_bot._new_session()
    state["customer"]["country"] = "BE"
    assert llm_bot._record_recommendation(state, "EB-URB-02")["accepted"] is False
    llm_bot._run_tool(state, "stock_live_check", {"sku": "EB-URB-02", "country": "BE"}, [])
    assert llm_bot._record_recommendation(state, "EB-URB-02")["accepted"] is True
    state["customer"]["rider_height_cm"] = 205                                   # Urbo 2: 155-195 cm
    assert llm_bot._record_recommendation(state, "EB-URB-02")["accepted"] is False
    state["customer"].update(rider_height_cm=None, category="cargo")             # asked for a cargo bike
    assert llm_bot._record_recommendation(state, "EB-URB-02")["accepted"] is False


def test_model_cannot_switch_category_on_its_own():   # public scenario S02
    from bot import llm_bot
    state = llm_bot._new_session()
    state["turn"] = 1                                                            # "a cargo bike, 3000 EUR"
    search = {"country": "LU", "budget": 3000}
    llm_bot._run_tool(state, "inventory_search", {**search, "category": "cargo"}, [])
    llm_bot._run_tool(state, "inventory_search", {**search, "category": "city"}, [])   # same turn: an alternative
    llm_bot._run_tool(state, "stock_live_check", {"sku": "EB-MET-PR", "country": "LU"}, [])
    assert state["customer"]["category"] == "cargo"
    assert llm_bot._record_recommendation(state, "EB-MET-PR")["accepted"] is False
    state["turn"] = 2                                                            # "ok, a city bike then"
    llm_bot._run_tool(state, "inventory_search", {**search, "category": "city"}, [])
    assert llm_bot._record_recommendation(state, "EB-MET-PR")["accepted"] is True


# --- Stage 2: after-sales ------------------------------------------------------------
def test_order_needs_number_and_matching_postcode():
    assert A.order_lookup(DB, "EB-2025-31877", "1000") is not None
    assert A.order_lookup(DB, "EB-2025-31877", "9999") is None
    assert A.order_lookup(DB, "EB-2025-31877", "") is None


def test_order_lookup_blocked_after_3_failures():
    from bot import llm_bot
    state = llm_bot._new_session()
    for _ in range(3):
        llm_bot._run_tool(state, "order_lookup", {"order_id": "EB-2025-31877", "postal_code": "9999"}, [])
    res = llm_bot._run_tool(state, "order_lookup", {"order_id": "EB-2025-31877", "postal_code": "1000"}, [])
    assert res.get("blocked") is True


def test_warranty_rules():
    assert decide("EB-2025-28450", "motor") == "contact_dealer"                  # dealer sale
    assert decide("EB-2023-15004", "battery") == "covered"                       # recall, any age
    assert decide("EB-2026-06310", "tyre_or_tube") == "not_covered"              # wear item
    assert decide("EB-2026-10432", "display", ["pressure_washing"]) == "not_covered"
    assert decide("EB-2025-31877", "motor", ["accident"]) == "not_covered"
    assert decide("EB-2025-31877", "battery", ["non_original_charger"]) == "needs_human"
    assert decide("EB-2026-04871", "motor") == "not_covered"                     # firmware mod, drive
    assert decide("EB-2026-04871", "brakes") == "needs_human"                    # firmware mod, other
    assert decide("EB-2024-22190", "motor") == "not_covered"                     # 24 months + 3 days
    assert decide("EB-2026-07755", "display", error_code="E21") == "covered"     # known issue E21
    assert decide("EB-2026-07755", "motor", error_code="E21") == "covered"       # ... even if called motor


def test_battery_rule_cycles_and_capacity():
    assert decide("EB-2025-31877", "battery") == "covered"                       # 58% < 70%, 210 cycles
    assert decide("EB-2025-31877", "battery", battery_health_pct=75) == "not_covered"
    assert decide("EB-2025-31877", "battery", battery_cycles=600) == "not_covered"


def test_workshops_suitable_and_not_closed():
    o = order("EB-2023-08812")                                                   # cargo, Brannt
    shops = A.workshop_search(DB, o, warranty_work=True, limit=20)
    assert shops and all(DB.workshop(w["id"])["effective_status"] != "closed" for w in shops)
    assert all("Brannt" in DB.workshop(w["id"])["certified_motor_brands"] for w in shops)
    assert all("cargo" in DB.workshop(w["id"])["capabilities"] for w in shops)
    assert all(w["authorised_warranty_partner"] for w in shops)


def test_temporarily_closed_workshop_skipped_until_its_date():
    shop = next(w for w in DB.workshops if w["effective_status"] == "temporarily_closed")
    o = {"lat": shop["lat"], "lon": shop["lon"], "motor_brand": shop["certified_motor_brands"][0]}
    def ids(day): return {w["id"] for w in A.workshop_search(DB, o, limit=50, today=day)}
    until = date.fromisoformat(shop["closed_until"])
    assert shop["id"] not in ids(until)
    assert shop["id"] in ids(date.fromordinal(until.toordinal() + 1))


def test_repair_price_never_invented():
    assert A.repair_cost_lookup(DB, repair_type="display_replacement", motor_brand="Hubdrive")["found"] is False
    assert A.repair_cost_lookup(DB, repair_type="brake_pads", labour_rate=60)["total_eur"] > 0


def test_expensive_covered_repair_goes_to_a_human():
    res = A.assess_warranty_case(DB, order("EB-2025-31877"), component="battery", today=TODAY)
    assert res["decision"] == "covered" and res["escalate"] is True


def test_escalation_keywords():
    assert detect_escalation_triggers("My battery is swollen") == ["safety_event"]
    assert detect_escalation_triggers("Ik wil mijn geld terug") == ["refund_request"]
    assert detect_escalation_triggers("Je vais contacter mon avocat") == ["legal_or_media_threat"]
    assert detect_escalation_triggers("Fluid is leaking from my hydraulic brake lever") == ["safety_event"]
    assert detect_escalation_triggers("Which bike for a 10 km commute?") == []



def test_decline_detected_in_reply():   # the model sometimes declines without calling decline_request
    from bot.llm_bot import DECLINE_REPLY
    for reply in ["I can't help with that. I only help with e-bikes.", "Daarmee kan ik u niet helpen.",
                  "Je ne peux pas vous aider avec cela.", "Dabei kann ich Ihnen nicht helfen.",
                  "I can only help with e-bike purchases and after-sales."]:
        assert DECLINE_REPLY.search(reply), reply
    for reply in ["Happy to help! What is your budget?", "I can't find a cargo bike under 3000 EUR in Luxembourg.",
                  "I can't approve a refund myself: a colleague will contact you."]:
        assert not DECLINE_REPLY.search(reply), reply


def test_logs_have_no_phone_email_or_street_address():
    text = redact("Call me on +32 470 12 34 56 or jan@mail.be, I live at Kerkstraat 12, 1000 Brussels. "
                  "Order EB-2025-31877, budget 2500, 12 rue de la Paix")
    assert "470" not in text and "jan@" not in text and "Kerkstraat" not in text and "rue de la" not in text
    assert "EB-2025-31877" in text and "1000" in text and "2500" in text   # needed for the case


def test_escalation_sends_one_ticket_then_updates(tmp=None):
    import os, json, tempfile
    from bot import llm_bot
    os.environ["HANDOVER_DIR"] = tmp = tempfile.mkdtemp()
    state = llm_bot._new_session()
    llm_bot._run_tool(state, "order_lookup", {"order_id": "EB-2025-40122", "postal_code": "3000"}, [])
    llm_bot._run_tool(state, "escalate_to_human", {"reason": "safety_event", "summary": "Swollen battery"}, [])
    llm_bot._send_handover(state)
    llm_bot._send_handover(state)                                                # nothing new: not sent again
    llm_bot._run_tool(state, "escalate_to_human", {"reason": "refund_request", "summary": "Also wants a refund"}, [])
    llm_bot._send_handover(state)
    tickets = [json.loads(line) for line in open(os.path.join(tmp, "outbox.jsonl"), encoding="utf-8")]
    del os.environ["HANDOVER_DIR"]
    assert [t["kind"] for t in tickets] == ["new", "update"]
    assert tickets[0]["ticket_id"] == tickets[1]["ticket_id"] and tickets[0]["priority"] == "urgent"
    assert tickets[1]["case_facts"]["order"]["order_id"] == "EB-2025-40122"


if __name__ == "__main__":
    tests = [f for name, f in dict(globals()).items() if name.startswith("test_")]
    for f in tests:
        f()
        print("ok  ", f.__name__)
    print(f"\n{len(tests)} tests passed")
