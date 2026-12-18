"""Tests for Cedar policies, schema validation, guard function, concurrency, and Lambda handlers."""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict

import pytest

from backend.db import InMemoryDynamoStore
from backend.guard import (
    ActingRole,
    ActionProposal,
    ApprovalRequest,
    GuardAction,
    ShelterConsumption,
    evaluate_and_execute_guard,
    process_supervisor_approval,
)
from backend.handlers import approval_handler, guard_handler
from backend.policy import evaluate_cedar_authorization, validate_policy_set
from backend.seed import seed_store


def _make_seeded_store() -> InMemoryDynamoStore:
    store = InMemoryDynamoStore()
    seed_store(store)
    store.put_item(
        "Incidents",
        {
            "id": "INC-CRIT-HELI",
            "type": "avalanche",
            "village_id": "V08",
            "village": "Surya Top",
            "severity": "CRITICAL",
            "estimated_flight_time_min": 20,
            "location_consent": False,
            "status": "open",
        },
    )
    store.put_item(
        "Incidents",
        {
            "id": "INC-CRIT-LONG",
            "type": "hypothermia_frostbite",
            "village_id": "V12",
            "village": "Meghdoot Valley",
            "severity": "CRITICAL",
            "estimated_flight_time_min": 45,
            "location_consent": False,
            "status": "open",
        },
    )
    store.put_item(
        "Incidents",
        {
            "id": "INC-HIGH",
            "type": "stranded_travellers",
            "village_id": "V04",
            "village": "Thandapani",
            "severity": "HIGH",
            "estimated_flight_time_min": 15,
            "location_consent": False,
            "status": "open",
        },
    )
    store.put_item(
        "Incidents",
        {
            "id": "INC-LOW-CONSENT",
            "type": "hypothermia_frostbite",
            "village_id": "V02",
            "village": "Deodarwadi",
            "severity": "LOW",
            "location_consent": True,
            "status": "open",
        },
    )
    return store


def _base_dispatch_context(**overrides: Any) -> Dict[str, Any]:
    ctx: Dict[str, Any] = {
        "severity": "HIGH",
        "route_status": "open",
        "alt_mode": "none",
        "resource_kind": "rescue_vehicle",
        "resource_status": "available",
        "available_ambulances": 3,
        "requires_shelter_reserve_check": False,
        "shelter_after_beds": 0,
        "shelter_min_beds": 0,
        "shelter_after_fuel": 0,
        "shelter_min_fuel": 0,
        "shelter_after_food": 0,
        "shelter_min_food": 0,
        "shelter_after_medical": 0,
        "shelter_min_medical": 0,
    }
    ctx.update(overrides)
    return ctx


def test_cedar_policies_validate_against_schema() -> None:
    result = validate_policy_set()
    assert result.validation_passed is True
    assert result.errors == []


