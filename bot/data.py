"""Loads the data files once, plus small parsing helpers shared by the rule modules.

Everything comes from the cleaned files that notebooks/preprocessing.ipynb writes to
"preprocessed data/". The raw files in data/ are never modified.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _rows(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8-sig") as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError(f"Expected a list of records in {path}")
    return data


def s(value): return str(value).strip() if value is not None else ""
def country(value): return s(value).upper()
def sku(row): return s(row.get("sku"))
def postcode(value): return "".join(s(value).upper().split())


def num(value):
    if value is None or isinstance(value, bool): return None
    try: return float("".join(str(value).split()).replace(",", "."))
    except (ValueError, TypeError): return None


def boolean(value):
    if isinstance(value, bool): return value
    return s(value).lower() in {"true", "1", "yes", "y"}


def to_date(value):
    if not value: return None
    try: return date.fromisoformat(s(value)[:10])
    except ValueError: return None


@dataclass
class DataStore:
    bikes: list[dict]
    stock: list[dict]           # one row per sku + country: live stock and the nightly snapshot
    orders: list[dict]
    workshops: list[dict]
    repair_costs: list[dict]
    geo_postcodes: list[dict]
    recalls: list[dict]
    evidence: list[dict]
    service_records: list[dict]

    @classmethod
    def load(cls, clean_dir=ROOT / "preprocessed data"):
        c = Path(clean_dir)
        return cls(
            bikes=_rows(c / "bikes_clean.json"),
            stock=_rows(c / "stock_clean.json"),
            orders=_rows(c / "orders_clean.json"),
            workshops=_rows(c / "workshops_clean.json"),
            repair_costs=_rows(c / "repair_costs_clean.json"),
            geo_postcodes=_rows(c / "geo_postcodes_clean.json"),
            recalls=_rows(c / "recalls.json"),
            evidence=_rows(c / "order_evidence.json"),
            service_records=_rows(c / "order_service_records.json"),
        )

    def bike(self, sku_):
        return next((b for b in self.bikes if sku(b) == sku_), None)

    def workshop(self, workshop_id):
        return next((w for w in self.workshops if w["id"] == workshop_id), None)

    def recall(self, recall_id):
        return next((r for r in self.recalls if r["recall_id"] == recall_id), None)
