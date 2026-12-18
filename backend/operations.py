"""Deterministic supply forecasting and protocol lookup helpers for Vigilance.

Simulation only — all shelter metrics and protocol notes are synthetic demo content.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from backend.db import AwsDynamoStore, InMemoryDynamoStore
from backend.generate_data import DEFAULT_DATA_DIR, PROTOCOL_DISCLAIMER

StoreType = Union[InMemoryDynamoStore, AwsDynamoStore]

DEFAULT_USAGE_RATES_PER_HOUR: Dict[str, float] = {
    "beds": 4.0,
    "fuel_liters": 10.0,
    "food_rations": 8.0,
    "medical_kits": 2.0,
}

_SHELTER_STOCK_FIELDS: Dict[str, str] = {
    "beds": "beds_free",
    "fuel_liters": "fuel_liters",
    "food_rations": "food_rations",
    "medical_kits": "medical_kits",
}


def _load_protocols_from_disk(protocols_path: Path) -> List[Dict[str, Any]]:
    if not protocols_path.exists():
        return []
    raw = json.loads(protocols_path.read_text(encoding="utf-8"))
    return list(raw) if isinstance(raw, list) else []


def list_protocols(
    store: Optional[StoreType] = None,
    *,
    protocols_path: Path = DEFAULT_DATA_DIR / "protocols.json",
) -> List[Dict[str, Any]]:
    """Return synthetic protocol notes from store or fallback JSON, sorted by ID."""
    protocols: List[Dict[str, Any]] = []
    if store is not None:
        protocols = store.scan("Protocols")
    if not protocols:
        protocols = _load_protocols_from_disk(protocols_path)
    return sorted(protocols, key=lambda p: str(p.get("id", "")))


def get_protocol(
    topic: str,
    store: Optional[StoreType] = None,
    *,
    protocols_path: Path = DEFAULT_DATA_DIR / "protocols.json",
) -> Dict[str, Any]:
    """Retrieve a synthetic guidance protocol note by topic, ID, or keyword."""
    protocols = list_protocols(store=store, protocols_path=protocols_path)
    topic_lower = topic.lower().strip()
    if not topic_lower:
        return {
            "found": False,
            "topic": topic,
            "disclaimer": PROTOCOL_DISCLAIMER,
            "is_simulation": True,
        }

    for proto in protocols:
        if (
            str(proto.get("topic", "")).lower() == topic_lower
            or str(proto.get("id", "")).lower() == topic_lower
        ):
            return {"found": True, **proto}

    for proto in protocols:
        haystack = f"{proto.get('topic', '')} {proto.get('title', '')} {proto.get('text', '')}".lower()
        if topic_lower in haystack:
            return {"found": True, **proto}

    return {
        "found": False,
        "topic": topic,
        "disclaimer": PROTOCOL_DISCLAIMER,
        "is_simulation": True,
    }


def forecast_supply(
    shelter: Dict[str, Any],
    usage_rates: Optional[Dict[str, float]] = None,
    *,
    warning_threshold_hours: float = 3.0,
) -> Dict[str, Any]:
    """Compute deterministic stock / usage-rate runway against shelter minimum reserves."""
    rates = {**DEFAULT_USAGE_RATES_PER_HOUR, **(usage_rates or {})}
    min_reserve = shelter.get("minimum_reserve") or {}
    categories: Dict[str, Dict[str, Any]] = {}

    min_hours_to_reserve: Optional[float] = None
    limiting_category: Optional[str] = None
    any_breached = False
    any_warning = False

    for category, stock_field in _SHELTER_STOCK_FIELDS.items():
        current = int(shelter.get(stock_field, 0) or 0)
        reserve = int(min_reserve.get(category, 0) or 0)
        rate = float(rates.get(category, DEFAULT_USAGE_RATES_PER_HOUR[category]))
        if rate <= 0:
            raise ValueError(f"Usage rate for '{category}' must be positive, got {rate}.")

        above_reserve = current - reserve
        hours_to_reserve = round(max(0, above_reserve) / rate, 2)
        hours_to_depletion = round(max(0, current) / rate, 2)

        if above_reserve <= 0:
            cat_status = "breached"
            any_breached = True
        elif hours_to_reserve <= warning_threshold_hours:
            cat_status = "warning"
            any_warning = True
        else:
            cat_status = "ok"

        categories[category] = {
            "current": current,
            "minimum_reserve": reserve,
            "above_reserve": above_reserve,
            "usage_rate_per_hour": rate,
            "hours_to_reserve": hours_to_reserve,
            "hours_to_depletion": hours_to_depletion,
            "status": cat_status,
        }

        if min_hours_to_reserve is None or hours_to_reserve < min_hours_to_reserve:
            min_hours_to_reserve = hours_to_reserve
            limiting_category = category

    effective_min_hours = min_hours_to_reserve if min_hours_to_reserve is not None else 0.0
    shelter_status = str(shelter.get("status", "operational"))

    if any_breached or (shelter_status == "low_supply_warning" and effective_min_hours <= 2.0):
        alert_level = "critical"
    elif any_warning or shelter_status == "low_supply_warning":
        alert_level = "warning"
    else:
        alert_level = "ok"

    return {
        "shelter_id": shelter.get("id"),
        "shelter_name": shelter.get("name"),
        "village_id": shelter.get("village_id"),
        "village": shelter.get("village"),
        "shelter_status": shelter_status,
        "alert_level": alert_level,
        "needs_resupply": alert_level in ("warning", "critical"),
        "min_hours_to_reserve": effective_min_hours,
        "limiting_category": limiting_category,
        "categories": categories,
        "is_simulation": True,
    }
