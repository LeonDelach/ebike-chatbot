"""Stage 1 rules (buying): which bikes the customer may be offered, and stock.

Each stock row holds the nightly snapshot (snapshot_stock, used to shortlist) and the live
check (stock, the truth before recommending). Lead times that contradicted zero stock were
blanked in preprocessing: lead_time_days None means the restock time is unknown.
"""
from __future__ import annotations

from bot.data import DataStore, boolean, country as _country, num, s, sku as _sku

BUDGET_TOLERANCE = 1.05   # at most 5% over the customer's budget


def product_detail(db: DataStore, sku_or_model: str):
    """Product record by SKU (EB-URB-02) or model name (Urbo 2, case and spaces ignored)."""
    key = s(sku_or_model)
    norm = lambda v: "".join(s(v).lower().split())
    return db.bike(key.upper()) or next((b for b in db.bikes if norm(b.get("model")) == norm(key)), None)


def fits_rider(bike, height_cm):
    """True when the rider height is within the bike's range (or either is unknown)."""
    low, high = num(bike.get("rider_height_min_cm")), num(bike.get("rider_height_max_cm"))
    h = num(height_cm)
    if h is None: return True
    return (low is None or h >= low) and (high is None or h <= high)


def product_is_eligible(bike, *, country, budget=None, category=None, rider_height_cm=None):
    """Returns (eligible, reasons)."""
    reasons = []
    if s(bike.get("status")).lower() != "active": reasons.append("product is not active")
    price = num(bike.get("price_eur"))
    if price is None: reasons.append("missing/invalid price")
    elif budget is not None and price > float(budget) * BUDGET_TOLERANCE:
        reasons.append("price exceeds 5% budget tolerance")
    if category and s(bike.get("category")).lower() != category.lower():
        reasons.append("category mismatch")
    if not fits_rider(bike, rider_height_cm):
        reasons.append(f"rider height {rider_height_cm} cm outside the bike's range "
                       f"({bike.get('rider_height_min_cm')}-{bike.get('rider_height_max_cm')} cm)")
    return not reasons, reasons


def _stock_row(db, sku, country):
    return next((r for r in db.stock if _sku(r) == sku and _country(r.get("country")) == _country(country)), None)


def shipping_allowed(db, sku, country):
    row = _stock_row(db, sku, country)
    return bool(row and boolean(row.get("ships_to_country", False)))


def inventory_search(db, *, country, budget=None, category=None, rider_height_cm=None, required_tags=None,
                     include_out_of_stock=False):
    """Nightly-stock shortlist. Verify every final candidate with live stock.

    Discontinued, non-shipping and over-budget (+5%) bikes are always excluded, and so are
    bikes that don't fit the rider's height when it is known.
    include_out_of_stock=True also returns eligible bikes with no nightly stock
    (with their lead time), for the "nothing in stock" case.
    """
    result, wanted = [], {x.lower() for x in (required_tags or [])}
    for bike in db.bikes:
        ok, _ = product_is_eligible(bike, country=country, budget=budget, category=category,
                                    rider_height_cm=rider_height_cm)
        sku = _sku(bike)
        if not ok or not sku or not shipping_allowed(db, sku, country): continue
        tags = [str(t).lower() for t in bike.get("tags") or []]
        if wanted and not wanted.issubset(tags): continue
        stock = _stock_row(db, sku, country)
        qty = num(stock.get("snapshot_stock")) or 0
        if qty <= 0 and not include_out_of_stock: continue
        result.append({
            "sku": sku, "model": bike.get("model"),
            "price_eur": num(bike.get("price_eur")),
            "category": bike.get("category"),
            "tags": tags,
            "range_km_typical": num(bike.get("range_km_typical")),
            "range_km_claimed": num(bike.get("range_km_claimed")),
            "speed_class": bike.get("speed_class"),
            "rider_height_min_cm": bike.get("rider_height_min_cm"),
            "rider_height_max_cm": bike.get("rider_height_max_cm"),
            "nightly_stock": int(qty), "stock_as_of": stock.get("snapshot_as_of"),
            "lead_time_days": stock.get("lead_time_days"),
        })
    return result


def stock_live_check(db, sku, country):
    """No fallback to nightly stock: a missing live record is not confirmed stock."""
    row = _stock_row(db, sku, country)
    if row is None:
        return {"sku": sku, "country": _country(country), "available": False,
                "quantity": 0, "status": "no_live_record"}
    qty = num(row.get("stock")) or 0
    return {"sku": sku, "country": _country(country), "available": qty > 0,
            "quantity": int(qty), "checked_at": row.get("as_of"),
            "status": "available" if qty > 0 else "out_of_stock"}