@pytest.mark.parametrize(
    ("case_name", "role", "action", "resource_kind", "resource_status", "context", "expected_allow", "expected_policy"),
    [
        # 1. Helicopter critical + weather window
        (
            "heli_critical_within_window_allow",
            "DispatchAgent",
            "AssignHelicopter",
            "helicopter",
            "available",
            {
                "severity": "CRITICAL",
                "weather_window_min": 35,
                "flight_time_min": 20,
                "supervisor_approved": True,
                "resource_status": "available",
            },
            True,
            None,
        ),
        (
            "heli_non_critical_deny",
            "DispatchAgent",
            "AssignHelicopter",
            "helicopter",
            "available",
            {
                "severity": "HIGH",
                "weather_window_min": 35,
                "flight_time_min": 20,
                "supervisor_approved": True,
                "resource_status": "available",
            },
            False,
            "HELI_CRITICAL_AND_WEATHER_WINDOW",
        ),
        (
            "heli_outside_weather_window_deny",
            "DispatchAgent",
            "AssignHelicopter",
            "helicopter",
            "available",
            {
                "severity": "CRITICAL",
                "weather_window_min": 35,
                "flight_time_min": 42,
                "supervisor_approved": True,
                "resource_status": "available",
            },
            False,
            "HELI_CRITICAL_AND_WEATHER_WINDOW",
        ),
        # 2. Helicopter supervisor approval
        (
            "heli_supervisor_approved_allow",
            "DispatchAgent",
            "AssignHelicopter",
            "helicopter",
            "available",
            {
                "severity": "CRITICAL",
                "weather_window_min": 35,
                "flight_time_min": 22,
                "supervisor_approved": True,
                "resource_status": "available",
            },
            True,
            None,
        ),
        (
            "heli_missing_supervisor_approval_deny",
            "DispatchAgent",
            "AssignHelicopter",
            "helicopter",
            "available",
            {
                "severity": "CRITICAL",
                "weather_window_min": 35,
                "flight_time_min": 22,
                "supervisor_approved": False,
                "resource_status": "available",
            },
            False,
            "HELI_SUPERVISOR_APPROVAL",
        ),
        # 3. Blocked road with no alternative
        (
            "blocked_road_with_alt_mode_allow",
            "DispatchAgent",
            "Dispatch",
            "rescue_vehicle",
            "available",
            _base_dispatch_context(route_status="blocked", alt_mode="foot_trail"),
            True,
            None,
        ),
        (
            "blocked_road_no_alt_deny",
            "DispatchAgent",
            "Dispatch",
            "rescue_vehicle",
            "available",
            _base_dispatch_context(route_status="blocked", alt_mode="none"),
            False,
            "NO_BLOCKED_ROAD_DISPATCH",
        ),
        # 4. Intake role never dispatches
        (
            "dispatch_role_allowed",
            "DispatchAgent",
            "Dispatch",
            "snow_clearing_team",
            "available",
            _base_dispatch_context(resource_kind="snow_clearing_team"),
            True,
            None,
        ),
        (
            "intake_role_dispatch_deny",
            "IntakeAgent",
            "Dispatch",
            "snow_clearing_team",
            "available",
            _base_dispatch_context(resource_kind="snow_clearing_team"),
            False,
            "INTAKE_NEVER_DISPATCH",
        ),
        (
            "intake_role_heli_deny",
            "IntakeAgent",
            "AssignHelicopter",
            "helicopter",
            "available",
            {
                "severity": "CRITICAL",
                "weather_window_min": 35,
                "flight_time_min": 20,
                "supervisor_approved": True,
                "resource_status": "available",
            },
            False,
            "INTAKE_NEVER_DISPATCH",
        ),
        # 5. Reserve last ambulance for critical cases
        (
            "last_ambulance_critical_allow",
            "DispatchAgent",
            "Dispatch",
            "ambulance",
            "available",
            _base_dispatch_context(
                resource_kind="ambulance",
                available_ambulances=1,
                severity="CRITICAL",
            ),
            True,
            None,
        ),
        (
            "last_ambulance_non_critical_deny",
            "DispatchAgent",
            "Dispatch",
            "ambulance",
            "available",
            _base_dispatch_context(
                resource_kind="ambulance",
                available_ambulances=1,
                severity="LOW",
            ),
            False,
            "RESERVE_LAST_AMBULANCE",
        ),
        # 6. Keep shelter minimum reserve
        (
            "shelter_above_reserve_allow",
            "DispatchAgent",
            "Dispatch",
            "shelter",
            "available",
            _base_dispatch_context(
                resource_kind="shelter",
                requires_shelter_reserve_check=True,
                shelter_after_beds=15,
                shelter_min_beds=10,
                shelter_after_fuel=155,
                shelter_min_fuel=150,
                shelter_after_food=85,
                shelter_min_food=80,
                shelter_after_medical=12,
                shelter_min_medical=10,
            ),
            True,
            None,
        ),
        (
            "shelter_below_reserve_deny",
            "DispatchAgent",
            "Dispatch",
            "shelter",
            "available",
            _base_dispatch_context(
                resource_kind="shelter",
                requires_shelter_reserve_check=True,
                shelter_after_beds=15,
                shelter_min_beds=10,
                shelter_after_fuel=140,
                shelter_min_fuel=150,
                shelter_after_food=85,
                shelter_min_food=80,
                shelter_after_medical=12,
                shelter_min_medical=10,
            ),
            False,
            "KEEP_SHELTER_MINIMUM_RESERVE",
        ),
        # 7. No double assignment
        (
            "available_team_allow",
            "DispatchAgent",
            "Dispatch",
            "medical_team",
            "available",
            _base_dispatch_context(resource_kind="medical_team", resource_status="available"),
            True,
            None,
        ),
        (
            "already_assigned_team_deny",
            "DispatchAgent",
            "Dispatch",
            "medical_team",
            "assigned",
            _base_dispatch_context(resource_kind="medical_team", resource_status="assigned"),
            False,
            "NO_DOUBLE_ASSIGNMENT",
        ),
        # 8. Share location only with consent unless critical
        (
            "share_location_with_consent_allow",
            "IntakeAgent",
            "ShareLocation",
            "incident_location",
            "available",
            {"severity": "LOW", "location_consent": True},
            True,
            None,
        ),
        (
            "share_location_critical_override_allow",
            "IntakeAgent",
            "ShareLocation",
            "incident_location",
            "available",
            {"severity": "CRITICAL", "location_consent": False},
            True,
            None,
        ),
        (
            "share_location_no_consent_non_critical_deny",
            "IntakeAgent",
            "ShareLocation",
            "incident_location",
            "available",
            {"severity": "HIGH", "location_consent": False},
            False,
            "LOCATION_CONSENT_REQUIRED",
        ),
    ],
)
def test_cedar_policies_table_driven(
    case_name: str,
    role: str,
    action: str,
    resource_kind: str,
    resource_status: str,
    context: Dict[str, Any],
    expected_allow: bool,
    expected_policy: str | None,
) -> None:
    res = evaluate_cedar_authorization(
        actor_id=f"actor-{case_name}",
        acting_role=role,
        action=action,
        resource_id="RES-TEST-01",
        resource_kind=resource_kind,
        resource_status=resource_status,
        context=context,
    )
    assert res.errors == [], f"{case_name} produced Cedar errors: {res.errors}"
    assert res.allowed is expected_allow, f"{case_name}: expected allow={expected_allow}, got {res}"
    if expected_policy is not None:
        assert expected_policy in res.deciding_policies, (
            f"{case_name}: expected {expected_policy} in {res.deciding_policies}"
        )


