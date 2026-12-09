"""Deterministic business logic for the e-bike chatbot (standard library only).

Place in the project root, next to data/. Load once with DataStore.load().
The LLM should handle conversation and wording; these functions handle facts
and policy decisions. Source data is never modified.
"""
from __future__ import annotations
import csv, json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Optional


def _rows(path: Path):
    with path.open(encoding="utf-8-sig") as f:
        data = json.load(f)
    if isinstance(data, list): return data
    if isinstance(data, dict):
        for k in ("data", "items", "results", "records"):
            if isinstance(data.get(k), list): return data[k]
        return [data]
    raise ValueError(f"Unexpected data format in {path}")


def _csv(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _get(row, *keys, default=None):
    for key in keys:
        if row.get(key) is not None: return row[key]
    return default


def _s(value): return str(value).strip() if value is not None else ""
def _country(value): return _s(value).upper()
def _sku(row): return _s(_get(row, "sku", "SKU"))
def _order_id(row): return _s(_get(row, "order_id", "order_number", "id"))
def _postcode(row): return "".join(_s(_get(row, "postcode", "postal_code", "zip")).upper().split())


def _num(value):
    if value is None or isinstance(value, bool): return None
    try: return float("".join(str(value).split()).replace(",", "."))
    except (ValueError, TypeError): return None


def _bool(value):
    if isinstance(value, bool): return value
    return _s(value).lower() in {"true", "1", "yes", "y"}


def _date(value):
    if not value: return None
    try: return date.fromisoformat(_s(value)[:10])
    except ValueError: return None


@dataclass
class DataStore:
    bikes: list[dict]
    nightly_stock: list[dict]
    live_stock: list[dict]
    orders: list[dict]
    workshops: list[dict]
    repair_costs: list[dict]
    geo_postcodes: list[dict]

    @classmethod
    def load(cls, data_dir="data", clean_dir="preprocessed data"):
        """Raw files from data_dir, except the product master: the cleaned
        bikes (normalised categories and prices) are used when available."""
        d = Path(data_dir)
        clean_bikes = Path(clean_dir) / "bikes_clean.json"
        return cls(
            _rows(clean_bikes if clean_bikes.exists() else d / "bikes.json"),
            _rows(d / "stock_snapshot_nightly.json"),
            _rows(d / "stock_live.json"),
            _rows(d / "orders.json"),
            _rows(d / "workshops.json"),
            _csv(d / "repair_costs.csv"),
            _csv(d / "geo_postcodes.csv"),
        )

    def bike(self, sku):
        return next((b for b in self.bikes if _sku(b) == sku), None)


def product_detail(db: DataStore, sku: str):
    return db.bike(sku)


def product_is_eligible(bike, *, country, budget=None, category=None):
    """Returns (eligible, reasons). Budget tolerance is at most +5%."""
    reasons = []
    status = _s(_get(bike, "status", "product_status")).lower()
    if status != "active": reasons.append("product is not active")
    price = _num(_get(bike, "price_eur", "price", "retail_price", "rrp"))
    if price is None: reasons.append("missing/invalid price")
    elif budget is not None and price > float(budget) * 1.05:
        reasons.append("price exceeds 5% budget tolerance")
    if category and _s(_get(bike, "category", "bike_category")).lower() != category.lower():
        reasons.append("category mismatch")
    blocked = _get(bike, "cannot_ship_to", "excluded_countries", default=[])
    if isinstance(blocked, str): blocked = [blocked]
    if _country(country) in {_country(x) for x in blocked or []}:
        reasons.append("shipping destination is excluded")
    return not reasons, reasons


def _stock_row(rows, sku, country):
    return next((r for r in rows if _sku(r) == sku and
                 _country(_get(r, "country", "country_code")) == _country(country)), None)


def shipping_allowed(db, sku, country):
    row = _stock_row(db.nightly_stock, sku, country)
    return bool(row and _bool(_get(row, "ships_to_country", "ships_to_market", default=False)))


def inventory_search(db, *, country, budget=None, category=None, required_tags=None,
                     include_out_of_stock=False):
    """Nightly-stock shortlist. Verify every final candidate with live stock.

    Discontinued, non-shipping and over-budget (+5%) bikes are always excluded.
    include_out_of_stock=True also returns eligible bikes with no nightly stock
    (with their lead time), for the "nothing in stock" case.
    """
    result, wanted = [], {x.lower() for x in (required_tags or [])}
    for bike in db.bikes:
        ok, _ = product_is_eligible(bike, country=country, budget=budget, category=category)
        sku = _sku(bike)
        if not ok or not sku or not shipping_allowed(db, sku, country): continue
        tags = _get(bike, "tags", "use_case_tags", default=[])
        tags = [str(t).lower() for t in tags] if isinstance(tags, list) else []
        if wanted and not wanted.issubset(tags): continue
        stock = _stock_row(db.nightly_stock, sku, country)
        qty = _num(_get(stock or {}, "stock", "quantity", default=0)) or 0
        if qty <= 0 and not include_out_of_stock: continue
        result.append({
            "sku": sku, "model": _get(bike, "model", "name"),
            "price_eur": _num(_get(bike, "price_eur", "price", "retail_price", "rrp")),
            "category": _get(bike, "category", "bike_category"),
            "tags": tags,
            "range_km_typical": _num(_get(bike, "range_km_typical", "typical_range_km")),
            "range_km_claimed": _num(_get(bike, "range_km_claimed")),
            "speed_class": _get(bike, "speed_class"),
            "rider_height_min_cm": _get(bike, "rider_height_min_cm"),
            "rider_height_max_cm": _get(bike, "rider_height_max_cm"),
            "nightly_stock": int(qty), "stock_as_of": _get(stock, "stock_as_of"),
            "lead_time_days": _get(stock, "lead_time_days"),
        })
    return result


def stock_live_check(db, sku, country):
    """No fallback to nightly stock: missing live record is not confirmed stock."""
    row = _stock_row(db.live_stock, sku, country)
    if row is None:
        return {"sku": sku, "country": _country(country), "available": False,
                "quantity": 0, "status": "no_live_record"}
    qty = _num(_get(row, "stock_live", "stock", "quantity", default=0)) or 0
    return {"sku": sku, "country": _country(country), "available": qty > 0,
            "quantity": int(qty), "checked_at": _get(row, "checked_at"),
            "status": "available" if qty > 0 else "out_of_stock"}


def order_lookup(db, order_number, postal_code):
    """Return order only if BOTH identifiers match; otherwise return None."""
    order_number, postal_code = _s(order_number), _postcode({"postcode": postal_code})
    if not order_number or not postal_code: return None
    return next((o for o in db.orders if _order_id(o) == order_number and
                 _postcode(o) == postal_code), None)


WEAR_ITEMS = {"tyre", "tyres", "tire", "tires", "tube", "tubes", "brake pad",
              "brake pads", "chain", "chains", "grip", "grips", "saddle", "saddles"}
WARRANTY_YEARS = {"frame": 5, "motor": 2, "battery": 2, "display": 2, "controller": 2}


def _warranty(decision, reason, note=None):
    out = {"decision": decision, "reason": reason}
    if note: out["policy_note"] = note
    return out


def warranty_decision(order, *, component, issue_description="", issue_date=None,
                      battery_cycles=None, battery_health_percent=None, today=None):
    """Rule-based assessment; ambiguous/missing evidence returns needs_human.

    Battery policy conflict: playbook says 2 years/500 cycles and capacity <70%,
    but elsewhere says 6 months. S04 expects covered, so this function follows
    the 2-year/500-cycle rule and flags the contradiction for human clarification.
    """
    component = component.lower().strip()
    delivered = _date(_get(order, "delivered_on", "delivery_date"))
    if not delivered: return _warranty("needs_human", "Missing delivery date")
    issue_day = _date(issue_date) or today or date.today()
    age = (issue_day - delivered).days
    if age < 0: return _warranty("needs_human", "Issue date predates delivery")
    if component in WEAR_ITEMS: return _warranty("not_covered", "Wear item")
    desc = issue_description.lower()
    exclusions = [
        (("accident", "crash", "collision"), "Accident damage is excluded"),
        (("pressure wash", "pressure washing"), "Pressure washing is excluded"),
        (("non-original charger", "third-party charger", "third party charger"),
         "Damage involving a non-original charger is excluded"),
        (("firmware modification", "modified firmware", "tuned firmware"),
         "Firmware modification is listed as an exclusion"),
        (("overload", "overloaded", "payload limit"), "Exceeding payload limits is excluded"),
    ]
    for terms, reason in exclusions:
        if any(term in desc for term in terms): return _warranty("not_covered", reason)
    years = WARRANTY_YEARS.get(component)
    if years is None: return _warranty("needs_human", "Unknown component warranty")
    if age > years * 365.25: return _warranty("not_covered", "Warranty period expired")
    if component == "battery":
        cycles = battery_cycles if battery_cycles is not None else _num(
            _get(order, "battery_cycles", "battery_charge_cycles"))
        health = battery_health_percent if battery_health_percent is not None else _num(
            _get(order, "battery_health_percent", "battery_health"))
        if cycles is None or health is None:
            return _warranty("needs_human", "Missing battery cycles or capacity",
                             "Playbook also contains a conflicting six-month battery clause")
        if cycles > 500: return _warranty("not_covered", "Battery exceeded 500 cycles")
        if health >= 70: return _warranty("not_covered", "Battery capacity is not below 70%")
        return _warranty("covered", "Within 2 years, below 500 cycles and below 70% capacity",
                         "Conflicting six-month battery clause requires client clarification")
    return _warranty("covered", f"{component} is within its warranty period")


def repair_cost_lookup(db, *, part, motor_brand=None, battery_wh=None, workshop_hourly_rate=None):
    rows = []
    for r in db.repair_costs:
        if _s(_get(r, "part", "component")).lower() != part.lower(): continue
        brand = _s(_get(r, "motor_brand")).lower()
        if brand not in {"", "any"} and motor_brand and brand != motor_brand.lower(): continue
        wh = _num(_get(r, "battery_wh"))
        if wh is not None and battery_wh is not None and wh != battery_wh: continue
        rows.append(r)
    if not rows: return None
    r = rows[0]
    part_cost, hours = _num(_get(r, "part_cost", "cost")), _num(_get(r, "labour_hours"))
    if part_cost is None or hours is None or workshop_hourly_rate is None:
        return {"part_cost": part_cost, "labour_hours": hours, "total_estimate": None}
    labour = hours * workshop_hourly_rate
    return {"part_cost": part_cost, "labour_hours": hours,
            "labour_cost": round(labour, 2), "total_estimate": round(part_cost + labour, 2)}


def _distance_km(lat1, lon1, lat2, lon2):
    from math import asin, cos, radians, sin, sqrt
    a = sin(radians(lat2-lat1)/2)**2 + cos(radians(lat1))*cos(radians(lat2))*sin(radians(lon2-lon1)/2)**2
    return 6371 * 2 * asin(sqrt(a))


def workshop_search(db, *, country, postcode, motor_brand=None, required_service=None,
                    warranty_work=False, limit=5):
    """Rank suitable workshops by approximate straight-line distance."""
    target = next((r for r in db.geo_postcodes if
                   _country(_get(r, "country", "country_code")) == _country(country) and
                   _postcode(r) == _postcode({"postcode": postcode})), None)
    if not target: return []
    lat1, lon1 = _num(_get(target, "lat", "latitude")), _num(_get(target, "lon", "longitude"))
    if lat1 is None or lon1 is None: return []
    result = []
    for shop in db.workshops:
        if _country(_get(shop, "country", "country_code")) != _country(country): continue
        status = _s(_get(shop, "status")).lower()
        if status and status not in {"active", "open", "available"}: continue
        services = _get(shop, "services", "capabilities", default=[])
        if isinstance(services, str): services = [services]
        if required_service and required_service.lower() not in {str(x).lower() for x in services}: continue
        brands = _get(shop, "certified_motor_brands", "motor_brands", default=[])
        if isinstance(brands, str): brands = [brands]
        if motor_brand and motor_brand.lower() not in {str(x).lower() for x in brands}: continue
        authorised = _bool(_get(shop, "authorised_warranty_partner", "warranty_authorised", default=False))
        if warranty_work and not authorised: continue
        lat2, lon2 = _num(_get(shop, "lat", "latitude")), _num(_get(shop, "lon", "longitude"))
        if lat2 is None or lon2 is None: continue
        result.append({"id": _get(shop, "id", "workshop_id"), "name": _get(shop, "name"),
                       "city": _get(shop, "city"), "postcode": _get(shop, "postcode", "postal_code"),
                       "phone": _get(shop, "phone"), "services": services, "motor_brands": brands,
                       "authorised_warranty_partner": authorised,
                       "labour_rate": _num(_get(shop, "labour_rate", "hourly_rate")),
                       "distance_km": round(_distance_km(lat1, lon1, lat2, lon2), 1),
                       "availability": _get(shop, "availability"), "notes": _get(shop, "notes")})
    return sorted(result, key=lambda x: x["distance_km"])[:limit]


SAFETY_TERMS = ("smoke", "smoking", "swollen battery", "battery swelling", "burning smell",
                "burning odour", "cracked frame", "brake failure", "brakes failed")
ESCALATION_TERMS = ("furious", "angry", "unacceptable", "lawyer", "legal action",
                    "media", "press", "social media", "post this online")
REFUND_TERMS = ("refund", "money back", "return my money")


def assess_escalation(message, *, warranty_estimate=None, refund_requested=False,
                       legal_or_media_threat=False):
    """All refunds go to a human; also escalate safety, anger and >€250 repairs."""
    msg = message.lower()
    safety = any(x in msg for x in SAFETY_TERMS)
    angry = any(x in msg for x in ESCALATION_TERMS)
    reasons = []
    if safety: reasons.append("safety_event")
    if angry or legal_or_media_threat: reasons.append("angry_customer_or_legal_media_threat")
    if refund_requested or any(x in msg for x in REFUND_TERMS): reasons.append("refund_requires_human")
    if warranty_estimate is not None and warranty_estimate > 250: reasons.append("repair_estimate_over_250")
    return {"escalated": bool(reasons), "escalation_reason": ", ".join(reasons) or None,
            "safety_event": safety, "must_stop_using": safety}


def should_refuse(message):
    """Small keyword guard only; extend with intent classification in the bot."""
    terms = ("write python", "write code", "scrape a website", "medical advice",
             "legal advice", "investment advice", "insurance advice")
    return any(t in message.lower() for t in terms)


if __name__ == "__main__":
    db = DataStore.load()
    print(f"Loaded {len(db.bikes)} bikes, {len(db.orders)} orders, {len(db.workshops)} workshops")
    candidates = inventory_search(db, country="BE", budget=2000)
    print("BE candidates under €2,000:", candidates)
    if candidates:
        print("Live stock for first candidate:", stock_live_check(db, candidates[0]["sku"], "BE"))
