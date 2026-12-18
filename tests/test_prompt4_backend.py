"""Tests for Prompt 4 backend additions: forecast_supply, get_protocol, and local HTTP server."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.handlers import reset_default_local_store
from backend.local_server import app
from backend.operations import forecast_supply, get_protocol, list_protocols
from backend.seed import run_seed


def test_forecast_supply_deterministic_for_seeded_shelters() -> None:
    store, _ = run_seed(use_aws=False, state_file=None)
    shelters = {s["id"]: s for s in store.scan("Shelters")}

    # SHL-01 Kailashpur is well-stocked
    f1 = forecast_supply(shelters["SHL-01"])
    assert f1["alert_level"] == "ok"
    assert f1["needs_resupply"] is False
    assert f1["categories"]["fuel_liters"]["above_reserve"] == 700
    assert f1["categories"]["fuel_liters"]["hours_to_reserve"] == 70.0

    # SHL-02 Gaurikund starts in low_supply_warning with tight fuel/food margin
    f2 = forecast_supply(shelters["SHL-02"])
    assert f2["alert_level"] == "critical"
    assert f2["needs_resupply"] is True
    assert f2["min_hours_to_reserve"] == 1.5
    assert f2["limiting_category"] in ("fuel_liters", "food_rations")
    assert f2["categories"]["fuel_liters"]["status"] == "warning"

    # Custom usage rates work deterministically
    f2_slow = forecast_supply(
        shelters["SHL-02"],
        usage_rates={"beds": 1.0, "fuel_liters": 1.0, "food_rations": 1.0, "medical_kits": 1.0},
    )
    assert f2_slow["min_hours_to_reserve"] == 4.0
    assert f2_slow["limiting_category"] == "medical_kits"

    # Breached reserve is flagged critical
    breached = dict(shelters["SHL-02"], fuel_liters=140)
    f_breached = forecast_supply(breached)
    assert f_breached["alert_level"] == "critical"
    assert f_breached["categories"]["fuel_liters"]["status"] == "breached"
    assert f_breached["categories"]["fuel_liters"]["hours_to_reserve"] == 0.0

    with pytest.raises(ValueError):
        forecast_supply(shelters["SHL-01"], usage_rates={"fuel_liters": 0})


def test_get_protocol_lookup_and_fallback() -> None:
    store, _ = run_seed(use_aws=False, state_file=None)
    all_protocols = list_protocols(store=store)
    assert len(all_protocols) == 6

    proto = get_protocol("avalanche_burial_window", store=store)
    assert proto["found"] is True
    assert proto["id"] == "PROTO-01"
    assert "NOT MEDICAL" in proto["disclaimer"]

    by_id = get_protocol("PROTO-05", store=store)
    assert by_id["found"] is True
    assert by_id["topic"] == "shelter_minimum_reserve"

    missing = get_protocol("nonexistent_topic", store=store)
    assert missing["found"] is False
    assert "NOT MEDICAL" in missing["disclaimer"]


def test_local_server_complete_demo_flow() -> None:
    reset_default_local_store()
    client = TestClient(app)

    assert client.get("/health").status_code == 200

    # 1. Simulate surge in REPLAY mode
    surge_resp = client.post("/surge", json={"mode": "replay", "reset": True})
    assert surge_resp.status_code == 200
    surge_data = surge_resp.json()
    assert surge_data["model_mode"] == "replay"
    assert surge_data["messages_processed"] == 50
    assert surge_data["pending_approval_count"] == 1

    # 2. Verify incidents, helicopter conflict, and protocol basis
    inc_resp = client.get("/incidents")
    assert inc_resp.status_code == 200
    incidents = inc_resp.json()["items"]
    assert len(incidents) == 50

    inc_1 = next(i for i in incidents if i["id"] == "INC-MSG-001")
    inc_2 = next(i for i in incidents if i["id"] == "INC-MSG-002")
    assert inc_1["status"] == "pending_approval"
    assert inc_1["assigned_resource"] == "RES-HEL-01"
    assert inc_1["decision_basis"].startswith("Decision based on:")
    assert inc_2["status"] == "human_review"
    assert len(inc_2["blocked_attempts"]) == 3

    # 3. Protocol endpoint via get_protocol
    proto_resp = client.get(f"/protocols/{inc_1['protocol_topic']}")
    assert proto_resp.status_code == 200
    assert proto_resp.json()["found"] is True

    # 4. Supervisor approves helicopter assignment
    approve_resp = client.post(
        "/approve",
        json={
            "assignment_id": inc_1["assignment_id"],
            "supervisor_id": "sup-demo",
            "approved": True,
        },
    )
    assert approve_resp.status_code == 200
    assert approve_resp.json()["allowed"] is True

    # 5. Resources reflect assigned helicopter
    res_resp = client.get("/resources")
    assert res_resp.status_code == 200
    heli = next(r for r in res_resp.json()["items"] if r["id"] == "RES-HEL-01")
    assert heli["status"] == "assigned"

    # 6. Shelters show SHL-02 low-supply warning with forecast_supply
    shl_resp = client.get("/shelters")
    assert shl_resp.status_code == 200
    shl_02 = next(s for s in shl_resp.json()["items"] if s["id"] == "SHL-02")
    assert shl_02["forecast"]["alert_level"] == "critical"
    assert shl_02["forecast"]["needs_resupply"] is True

    # 7. District graph returns 12 villages and 16 roads
    graph_resp = client.get("/district-graph")
    assert graph_resp.status_code == 200
    assert len(graph_resp.json()["villages"]) == 12
    assert len(graph_resp.json()["roads"]) == 16

    # 8. Audit log includes ALLOW, DENY, and ESCALATED
    audit_resp = client.get("/audit")
    assert audit_resp.status_code == 200
    results = {a["cedar_result"] for a in audit_resp.json()["items"]}
    assert {"ALLOW", "DENY", "ESCALATED"}.issubset(results)