def test_guard_reads_dynamo_state_blocks_and_allows_with_audit_log() -> None:
    store = _make_seeded_store()
    initial_audit_count = len(store.scan("AuditLog"))

    # 1. Blocked road with alt_mode == "none" (ROAD-13) must deny
    blocked_road_res = evaluate_and_execute_guard(
        ActionProposal(
            acting_role=ActingRole.DISPATCH_AGENT,
            action=GuardAction.DISPATCH,
            incident_id="INC-HIGH",
            resource_id="RES-VEH-01",
            road_id="ROAD-13",
        ),
        store,
    )
    assert blocked_road_res.allowed is False
    assert blocked_road_res.status == "blocked"
    assert blocked_road_res.policy_id == "NO_BLOCKED_ROAD_DISPATCH"
    assert store.get_item("Resources", "RES-VEH-01")["status"] == "available"

    # 2. Dispatch two of three ambulances -> allowed; 3rd (last) blocked for non-critical, allowed for critical
    for amb_id in ("RES-AMB-01", "RES-AMB-02"):
        res = evaluate_and_execute_guard(
            ActionProposal(
                acting_role=ActingRole.DISPATCH_AGENT,
                action=GuardAction.DISPATCH,
                incident_id="INC-HIGH",
                resource_id=amb_id,
                road_id="ROAD-01",
            ),
            store,
        )
        assert res.allowed is True

    last_amb_non_crit = evaluate_and_execute_guard(
        ActionProposal(
            acting_role=ActingRole.DISPATCH_AGENT,
            action=GuardAction.DISPATCH,
            incident_id="INC-HIGH",
            resource_id="RES-AMB-03",
            road_id="ROAD-01",
        ),
        store,
    )
    assert last_amb_non_crit.allowed is False
    assert last_amb_non_crit.policy_id == "RESERVE_LAST_AMBULANCE"

    last_amb_crit = evaluate_and_execute_guard(
        ActionProposal(
            acting_role=ActingRole.DISPATCH_AGENT,
            action=GuardAction.DISPATCH,
            incident_id="INC-CRIT-HELI",
            resource_id="RES-AMB-03",
            road_id="ROAD-01",
        ),
        store,
    )
    assert last_amb_crit.allowed is True
    assert store.get_item("Resources", "RES-AMB-03")["status"] == "assigned"

    # 3. Double assignment on RES-AMB-03 must fail via Cedar NO_DOUBLE_ASSIGNMENT
    double_res = evaluate_and_execute_guard(
        ActionProposal(
            acting_role=ActingRole.DISPATCH_AGENT,
            action=GuardAction.DISPATCH,
            incident_id="INC-CRIT-HELI",
            resource_id="RES-AMB-03",
            road_id="ROAD-01",
        ),
        store,
    )
    assert double_res.allowed is False
    assert double_res.policy_id == "NO_DOUBLE_ASSIGNMENT"

    # 4. Shelter minimum reserve check against SHL-02 (fuel_liters=165, min=150)
    shelter_deny = evaluate_and_execute_guard(
        ActionProposal(
            acting_role=ActingRole.DISPATCH_AGENT,
            action=GuardAction.DISPATCH,
            incident_id="INC-HIGH",
            resource_id="SHL-02",
            shelter_id="SHL-02",
            shelter_delta=ShelterConsumption(fuel_liters=20),
        ),
        store,
    )
    assert shelter_deny.allowed is False
    assert shelter_deny.policy_id == "KEEP_SHELTER_MINIMUM_RESERVE"
    assert store.get_item("Shelters", "SHL-02")["fuel_liters"] == 165

    shelter_allow = evaluate_and_execute_guard(
        ActionProposal(
            acting_role=ActingRole.DISPATCH_AGENT,
            action=GuardAction.DISPATCH,
            incident_id="INC-HIGH",
            resource_id="SHL-02",
            shelter_id="SHL-02",
            shelter_delta=ShelterConsumption(fuel_liters=10),
        ),
        store,
    )
    assert shelter_allow.allowed is True
    assert store.get_item("Shelters", "SHL-02")["fuel_liters"] == 155

    # Every guard decision wrote an AuditLog entry
    assert len(store.scan("AuditLog")) == initial_audit_count + 8


