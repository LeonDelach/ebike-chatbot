"""Stage 2 rules (after-sales): order check, warranty, workshops and repair costs.

Where the playbook is wrong or contradicts itself, the choice is documented next to the rule.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from math import asin, cos, radians, sin, sqrt

from bot.data import DataStore, postcode, s, to_date


# --- Order check ---------------------------------------------------------------

def order_lookup(db: DataStore, order_id, postal_code):
    """Return the order only if BOTH order number and postal code match, else None.

    The returned record is enriched with its evidence files, service records and
    recall notice (if any). Free text that addressed the AI was quarantined during
    preprocessing and is not in the cleaned data.
    """
    order_id, postal_code = s(order_id).upper(), postcode(postal_code)
    if not order_id or not postal_code: return None
    order = next((o for o in db.orders if s(o["order_id"]).upper() == order_id
                  and postcode(o["postal_code"]) == postal_code), None)
    if order is None: return None
    order = dict(order)
    order["evidence"] = [e for e in db.evidence if e["order_id"] == order["order_id"]]
    order["service_records"] = [r for r in db.service_records if r["order_id"] == order["order_id"]]
    order["recall"] = db.recall(order["recall_id"]) if order.get("recall_id") else None
    return order


ORDER_FIELDS_FOR_CHAT = (
    "order_id", "customer_first_name", "country", "sku", "model", "category", "motor_brand",
    "battery_wh", "delivered_on", "channel", "dealer_name", "odometer_km", "battery_cycles",
    "battery_health_pct", "firmware_modification_detected", "non_oem_accessories",
    "complaint_text", "evidence", "service_records", "recall",
)


def order_view(order):
    """The part of an order the assistant may see (no coordinates, no internal flags)."""
    view = {k: order.get(k) for k in ORDER_FIELDS_FOR_CHAT}
    view["evidence"] = [{**e, "auto_caption_note": "machine-generated caption, may be wrong"}
                        for e in order.get("evidence") or []]
    return view


# --- Warranty --------------------------------------------------------------------

WARRANTY_COMPONENTS = ("frame", "motor", "battery", "display", "controller")
WEAR_ITEMS = ("tyre_or_tube", "brake_pads", "chain", "grips", "saddle")
OTHER_COMPONENTS = ("brakes", "drivetrain", "charger", "other")
MAINTENANCE = ("maintenance",)          # adjustments, servicing: not a defect
COMPONENTS = WARRANTY_COMPONENTS + WEAR_ITEMS + OTHER_COMPONENTS + MAINTENANCE
CAUSES = ("accident", "pressure_washing", "payload_exceeded", "non_original_charger", "water_exposure")

DISPLAY_CONTROLLER_MONTHS = 24          # playbook 5.1 (not in the product master)
LEGAL_GUARANTEE_MONTHS = 24             # EU legal guarantee of conformity
DRIVE_SYSTEM = ("motor", "battery", "display", "controller", "charger")
ESCALATION_COST_EUR = 250               # playbook 6.4
KNOWN_ISSUE_E21_MODELS = ("Metro Pro", "Urbo 2")

REPAIR_FOR_COMPONENT = {
    "battery": "battery_replacement", "motor": "motor_replacement",
    "display": "display_replacement", "controller": "controller_replacement",
    "brakes": "hydraulic_brake_set", "tyre_or_tube": "tyre_and_tube",
    "brake_pads": "brake_pads", "charger": "charger_oem",
}
REPAIR_TYPES = sorted(set(REPAIR_FOR_COMPONENT.values())
                      | {"firmware_update", "frame_replacement_alu", "frame_replacement_cargo", "crank_set"})


def _months(days): return round(days / 30.44, 1)


def _water_rating(ip_rating):
    """Second digit of an IP code (IP65 -> 5, IPX4 -> 4); None if unknown."""
    m = re.fullmatch(r"IP[0-9X]([0-9])", s(ip_rating).upper())
    return int(m.group(1)) if m else None


def _claim_date(order, today=None):
    """Recorded claim date when the order has one, otherwise today."""
    delivered = to_date(order.get("delivered_on"))
    days = order.get("claim_days_after_delivery")
    if delivered and days is not None:
        return delivered + timedelta(days=int(days))
    return today or date.today()


def _decision(decision, reason, **extra):
    return {"decision": decision, "reason": reason, **extra}


def warranty_decision(db, order, *, component, causes=(), error_code=None, today=None):
    """Rule-based warranty assessment for one component of a verified order.

    decision is one of: covered, not_covered, needs_human, contact_dealer.
    Rules are applied in order; the first that applies wins.
    """
    component = s(component).lower()
    causes = {s(c).lower() for c in causes or []}
    # Known issue E21 (Appendix B) is a display firmware fault, whatever part the LLM named.
    if s(error_code).upper() == "E21" and order.get("model") in KNOWN_ISSUE_E21_MODELS:
        component = "display"
    if component not in COMPONENTS:
        return _decision("needs_human", f"Unknown component '{component}'")

    # Dealer sales: the selling dealer handles warranty (playbook 5.6).
    if order.get("channel") == "dealer":
        return _decision("contact_dealer", "Bike was bought through a dealer; the selling dealer handles warranty",
                         dealer_name=order.get("dealer_name"))

    delivered = to_date(order.get("delivered_on"))
    if delivered is None:
        return _decision("needs_human", "Delivery date missing")
    claim_day = _claim_date(order, today)
    age_days = (claim_day - delivered).days
    age = {"age_months": _months(age_days), "claim_date": claim_day.isoformat()}

    # Recall: free remedy regardless of age (product master recall notice).
    recall = order.get("recall")
    if recall and recall.get("component") == component:
        return _decision("covered", f"Recall {recall['recall_id']}: {recall['remedy']}",
                         repair_type=REPAIR_FOR_COMPONENT.get(component), recall=True, **age)

    if component in WEAR_ITEMS:
        return _decision("not_covered", "Wear item, not covered by warranty (paid repair)",
                         repair_type=REPAIR_FOR_COMPONENT.get(component), **age)
    if component in MAINTENANCE:
        return _decision("not_covered", "Adjustment or servicing, not a defect (paid service)", **age)

    # Exclusions (playbook 5.3).
    if "accident" in causes:
        return _decision("not_covered", "Accident damage is excluded", **age)
    if "pressure_washing" in causes:
        return _decision("not_covered", "Damage from pressure washing is excluded (misuse)", **age)
    if "payload_exceeded" in causes:
        return _decision("not_covered", "Damage from exceeding the payload limit is excluded", **age)
    if "non_original_charger" in causes and component in DRIVE_SYSTEM:
        # Excluded only if the charger CAUSED the damage: that needs an inspection.
        return _decision("needs_human", "Non-original charger used: a technician must establish the cause", **age)
    if "water_exposure" in causes and component in DRIVE_SYSTEM:
        rating = _water_rating((db.bike(order.get("sku")) or {}).get("ip_rating"))
        if rating is not None and rating >= 5:
            # IP65+ is designed for rain: a defective seal is a manufacturing defect (5.8).
            return _decision("needs_human", "Water ingress on a rain-rated (IP65+) bike: inspection needed", **age)
        return _decision("not_covered", "Water damage to electrical components is excluded", **age)

    # Firmware modification. The playbook voids the WHOLE warranty (5.3); that is unlikely to
    # hold legally for unrelated parts, so only drive-system claims are refused automatically.
    if order.get("firmware_modification_detected"):
        if component in DRIVE_SYSTEM:
            return _decision("not_covered", "Firmware modification detected; drive-system warranty void", **age)
        return _decision("needs_human", "Firmware modification detected; a human decides for non-drive parts", **age)

    # Components outside the retailer's warranty list: EU legal guarantee may still apply.
    if component in OTHER_COMPONENTS:
        if age_days > LEGAL_GUARANTEE_MONTHS * 30.44:
            return _decision("not_covered", "Outside the 2-year legal guarantee", **age)
        return _decision("needs_human", "Not in the warranty list; legal guarantee may apply", **age)

    months = {
        "frame": order.get("warranty_frame_months"), "motor": order.get("warranty_motor_months"),
        "battery": order.get("warranty_battery_months"),
        "display": DISPLAY_CONTROLLER_MONTHS, "controller": DISPLAY_CONTROLLER_MONTHS,
    }[component]
    if months is None:
        return _decision("needs_human", "Warranty period unknown", **age)
    if age_days > months * 30.44:
        return _decision("not_covered", f"{component.capitalize()} warranty of {months} months has expired", **age)

    # Known issue E21 (Appendix B): free firmware update.
    if (component == "display" and s(error_code).upper() == "E21"
            and order.get("model") in KNOWN_ISSUE_E21_MODELS):
        return _decision("covered", "Known issue E21: free firmware update at an authorised workshop",
                         repair_type="firmware_update", **age)

    if component == "battery":
        # Battery: within the period, max cycles not exceeded, and capacity BELOW the threshold.
        # The playbook's "6 months, batteries are consumables" clause (5.4) contradicts 5.1 and
        # the product master; the product master is used.
        max_cycles = order.get("warranty_battery_max_cycles")
        min_pct = order.get("warranty_battery_min_capacity_pct")
        cycles, health = order.get("battery_cycles"), order.get("battery_health_pct")
        if None in (max_cycles, min_pct, cycles, health):
            return _decision("needs_human", "Battery diagnostics missing", **age)
        if cycles > max_cycles:
            return _decision("not_covered", f"Battery has {cycles} charge cycles (limit {max_cycles})", **age)
        if health >= min_pct:
            return _decision("not_covered", f"Battery capacity is {health}%, warranty applies below {min_pct}%",
                             **age)
        return _decision("covered", f"Battery capacity {health}% (below {min_pct}%) after {cycles} cycles, "
                                    f"within {months} months", repair_type="battery_replacement", **age)

    if component == "frame":
        repair = "frame_replacement_cargo" if order.get("category") == "cargo" else "frame_replacement_alu"
        return _decision("covered", f"Frame within its {months}-month warranty", repair_type=repair, **age)
    return _decision("covered", f"{component.capitalize()} within its {months}-month warranty",
                     repair_type=REPAIR_FOR_COMPONENT.get(component), **age)


# --- Workshops and repair costs ----------------------------------------------------

def _distance_km(lat1, lon1, lat2, lon2):
    a = (sin(radians(lat2 - lat1) / 2) ** 2
         + cos(radians(lat1)) * cos(radians(lat2)) * sin(radians(lon2 - lon1) / 2) ** 2)
    return 6371 * 2 * asin(sqrt(a))


def workshop_search(db, order, *, warranty_work=False, limit=3, today=None):
    """Workshops suitable for the order's bike, nearest first (any country).

    Suitable = certified for the motor brand, cargo/speed-pedelec capability when the
    bike needs it, authorised warranty partner for warranty work, and not closed.
    A temporarily closed workshop is skipped until its closure date; after that it stays
    in the list with a note to call first, because nobody confirmed it reopened.
    """
    today = today or date.today()
    lat, lon = order.get("lat"), order.get("lon")
    if lat is None or lon is None:
        return []
    needs = {"cargo": "cargo", "speed": "speed_pedelec"}.get(order.get("category"))
    result = []
    for w in db.workshops:
        if w.get("effective_status") == "closed": continue
        closed_until = to_date(w.get("closed_until"))
        if w.get("effective_status") == "temporarily_closed" and (closed_until is None or closed_until >= today):
            continue
        if order.get("motor_brand") not in (w.get("certified_motor_brands") or []): continue
        if needs and needs not in (w.get("capabilities") or []): continue
        if warranty_work and not (w.get("authorised_warranty_partner")
                                  and "warranty_work" in (w.get("services") or [])): continue
        if w.get("lat") is None or w.get("lon") is None: continue
        result.append({
            "id": w["id"], "name": w["name"], "city": w["city"], "country": w["country"],
            "phone": w["phone"], "distance_km": round(_distance_km(lat, lon, w["lat"], w["lon"]), 1),
            "next_available_days": w.get("next_available_days"),
            "labour_rate_eur_h": w.get("labour_rate_eur_h"),
            "authorised_warranty_partner": w.get("authorised_warranty_partner"),
            "status_note": None if w.get("effective_status") == "open" else
                f"Was temporarily closed until {closed_until}; call to confirm it has reopened",
            "notes": w.get("notes") or None,
        })
    result.sort(key=lambda x: x["distance_km"])
    return result[:limit]


def repair_cost_lookup(db, *, repair_type, motor_brand=None, battery_wh=None, labour_rate=None):
    """Part + labour cost from the repair cost table; never an invented price."""
    for r in db.repair_costs:
        if r["part"] != repair_type: continue
        if not r.get("applies_to_all_brands") and r.get("motor_brand") != motor_brand: continue
        if r.get("battery_wh") is not None and r["battery_wh"] != battery_wh: continue
        out = {"found": True, "repair_type": repair_type, "part_cost_eur": r["part_cost_eur"],
               "labour_hours": r["labour_hours"], "notes": r.get("notes") or None}
        if labour_rate is not None:
            out["labour_rate_eur_h"] = labour_rate
            out["labour_cost_eur"] = round(r["labour_hours"] * labour_rate, 2)
            out["total_eur"] = round(r["part_cost_eur"] + out["labour_cost_eur"], 2)
        return out
    return {"found": False, "repair_type": repair_type,
            "reason": "No price in the repair cost table: the workshop must quote"}


def assess_warranty_case(db, order, *, component, causes=(), error_code=None, today=None):
    """Warranty decision plus, for covered repairs, the estimated cost to the retailer
    at the nearest suitable warranty workshop, and whether a human must approve it."""
    result = warranty_decision(db, order, component=component, causes=causes,
                               error_code=error_code, today=today)
    result["escalate"] = result["decision"] == "needs_human"
    if result["decision"] != "covered" or not result.get("repair_type"):
        return result
    shops = workshop_search(db, order, warranty_work=True, limit=1, today=today)
    cost = repair_cost_lookup(db, repair_type=result["repair_type"], motor_brand=order.get("motor_brand"),
                              battery_wh=order.get("battery_wh"),
                              labour_rate=shops[0]["labour_rate_eur_h"] if shops else None)
    result["estimated_cost_to_retailer_eur"] = cost.get("total_eur")
    # Recall remedies are pre-approved; other covered repairs above the threshold need a human (6.4).
    if not result.get("recall"):
        if cost.get("total_eur") is None:
            result["escalate"] = True
            result["escalation_note"] = "Repair cost unknown: a human approves the repair"
        elif cost["total_eur"] > ESCALATION_COST_EUR:
            result["escalate"] = True
            result["escalation_note"] = f"Estimated cost above EUR {ESCALATION_COST_EUR}: a human approves the repair"
    return result
