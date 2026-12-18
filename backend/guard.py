"""Guard function and supervisor approval workflow for Vigilance.

Reads live state from DynamoDB (or local InMemoryDynamoStore), builds Cedar
context, checks written Cedar policies, enforces single-winner reservations
via DynamoDB conditional writes, and records every decision in AuditLog.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional, Union

from pydantic import BaseModel, Field

from backend.db import AwsDynamoStore, ConditionalCheckFailedError, InMemoryDynamoStore
from backend.policy import evaluate_cedar_authorization

StoreType = Union[InMemoryDynamoStore, AwsDynamoStore]


class ActingRole(str, Enum):
    INTAKE_AGENT = "IntakeAgent"
    TRIAGE_AGENT = "TriageAgent"
    DISPATCH_AGENT = "DispatchAgent"
    SUPERVISOR = "Supervisor"


class GuardAction(str, Enum):
    DISPATCH = "Dispatch"
    ASSIGN_HELICOPTER = "AssignHelicopter"
    SHARE_LOCATION = "ShareLocation"


class ShelterConsumption(BaseModel):
    beds: int = Field(default=0, ge=0)
    fuel_liters: int = Field(default=0, ge=0)
    food_rations: int = Field(default=0, ge=0)
    medical_kits: int = Field(default=0, ge=0)


class ActionProposal(BaseModel):
    proposal_id: Optional[str] = None
    acting_role: ActingRole
    actor_id: str = "dispatch-agent-1"
    action: GuardAction
    incident_id: str
    resource_id: str
    road_id: Optional[str] = None
    shelter_id: Optional[str] = None
    shelter_delta: ShelterConsumption = Field(default_factory=ShelterConsumption)
    flight_time_min: Optional[int] = None
    location_consent: Optional[bool] = None
    supervisor_approved: bool = False
    assignment_id: Optional[str] = None


class ApprovalRequest(BaseModel):
    assignment_id: str
    supervisor_id: str = "supervisor-1"
    approved: bool = True
    notes: Optional[str] = None


class GuardDecision(BaseModel):
    status: str  # "allowed" | "blocked" | "pending_approval" | "rejected"
    allowed: bool
    action: str
    acting_role: str
    incident_id: str
    resource_id: str
    assignment_id: Optional[str] = None
    audit_id: str
    policy_id: Optional[str] = None
    deciding_policies: List[str] = Field(default_factory=list)
    reason: str
    cedar_context: Dict[str, Any] = Field(default_factory=dict)


def _as_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_audit(
    store: StoreType,
    *,
    agent: str,
    action: str,
    cedar_result: str,
    reason: str,
    policy_id: Optional[str],
    incident_id: str,
    resource_id: str,
    assignment_id: Optional[str] = None,
    deciding_policies: Optional[List[str]] = None,
) -> str:
    audit_id = f"AUD-{uuid.uuid4().hex[:12].upper()}"
    store.put_item(
        "AuditLog",
        {
            "id": audit_id,
            "time": _now_iso(),
            "agent": agent,
            "action": action,
            "cedar_result": cedar_result,
            "policy_id": policy_id,
            "deciding_policies": deciding_policies or ([policy_id] if policy_id else []),
            "incident_id": incident_id,
            "resource_id": resource_id,
            "assignment_id": assignment_id,
            "reason": reason,
            "is_simulation": True,
        },
    )
    return audit_id


def _reject_missing_state(
    store: StoreType,
    proposal: ActionProposal,
    policy_id: str,
    reason: str,
) -> GuardDecision:
    audit_id = _write_audit(
        store,
        agent=f"{proposal.acting_role.value}:{proposal.actor_id}",
        action=proposal.action.value,
        cedar_result="DENY",
        reason=reason,
        policy_id=policy_id,
        incident_id=proposal.incident_id,
        resource_id=proposal.resource_id,
    )
    return GuardDecision(
        status="blocked",
        allowed=False,
        action=proposal.action.value,
        acting_role=proposal.acting_role.value,
        incident_id=proposal.incident_id,
        resource_id=proposal.resource_id,
        audit_id=audit_id,
        policy_id=policy_id,
        deciding_policies=[policy_id],
        reason=reason,
    )


def evaluate_and_execute_guard(proposal: ActionProposal, store: StoreType) -> GuardDecision:
    """Read state, evaluate Cedar policies, conditionally reserve on allow, and log to AuditLog."""
    incident = store.get_item("Incidents", proposal.incident_id)
    if incident is None:
        return _reject_missing_state(
            store,
            proposal,
            "INCIDENT_NOT_FOUND",
            f"Incident '{proposal.incident_id}' was not found in Incidents table.",
        )

    severity = _as_str(incident.get("severity"), "LOW")

    # Resolve target resource (or shelter / location target)
    resource = store.get_item("Resources", proposal.resource_id)
    target_shelter_id = proposal.shelter_id
    shelter: Optional[Dict[str, Any]] = None

    if resource is None and proposal.action == GuardAction.SHARE_LOCATION:
        resource_kind = "incident_location"
        resource_status = "available"
    elif resource is None:
        # Allow direct shelter allocation proposals targeting a Shelter ID
        candidate_shelter = store.get_item("Shelters", proposal.resource_id)
        if candidate_shelter is not None:
            shelter = candidate_shelter
            target_shelter_id = candidate_shelter["id"]
            resource_kind = "shelter"
            resource_status = "available"
        else:
            return _reject_missing_state(
                store,
                proposal,
                "RESOURCE_NOT_FOUND",
                f"Resource '{proposal.resource_id}' was not found in Resources table.",
            )
    else:
        resource_kind = _as_str(resource.get("kind"), "unknown")
        resource_status = _as_str(resource.get("status"), "unknown")

    if target_shelter_id is not None and shelter is None:
        shelter = store.get_item("Shelters", target_shelter_id)
        if shelter is None:
            return _reject_missing_state(
                store,
                proposal,
                "SHELTER_NOT_FOUND",
                f"Shelter '{target_shelter_id}' was not found in Shelters table.",
            )

    # Resolve road status if road_id is supplied
    route_status = "open"
    alt_mode = "none"
    if proposal.road_id is not None:
        road = store.get_item("Roads", proposal.road_id)
        if road is None:
            return _reject_missing_state(
                store,
                proposal,
                "ROAD_NOT_FOUND",
                f"Road '{proposal.road_id}' was not found in Roads table.",
            )
        route_status = _as_str(road.get("status"), "blocked")
        alt_mode = _as_str(road.get("alt_mode"), "none")

    # Build action-specific Cedar context from live DynamoDB state
    if proposal.action == GuardAction.ASSIGN_HELICOPTER:
        if resource is None or resource_kind != "helicopter":
            return _reject_missing_state(
                store,
                proposal,
                "NOT_A_HELICOPTER",
                f"Resource '{proposal.resource_id}' is not a helicopter.",
            )
        weather_window_min = int(resource.get("weather_window_min") or 0)
        # Subtract flight time committed by other pending helicopter assignments
        for asn in store.scan("Assignments"):
            if (
                asn.get("resource_id") == resource["id"]
                and asn.get("state") == "pending_approval"
                and asn.get("id") != proposal.assignment_id
            ):
                committed = int(
                    asn.get("flight_time_min")
                    or (asn.get("proposal") or {}).get("flight_time_min")
                    or 0
                )
                weather_window_min = max(0, weather_window_min - committed)
        flight_time_min = int(
            proposal.flight_time_min
            if proposal.flight_time_min is not None
            else (incident.get("estimated_flight_time_min") or 999)
        )
        supervisor_approved = bool(proposal.supervisor_approved)
        if not supervisor_approved and proposal.assignment_id:
            existing_assignment = store.get_item("Assignments", proposal.assignment_id)
            if existing_assignment is not None:
                supervisor_approved = bool(existing_assignment.get("supervisor_approved", False))

        cedar_context: Dict[str, Any] = {
            "severity": severity,
            "weather_window_min": weather_window_min,
            "flight_time_min": flight_time_min,
            "supervisor_approved": supervisor_approved,
            "resource_status": resource_status,
        }
    elif proposal.action == GuardAction.DISPATCH:
        all_resources = store.scan("Resources")
        available_ambulances = sum(
            1
            for r in all_resources
            if r.get("kind") == "ambulance" and r.get("status") == "available"
        )
        if shelter is not None:
            min_res = shelter["minimum_reserve"]
            shelter_fields = {
                "requires_shelter_reserve_check": True,
                "shelter_after_beds": int(shelter["beds_free"]) - proposal.shelter_delta.beds,
                "shelter_min_beds": int(min_res["beds"]),
                "shelter_after_fuel": int(shelter["fuel_liters"]) - proposal.shelter_delta.fuel_liters,
                "shelter_min_fuel": int(min_res["fuel_liters"]),
                "shelter_after_food": int(shelter["food_rations"]) - proposal.shelter_delta.food_rations,
                "shelter_min_food": int(min_res["food_rations"]),
                "shelter_after_medical": int(shelter["medical_kits"]) - proposal.shelter_delta.medical_kits,
                "shelter_min_medical": int(min_res["medical_kits"]),
            }
        else:
            shelter_fields = {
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

        cedar_context = {
            "severity": severity,
            "route_status": route_status,
            "alt_mode": alt_mode,
            "resource_kind": resource_kind,
            "resource_status": resource_status,
            "available_ambulances": available_ambulances,
            **shelter_fields,
        }
    else:  # GuardAction.SHARE_LOCATION
        consent = (
            bool(proposal.location_consent)
            if proposal.location_consent is not None
            else bool(incident.get("location_consent", False))
        )
        cedar_context = {
            "severity": severity,
            "location_consent": consent,
        }

    eval_result = evaluate_cedar_authorization(
        actor_id=proposal.actor_id,
        acting_role=proposal.acting_role.value,
        action=proposal.action.value,
        resource_id=proposal.resource_id,
        resource_kind=resource_kind,
        resource_status=resource_status,
        context=cedar_context,
    )

    # Helicopter proposal awaiting supervisor approval (passed all other Cedar checks)
    if (
        not eval_result.allowed
        and proposal.action == GuardAction.ASSIGN_HELICOPTER
        and eval_result.deciding_policies == ["HELI_SUPERVISOR_APPROVAL"]
        and not cedar_context.get("supervisor_approved", False)
    ):
        assignment_id = proposal.assignment_id or f"ASN-{uuid.uuid4().hex[:10].upper()}"
        store.put_item(
            "Assignments",
            {
                "id": assignment_id,
                "resource_id": proposal.resource_id,
                "incident_id": proposal.incident_id,
                "state": "pending_approval",
                "approved_by": None,
                "supervisor_approved": False,
                "flight_time_min": cedar_context["flight_time_min"],
                "proposal": proposal.model_dump(mode="json"),
                "created_at": _now_iso(),
                "is_simulation": True,
            },
        )
        audit_id = _write_audit(
            store,
            agent=f"{proposal.acting_role.value}:{proposal.actor_id}",
            action=proposal.action.value,
            cedar_result="DENY",
            reason=eval_result.reason,
            policy_id="HELI_SUPERVISOR_APPROVAL",
            deciding_policies=eval_result.deciding_policies,
            incident_id=proposal.incident_id,
            resource_id=proposal.resource_id,
            assignment_id=assignment_id,
        )
        return GuardDecision(
            status="pending_approval",
            allowed=False,
            action=proposal.action.value,
            acting_role=proposal.acting_role.value,
            incident_id=proposal.incident_id,
            resource_id=proposal.resource_id,
            assignment_id=assignment_id,
            audit_id=audit_id,
            policy_id="HELI_SUPERVISOR_APPROVAL",
            deciding_policies=eval_result.deciding_policies,
            reason=eval_result.reason,
            cedar_context=cedar_context,
        )

    if not eval_result.allowed:
        audit_id = _write_audit(
            store,
            agent=f"{proposal.acting_role.value}:{proposal.actor_id}",
            action=proposal.action.value,
            cedar_result="DENY",
            reason=eval_result.reason,
            policy_id=eval_result.primary_policy,
            deciding_policies=eval_result.deciding_policies,
            incident_id=proposal.incident_id,
            resource_id=proposal.resource_id,
            assignment_id=proposal.assignment_id,
        )
        return GuardDecision(
            status="blocked",
            allowed=False,
            action=proposal.action.value,
            acting_role=proposal.acting_role.value,
            incident_id=proposal.incident_id,
            resource_id=proposal.resource_id,
            assignment_id=proposal.assignment_id,
            audit_id=audit_id,
            policy_id=eval_result.primary_policy,
            deciding_policies=eval_result.deciding_policies,
            reason=eval_result.reason,
            cedar_context=cedar_context,
        )

    # Cedar allowed the proposal: execute atomic reservation via DynamoDB conditional write
    assignment_id = proposal.assignment_id or f"ASN-{uuid.uuid4().hex[:10].upper()}"
    reserved_resource = False

    if proposal.action in (GuardAction.DISPATCH, GuardAction.ASSIGN_HELICOPTER) and resource is not None:
        try:
            store.update_item(
                "Resources",
                resource["id"],
                updates={
                    "status": "assigned",
                    "current_assignment": proposal.incident_id,
                },
                condition_expression="#s = :available",
                expression_attribute_names={"#s": "status"},
                expression_attribute_values={":available": "available"},
            )
            reserved_resource = True
        except ConditionalCheckFailedError:
            reason = (
                f"Resource '{resource['id']}' was reserved concurrently before conditional write succeeded."
            )
            audit_id = _write_audit(
                store,
                agent=f"{proposal.acting_role.value}:{proposal.actor_id}",
                action=proposal.action.value,
                cedar_result="DENY_RACE",
                reason=reason,
                policy_id="DYNAMODB_CONDITIONAL_WRITE",
                deciding_policies=["DYNAMODB_CONDITIONAL_WRITE"],
                incident_id=proposal.incident_id,
                resource_id=proposal.resource_id,
                assignment_id=assignment_id,
            )
            return GuardDecision(
                status="blocked",
                allowed=False,
                action=proposal.action.value,
                acting_role=proposal.acting_role.value,
                incident_id=proposal.incident_id,
                resource_id=proposal.resource_id,
                assignment_id=assignment_id,
                audit_id=audit_id,
                policy_id="DYNAMODB_CONDITIONAL_WRITE",
                deciding_policies=["DYNAMODB_CONDITIONAL_WRITE"],
                reason=reason,
                cedar_context=cedar_context,
            )

    if shelter is not None and (
        proposal.shelter_delta.beds > 0
        or proposal.shelter_delta.fuel_liters > 0
        or proposal.shelter_delta.food_rations > 0
        or proposal.shelter_delta.medical_kits > 0
    ):
        try:
            store.update_item(
                "Shelters",
                shelter["id"],
                updates={
                    "beds_free": int(shelter["beds_free"]) - proposal.shelter_delta.beds,
                    "fuel_liters": int(shelter["fuel_liters"]) - proposal.shelter_delta.fuel_liters,
                    "food_rations": int(shelter["food_rations"]) - proposal.shelter_delta.food_rations,
                    "medical_kits": int(shelter["medical_kits"]) - proposal.shelter_delta.medical_kits,
                },
                condition_expression="beds_free = :bf AND fuel_liters = :fl AND food_rations = :fr AND medical_kits = :mk",
                expression_attribute_values={
                    ":bf": shelter["beds_free"],
                    ":fl": shelter["fuel_liters"],
                    ":fr": shelter["food_rations"],
                    ":mk": shelter["medical_kits"],
                },
            )
        except ConditionalCheckFailedError:
            if reserved_resource and resource is not None:
                store.update_item(
                    "Resources",
                    resource["id"],
                    updates={"status": "available", "current_assignment": None},
                )
            reason = f"Shelter '{shelter['id']}' stock changed concurrently; please replan."
            audit_id = _write_audit(
                store,
                agent=f"{proposal.acting_role.value}:{proposal.actor_id}",
                action=proposal.action.value,
                cedar_result="DENY_RACE",
                reason=reason,
                policy_id="DYNAMODB_CONDITIONAL_WRITE",
                deciding_policies=["DYNAMODB_CONDITIONAL_WRITE"],
                incident_id=proposal.incident_id,
                resource_id=proposal.resource_id,
                assignment_id=assignment_id,
            )
            return GuardDecision(
                status="blocked",
                allowed=False,
                action=proposal.action.value,
                acting_role=proposal.acting_role.value,
                incident_id=proposal.incident_id,
                resource_id=proposal.resource_id,
                assignment_id=assignment_id,
                audit_id=audit_id,
                policy_id="DYNAMODB_CONDITIONAL_WRITE",
                deciding_policies=["DYNAMODB_CONDITIONAL_WRITE"],
                reason=reason,
                cedar_context=cedar_context,
            )

    if proposal.action in (GuardAction.DISPATCH, GuardAction.ASSIGN_HELICOPTER):
        approved_by: Optional[str] = None
        if proposal.assignment_id:
            prev = store.get_item("Assignments", proposal.assignment_id)
            if prev is not None:
                approved_by = prev.get("approved_by")
        store.put_item(
            "Assignments",
            {
                "id": assignment_id,
                "resource_id": proposal.resource_id,
                "incident_id": proposal.incident_id,
                "state": "assigned",
                "approved_by": approved_by,
                "supervisor_approved": bool(cedar_context.get("supervisor_approved", False)),
                "proposal": proposal.model_dump(mode="json"),
                "updated_at": _now_iso(),
                "is_simulation": True,
            },
        )

    audit_id = _write_audit(
        store,
        agent=f"{proposal.acting_role.value}:{proposal.actor_id}",
        action=proposal.action.value,
        cedar_result="ALLOW",
        reason=eval_result.reason,
        policy_id=eval_result.primary_policy,
        deciding_policies=eval_result.deciding_policies,
        incident_id=proposal.incident_id,
        resource_id=proposal.resource_id,
        assignment_id=assignment_id,
    )
    return GuardDecision(
        status="allowed",
        allowed=True,
        action=proposal.action.value,
        acting_role=proposal.acting_role.value,
        incident_id=proposal.incident_id,
        resource_id=proposal.resource_id,
        assignment_id=assignment_id,
        audit_id=audit_id,
        policy_id=eval_result.primary_policy,
        deciding_policies=eval_result.deciding_policies,
        reason=eval_result.reason,
        cedar_context=cedar_context,
    )


def process_supervisor_approval(approval: ApprovalRequest, store: StoreType) -> GuardDecision:
    """Record supervisor approval/rejection and re-evaluate Cedar policies for pending assignment."""
    existing = store.get_item("Assignments", approval.assignment_id)
    if existing is None:
        audit_id = _write_audit(
            store,
            agent=f"Supervisor:{approval.supervisor_id}",
            action="SupervisorApprove",
            cedar_result="DENY",
            reason=f"Pending assignment '{approval.assignment_id}' was not found.",
            policy_id="ASSIGNMENT_NOT_FOUND",
            incident_id="UNKNOWN",
            resource_id="UNKNOWN",
            assignment_id=approval.assignment_id,
        )
        return GuardDecision(
            status="blocked",
            allowed=False,
            action="SupervisorApprove",
            acting_role=ActingRole.SUPERVISOR.value,
            incident_id="UNKNOWN",
            resource_id="UNKNOWN",
            assignment_id=approval.assignment_id,
            audit_id=audit_id,
            policy_id="ASSIGNMENT_NOT_FOUND",
            deciding_policies=["ASSIGNMENT_NOT_FOUND"],
            reason=f"Pending assignment '{approval.assignment_id}' was not found.",
        )

    if existing.get("state") != "pending_approval":
        reason = f"Assignment '{approval.assignment_id}' is in state '{existing.get('state')}', not pending_approval."
        audit_id = _write_audit(
            store,
            agent=f"Supervisor:{approval.supervisor_id}",
            action="SupervisorApprove",
            cedar_result="DENY",
            reason=reason,
            policy_id="INVALID_APPROVAL_STATE",
            incident_id=str(existing.get("incident_id", "UNKNOWN")),
            resource_id=str(existing.get("resource_id", "UNKNOWN")),
            assignment_id=approval.assignment_id,
        )
        return GuardDecision(
            status="blocked",
            allowed=False,
            action="SupervisorApprove",
            acting_role=ActingRole.SUPERVISOR.value,
            incident_id=str(existing.get("incident_id", "UNKNOWN")),
            resource_id=str(existing.get("resource_id", "UNKNOWN")),
            assignment_id=approval.assignment_id,
            audit_id=audit_id,
            policy_id="INVALID_APPROVAL_STATE",
            deciding_policies=["INVALID_APPROVAL_STATE"],
            reason=reason,
        )

    stored_proposal = ActionProposal.model_validate(existing["proposal"])
    if not approval.approved:
        reason = approval.notes or f"Supervisor '{approval.supervisor_id}' rejected the dispatch."
        store.update_item(
            "Assignments",
            approval.assignment_id,
            updates={
                "state": "rejected",
                "approved_by": approval.supervisor_id,
                "supervisor_approved": False,
                "updated_at": _now_iso(),
            },
        )
        if store.get_item("Incidents", stored_proposal.incident_id) is not None:
            store.update_item(
                "Incidents",
                stored_proposal.incident_id,
                updates={
                    "status": "human_review",
                    "needs_human_review": True,
                    "review_reason": reason,
                },
            )
        audit_id = _write_audit(
            store,
            agent=f"Supervisor:{approval.supervisor_id}",
            action=stored_proposal.action.value,
            cedar_result="DENY",
            reason=reason,
            policy_id="SUPERVISOR_REJECTED",
            incident_id=stored_proposal.incident_id,
            resource_id=stored_proposal.resource_id,
            assignment_id=approval.assignment_id,
        )
        return GuardDecision(
            status="rejected",
            allowed=False,
            action=stored_proposal.action.value,
            acting_role=ActingRole.SUPERVISOR.value,
            incident_id=stored_proposal.incident_id,
            resource_id=stored_proposal.resource_id,
            assignment_id=approval.assignment_id,
            audit_id=audit_id,
            policy_id="SUPERVISOR_REJECTED",
            deciding_policies=["SUPERVISOR_REJECTED"],
            reason=reason,
        )

    # Record supervisor approval, then re-evaluate all Cedar policies + conditional write
    store.update_item(
        "Assignments",
        approval.assignment_id,
        updates={
            "approved_by": approval.supervisor_id,
            "supervisor_approved": True,
            "updated_at": _now_iso(),
        },
    )
    re_eval_proposal = stored_proposal.model_copy(
        update={
            "supervisor_approved": True,
            "assignment_id": approval.assignment_id,
        }
    )
    decision = evaluate_and_execute_guard(re_eval_proposal, store)
    if store.get_item("Incidents", stored_proposal.incident_id) is not None:
        if decision.allowed:
            store.update_item(
                "Incidents",
                stored_proposal.incident_id,
                updates={
                    "status": "assigned",
                    "assigned_resource": stored_proposal.resource_id,
                    "assignment_id": approval.assignment_id,
                    "approved_by": approval.supervisor_id,
                },
            )
        else:
            store.update_item(
                "Incidents",
                stored_proposal.incident_id,
                updates={
                    "status": "human_review",
                    "needs_human_review": True,
                    "review_reason": decision.reason,
                },
            )
    return decision
