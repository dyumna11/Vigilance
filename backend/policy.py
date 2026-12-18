"""Cedar policy loader, schema validator, and authorization evaluator for Vigilance."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import cedarpy

ROOT_DIR = Path(__file__).resolve().parent.parent
POLICIES_DIR = ROOT_DIR / "policies"
DEFAULT_SCHEMA_PATH = POLICIES_DIR / "vigilance.cedarschema.json"
DEFAULT_POLICIES_PATH = POLICIES_DIR / "vigilance.cedar"

POLICY_EXPLANATIONS: Dict[str, str] = {
    "HELI_CRITICAL_AND_WEATHER_WINDOW": (
        "Helicopter can only be assigned to CRITICAL incidents whose flight time fits inside the remaining weather window."
    ),
    "HELI_SUPERVISOR_APPROVAL": (
        "Every helicopter dispatch requires explicit human supervisor approval."
    ),
    "NO_BLOCKED_ROAD_DISPATCH": (
        "Cannot dispatch down a blocked road when no alternative mode is available."
    ),
    "INTAKE_NEVER_DISPATCH": (
        "The IntakeAgent role can read messages and create incidents but can never dispatch resources."
    ),
    "RESERVE_LAST_AMBULANCE": (
        "Never send the last available ambulance to a non-critical case."
    ),
    "KEEP_SHELTER_MINIMUM_RESERVE": (
        "Cannot allocate shelter beds or supplies below the shelter's minimum reserve."
    ),
    "NO_DOUBLE_ASSIGNMENT": (
        "A team or resource that is already assigned cannot receive a second simultaneous assignment."
    ),
    "LOCATION_CONSENT_REQUIRED": (
        "Cannot share a person's location without consent unless the case is CRITICAL."
    ),
    "DEFAULT_DENY": (
        "No Cedar permit policy authorizes this acting role for the requested action."
    ),
}


@dataclass(frozen=True)
class CedarEvaluationResult:
    allowed: bool
    deciding_policies: List[str]
    primary_policy: Optional[str]
    reason: str
    errors: List[str]


def load_schema(schema_path: Path = DEFAULT_SCHEMA_PATH) -> Dict[str, Any]:
    return json.loads(schema_path.read_text(encoding="utf-8"))


def load_policies(policies_path: Path = DEFAULT_POLICIES_PATH) -> str:
    return policies_path.read_text(encoding="utf-8")


def validate_policy_set(
    policies_path: Path = DEFAULT_POLICIES_PATH,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> cedarpy.ValidationResult:
    """Validate Vigilance Cedar policies against the JSON schema."""
    return cedarpy.validate_policies(load_policies(policies_path), load_schema(schema_path))


def evaluate_cedar_authorization(
    *,
    actor_id: str,
    acting_role: str,
    action: str,
    resource_id: str,
    resource_kind: str,
    resource_status: str,
    context: Dict[str, Any],
    policies_text: Optional[str] = None,
    schema: Optional[Dict[str, Any]] = None,
) -> CedarEvaluationResult:
    """Evaluate a single Vigilance action request against Cedar policies and schema."""
    policies = policies_text if policies_text is not None else load_policies()
    loaded_schema = schema if schema is not None else load_schema()

    entities: List[Dict[str, Any]] = [
        {
            "uid": {"type": "Role", "id": acting_role},
            "attrs": {},
            "parents": [],
        },
        {
            "uid": {"type": "Agent", "id": actor_id},
            "attrs": {"role_name": acting_role},
            "parents": [{"type": "Role", "id": acting_role}],
        },
        {
            "uid": {"type": "EmergencyResource", "id": resource_id},
            "attrs": {"kind": resource_kind, "status": resource_status},
            "parents": [],
        },
    ]

    request = {
        "principal": f'Agent::"{actor_id}"',
        "action": f'Action::"{action}"',
        "resource": f'EmergencyResource::"{resource_id}"',
        "context": context,
    }

    authz = cedarpy.is_authorized(
        request=request,
        policies=policies,
        entities=entities,
        schema=loaded_schema,
    )

    id_map = authz.diagnostics.id_annotations_by_reason
    deciding_policies: List[str] = []
    for raw_id in authz.diagnostics.reasons:
        label = id_map.get(raw_id) or raw_id
        if label not in deciding_policies:
            deciding_policies.append(label)

    if authz.allowed:
        primary = deciding_policies[0] if deciding_policies else None
        return CedarEvaluationResult(
            allowed=True,
            deciding_policies=deciding_policies,
            primary_policy=primary,
            reason="Allowed by Cedar policy.",
            errors=list(authz.diagnostics.errors),
        )

    if not deciding_policies:
        deciding_policies = ["DEFAULT_DENY"]
    elif len(deciding_policies) > 1 and "HELI_SUPERVISOR_APPROVAL" in deciding_policies:
        # Surface hard safety/role blocks ahead of missing supervisor approval
        deciding_policies = [p for p in deciding_policies if p != "HELI_SUPERVISOR_APPROVAL"] + [
            "HELI_SUPERVISOR_APPROVAL"
        ]

    primary = deciding_policies[0]
    explanation_parts = [POLICY_EXPLANATIONS.get(pid, f"Blocked by policy {pid}.") for pid in deciding_policies]
    return CedarEvaluationResult(
        allowed=False,
        deciding_policies=deciding_policies,
        primary_policy=primary,
        reason=" ".join(explanation_parts),
        errors=list(authz.diagnostics.errors),
    )
