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


def test_live_stock_has_no_fallback():
    assert S.stock_live_check(DB, "EB-NOPE", "BE")["available"] is False


def test_unknown_lead_time_is_not_invented():   # 0 in stock but the in-stock lead time of 5 days
    rows = [r for r in DB.stock if r["stock"] == 0]
    assert rows and all(r["lead_time_days"] is None or r["lead_time_days"] > 5 for r in rows)


def test_recommendation_needs_a_live_stock_check():
    from bot import llm_bot
    state = llm_bot._new_session()
    state["facts"]["country"] = "BE"
    assert llm_bot._record_recommendation(state, "EB-URB-02")["accepted"] is False
    llm_bot._run_tool(state, "stock_live_check", {"sku": "EB-URB-02", "country": "BE"}, [])
    assert llm_bot._record_recommendation(state, "EB-URB-02")["accepted"] is True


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
    assert detect_escalation_triggers("Which bike for a 10 km commute?") == []


if __name__ == "__main__":
    tests = [f for name, f in dict(globals()).items() if name.startswith("test_")]
    for f in tests:
        f()
        print("ok  ", f.__name__)
    print(f"\n{len(tests)} tests passed")