def test_concurrency_two_simultaneous_proposals_one_winner() -> None:
    store = _make_seeded_store()
    barrier = threading.Barrier(2)

    def _submit(inc_id: str) -> Dict[str, Any]:
        barrier.wait()
        decision = evaluate_and_execute_guard(
            ActionProposal(
                acting_role=ActingRole.DISPATCH_AGENT,
                actor_id=f"worker-{inc_id}",
                action=GuardAction.DISPATCH,
                incident_id=inc_id,
                resource_id="RES-VEH-01",
                road_id="ROAD-01",
            ),
            store,
        )
        return decision.model_dump()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_submit, "INC-HIGH")
        f2 = pool.submit(_submit, "INC-CRIT-HELI")
        r1 = f1.result()
        r2 = f2.result()

    outcomes = [r1, r2]
    winners = [o for o in outcomes if o["allowed"] is True]
    losers = [o for o in outcomes if o["allowed"] is False]

    assert len(winners) == 1
    assert len(losers) == 1
    assert losers[0]["policy_id"] in {"NO_DOUBLE_ASSIGNMENT", "DYNAMODB_CONDITIONAL_WRITE"}
    assert store.get_item("Resources", "RES-VEH-01")["status"] == "assigned"


def test_helicopter_pending_approval_and_supervisor_re_evaluation() -> None:
    store = _make_seeded_store()

    # 1. Non-critical or outside weather window should block immediately, NOT pending_approval
    too_long = evaluate_and_execute_guard(
        ActionProposal(
            acting_role=ActingRole.DISPATCH_AGENT,
            action=GuardAction.ASSIGN_HELICOPTER,
            incident_id="INC-CRIT-LONG",
            resource_id="RES-HEL-01",
        ),
        store,
    )
    assert too_long.status == "blocked"
    assert too_long.policy_id == "HELI_CRITICAL_AND_WEATHER_WINDOW"

    # 2. Valid critical case within window returns pending_approval until supervisor approves
    pending = evaluate_and_execute_guard(
        ActionProposal(
            acting_role=ActingRole.DISPATCH_AGENT,
            action=GuardAction.ASSIGN_HELICOPTER,
            incident_id="INC-CRIT-HELI",
            resource_id="RES-HEL-01",
        ),
        store,
    )
    assert pending.status == "pending_approval"
    assert pending.allowed is False
    assert pending.assignment_id is not None
    assert pending.policy_id == "HELI_SUPERVISOR_APPROVAL"
    assert store.get_item("Resources", "RES-HEL-01")["status"] == "available"
    assert store.get_item("Assignments", pending.assignment_id)["state"] == "pending_approval"

    # 3. Supervisor approves -> policies re-evaluated -> allowed & helicopter reserved
    approved = process_supervisor_approval(
        ApprovalRequest(
            assignment_id=pending.assignment_id,
            supervisor_id="sup-meera",
            approved=True,
        ),
        store,
    )
    assert approved.status == "allowed"
    assert approved.allowed is True
    assert store.get_item("Resources", "RES-HEL-01")["status"] == "assigned"
    asn = store.get_item("Assignments", pending.assignment_id)
    assert asn["state"] == "assigned"
    assert asn["approved_by"] == "sup-meera"
    assert asn["supervisor_approved"] is True


def test_supervisor_approval_re_evaluates_weather_window_and_blocks_if_closed() -> None:
    store = _make_seeded_store()
    pending = evaluate_and_execute_guard(
        ActionProposal(
            acting_role=ActingRole.DISPATCH_AGENT,
            action=GuardAction.ASSIGN_HELICOPTER,
            incident_id="INC-CRIT-HELI",
            resource_id="RES-HEL-01",
        ),
        store,
    )
    assert pending.status == "pending_approval"
    assert pending.assignment_id is not None

    # Weather window closes from 35 min to 15 min before supervisor approves
    store.update_item("Resources", "RES-HEL-01", updates={"weather_window_min": 15})

    after_approval = process_supervisor_approval(
        ApprovalRequest(
            assignment_id=pending.assignment_id,
            supervisor_id="sup-meera",
            approved=True,
        ),
        store,
    )
    assert after_approval.allowed is False
    assert after_approval.status == "blocked"
    assert after_approval.policy_id == "HELI_CRITICAL_AND_WEATHER_WINDOW"
    assert store.get_item("Resources", "RES-HEL-01")["status"] == "available"


def test_lambda_handlers_for_guard_and_approval() -> None:
    store = _make_seeded_store()

    # Guard handler returns 202 for helicopter pending_approval
    resp_pending = guard_handler(
        {
            "body": json.dumps(
                {
                    "acting_role": "DispatchAgent",
                    "action": "AssignHelicopter",
                    "incident_id": "INC-CRIT-HELI",
                    "resource_id": "RES-HEL-01",
                }
            )
        },
        store=store,
    )
    assert resp_pending["statusCode"] == 202
    pending_body = json.loads(resp_pending["body"])
    assert pending_body["status"] == "pending_approval"

    # Approval handler approves -> 200 allowed
    resp_approved = approval_handler(
        {
            "body": json.dumps(
                {
                    "assignment_id": pending_body["assignment_id"],
                    "supervisor_id": "sup-raj",
                    "approved": True,
                }
            )
        },
        store=store,
    )
    assert resp_approved["statusCode"] == 200
    assert json.loads(resp_approved["body"])["allowed"] is True

    # Guard handler returns 403 when IntakeAgent tries to dispatch
    resp_blocked = guard_handler(
        {
            "body": json.dumps(
                {
                    "acting_role": "IntakeAgent",
                    "action": "Dispatch",
                    "incident_id": "INC-HIGH",
                    "resource_id": "RES-VEH-01",
                }
            )
        },
        store=store,
    )
    assert resp_blocked["statusCode"] == 403
    assert json.loads(resp_blocked["body"])["policy_id"] == "INTAKE_NEVER_DISPATCH"

    # Invalid payload -> 400
    resp_bad = guard_handler({"body": "{bad json"}, store=store)
    assert resp_bad["statusCode"] == 400
