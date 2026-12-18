"""Strands Agents SDK agent, five tools, incident parser/validator, and replanning loop.

Uses one Strands `Agent` carrying all five tools (`parse_message`, `list_incidents`,
`list_resources`, `get_protocol`, `propose_action`) while maintaining separate Cedar
principals for IntakeAgent, TriageAgent, and DispatchAgent.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, ValidationError
from strands import Agent, tool

from backend.generate_data import DEFAULT_DATA_DIR, DEFAULT_SEED, build_villages, generate_dataset
from backend.guard import (
    ActingRole,
    ActionProposal,
    GuardAction,
    ShelterConsumption,
    StoreType,
    evaluate_and_execute_guard,
)
from backend.model_provider import (
    MAX_MODEL_RETRIES,
    VigilanceModelProvider,
    VigilanceStrandsModel,
)
from backend.models import DistressMessage, EmergencyType, ResourceKind, Severity

SEVERITY_RANK: Dict[str, int] = {
    Severity.CRITICAL.value: 0,
    Severity.HIGH.value: 1,
    Severity.MEDIUM.value: 2,
    Severity.LOW.value: 3,
}


class ParsedIncident(BaseModel):
    """Strict structured incident schema validated before writing to DynamoDB."""

    id: str = Field(..., min_length=3)
    source_message_id: str = Field(..., min_length=3)
    emergency_type: EmergencyType
    village_id: str = Field(..., min_length=2)
    village: str = Field(..., min_length=2)
    people_affected: int = Field(default=1, ge=0)
    severity: Severity
    estimated_flight_time_min: Optional[int] = Field(default=None, ge=1)
    location_consent: bool = False
    needs_helicopter: bool = False
    recommended_resource_kind: Optional[ResourceKind] = None
    protocol_topic: str = Field(..., min_length=3)
    summary: str = Field(..., min_length=3)
    source_message: str = Field(..., min_length=1)
    language: str = Field(..., min_length=2)
    status: str = "open"
    is_simulation: bool = True


class DispatchPlanProposal(BaseModel):
    """Structured dispatch action returned by the model before guard evaluation."""

    action: str
    incident_id: str
    resource_id: Optional[str] = None
    road_id: Optional[str] = None
    shelter_id: Optional[str] = None
    shelter_delta: ShelterConsumption = Field(default_factory=ShelterConsumption)
    flight_time_min: Optional[int] = None
    location_consent: Optional[bool] = None
    rationale: str = ""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _village_lookup() -> tuple[Dict[str, str], Dict[str, str]]:
    villages = build_villages()
    by_id = {v.id: v.name for v in villages}
    by_name = {v.name.lower(): v.id for v in villages}
    return by_id, by_name


def _write_human_review_audit(
    store: StoreType,
    *,
    agent: str,
    incident_id: str,
    reason: str,
    resource_id: str = "HUMAN_REVIEW_QUEUE",
) -> str:
    audit_id = f"AUD-{uuid.uuid4().hex[:12].upper()}"
    store.put_item(
        "AuditLog",
        {
            "id": audit_id,
            "time": _now_iso(),
            "agent": agent,
            "action": "HUMAN_REVIEW_QUEUED",
            "cedar_result": "ESCALATED",
            "policy_id": "HUMAN_REVIEW_REQUIRED",
            "deciding_policies": ["HUMAN_REVIEW_REQUIRED"],
            "incident_id": incident_id,
            "resource_id": resource_id,
            "reason": reason,
            "is_simulation": True,
        },
    )
    return audit_id


class VigilanceToolkit:
    """Binds the 5 Strands tools to a store, model provider, and active Cedar role."""

    def __init__(
        self,
        store: StoreType,
        provider: VigilanceModelProvider,
        acting_role: ActingRole = ActingRole.DISPATCH_AGENT,
        actor_id: Optional[str] = None,
    ) -> None:
        self.store = store
        self.provider = provider
        self.acting_role = acting_role
        self.actor_id = actor_id or f"{acting_role.value.lower()}-1"
        self.villages_by_id, self.villages_by_name = _village_lookup()
        self.tools = self._build_tools()

    def set_role(self, acting_role: ActingRole, actor_id: Optional[str] = None) -> None:
        self.acting_role = acting_role
        self.actor_id = actor_id or f"{acting_role.value.lower()}-1"

    def parse_message_record(
        self,
        *,
        message_id: str,
        text: str,
        language: str,
        village_id: str = "",
        village: str = "",
        metadata_hints: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Parse and validate a distress message with max 3 retries and human-review fallback."""
        hints = metadata_hints or {}
        errors: List[str] = []

        for attempt in range(1, MAX_MODEL_RETRIES + 1):
            payload: Dict[str, Any] = {
                "message_id": message_id,
                "text": text,
                "language": language,
                "village_id": village_id,
                "village": village,
                "attempt": attempt,
                **hints,
            }
            raw_json = self.provider.complete(
                "parse_message",
                payload,
                system_prompt="Parse mountain emergency distress message into valid JSON.",
            )
            try:
                parsed_obj = json.loads(raw_json)
                if not isinstance(parsed_obj, dict):
                    raise ValueError("Model response JSON must be an object.")
                # Enforce preservation of original text and language
                if parsed_obj.get("source_message") != text:
                    raise ValueError("Parsed incident altered source_message.")
                if parsed_obj.get("language") != language:
                    raise ValueError("Parsed incident altered language.")

                incident = ParsedIncident.model_validate(parsed_obj)

                # Validate village exists in district graph
                expected_name = self.villages_by_id.get(incident.village_id)
                if expected_name is None or expected_name != incident.village:
                    raise ValueError(
                        f"Unknown or mismatched village ({incident.village_id}, {incident.village})."
                    )

                record = incident.model_dump(mode="json")
                record.update(
                    {
                        "needs_human_review": False,
                        "parse_attempts": attempt,
                        "created_at": _now_iso(),
                    }
                )
                self.store.put_item("Incidents", record)
                return {"status": "parsed", "attempts": attempt, "incident": record}
            except (json.JSONDecodeError, ValidationError, ValueError) as exc:
                errors.append(f"attempt {attempt}: {exc}")

        # Exhausted 3 retries -> place message in human review queue
        review_id = f"INC-{message_id}"
        review_record = {
            "id": review_id,
            "source_message_id": message_id,
            "emergency_type": hints.get("expected_emergency_type", EmergencyType.STRANDED_TRAVELLERS.value),
            "village_id": village_id or "UNKNOWN",
            "village": village or "Unknown",
            "people_affected": 0,
            "severity": hints.get("expected_severity", Severity.HIGH.value),
            "source_message": text,
            "language": language,
            "status": "human_review",
            "needs_human_review": True,
            "review_reason": f"Malformed model output after {MAX_MODEL_RETRIES} attempts: {'; '.join(errors)}",
            "parse_attempts": MAX_MODEL_RETRIES,
            "parse_errors": errors,
            "created_at": _now_iso(),
            "is_simulation": True,
        }
        self.store.put_item("Incidents", review_record)
        _write_human_review_audit(
            self.store,
            agent=f"{self.acting_role.value}:{self.actor_id}",
            incident_id=review_id,
            reason=review_record["review_reason"],
        )
        return {
            "status": "human_review",
            "attempts": MAX_MODEL_RETRIES,
            "errors": errors,
            "incident": review_record,
        }

    def _build_tools(self) -> List[Any]:
        toolkit = self

        @tool
        def parse_message(
            message_id: str,
            text: str,
            language: str,
            village_id: str = "",
            village: str = "",
        ) -> Dict[str, Any]:
            """Convert a raw Hindi, English, or Hinglish distress message into a validated incident."""
            resolved_vid = village_id
            resolved_vname = village
            if not resolved_vid and resolved_vname:
                resolved_vid = toolkit.villages_by_name.get(resolved_vname.lower(), "")
            if not resolved_vid:
                lower = text.lower()
                for vname_lower, vid in toolkit.villages_by_name.items():
                    if vname_lower in lower:
                        resolved_vid = vid
                        resolved_vname = toolkit.villages_by_id[vid]
                        break
            if resolved_vid and not resolved_vname:
                resolved_vname = toolkit.villages_by_id.get(resolved_vid, "")
            return toolkit.parse_message_record(
                message_id=message_id,
                text=text,
                language=language,
                village_id=resolved_vid,
                village=resolved_vname,
            )

        @tool
        def list_incidents(status: str = "") -> List[Dict[str, Any]]:
            """Read incidents from the Incidents table, optionally filtered by status."""
            items = toolkit.store.scan("Incidents")
            if status:
                items = [i for i in items if i.get("status") == status]
            return sorted(items, key=lambda i: (SEVERITY_RANK.get(str(i.get("severity")), 9), str(i.get("id"))))

        @tool
        def list_resources(kind: str = "", status: str = "") -> List[Dict[str, Any]]:
            """Read dispatchable resources from the Resources table, optionally filtered by kind or status."""
            items = toolkit.store.scan("Resources")
            if kind:
                items = [r for r in items if r.get("kind") == kind]
            if status:
                items = [r for r in items if r.get("status") == status]
            return sorted(items, key=lambda r: str(r.get("id")))

        @tool
        def get_protocol(topic: str) -> Dict[str, Any]:
            """Retrieve a synthetic guidance protocol note by topic or keyword from Protocols."""
            protocols = toolkit.store.scan("Protocols")
            topic_lower = topic.lower().strip()
            for proto in protocols:
                if proto.get("topic", "").lower() == topic_lower or proto.get("id", "").lower() == topic_lower:
                    return proto
            for proto in protocols:
                haystack = f"{proto.get('topic', '')} {proto.get('title', '')} {proto.get('text', '')}".lower()
                if topic_lower in haystack:
                    return proto
            return {
                "found": False,
                "topic": topic,
                "disclaimer": "DEMO CONTENT ONLY — NOT MEDICAL OR OPERATIONAL ADVICE.",
            }

        @tool
        def propose_action(
            action: str,
            incident_id: str,
            resource_id: str,
            road_id: str = "",
            shelter_id: str = "",
            beds: int = 0,
            fuel_liters: int = 0,
            food_rations: int = 0,
            medical_kits: int = 0,
            flight_time_min: int = 0,
            location_consent: bool = False,
        ) -> Dict[str, Any]:
            """Submit a proposed dispatch or location-share action through the Cedar guard."""
            proposal = ActionProposal(
                acting_role=toolkit.acting_role,
                actor_id=toolkit.actor_id,
                action=GuardAction(action),
                incident_id=incident_id,
                resource_id=resource_id,
                road_id=road_id or None,
                shelter_id=shelter_id or None,
                shelter_delta=ShelterConsumption(
                    beds=beds,
                    fuel_liters=fuel_liters,
                    food_rations=food_rations,
                    medical_kits=medical_kits,
                ),
                flight_time_min=flight_time_min if flight_time_min > 0 else None,
                location_consent=location_consent,
            )
            decision = evaluate_and_execute_guard(proposal, toolkit.store)
            return decision.model_dump()

        return [parse_message, list_incidents, list_resources, get_protocol, propose_action]


def build_vigilance_agent(
    store: StoreType,
    provider: VigilanceModelProvider,
    *,
    acting_role: ActingRole = ActingRole.DISPATCH_AGENT,
    actor_id: Optional[str] = None,
    tool_planner: Any = None,
) -> tuple[Agent, VigilanceToolkit]:
    """Create a Strands Agent loaded with all 5 Vigilance tools and bound to a Cedar role."""
    toolkit = VigilanceToolkit(
        store=store,
        provider=provider,
        acting_role=acting_role,
        actor_id=actor_id,
    )
    model = VigilanceStrandsModel(provider=provider, tool_planner=tool_planner)
    agent = Agent(
        model=model,
        tools=toolkit.tools,
        name=f"vigilance-{acting_role.value}",
        system_prompt=(
            "You are Vigilance, an emergency coordination assistant running on synthetic storm data. "
            "Every action proposal must pass the Cedar guard via propose_action."
        ),
        callback_handler=None,
    )
    return agent, toolkit


def run_dispatch_with_replanning(
    incident_id: str,
    store: StoreType,
    provider: VigilanceModelProvider,
    *,
    max_attempts: int = 3,
    acting_role: ActingRole = ActingRole.DISPATCH_AGENT,
) -> Dict[str, Any]:
    """Triage protocol lookup + DispatchAgent replanning loop (max 3 attempts -> human review)."""
    incident = store.get_item("Incidents", incident_id)
    if incident is None:
        raise ValueError(f"Incident '{incident_id}' not found.")

    toolkit = VigilanceToolkit(store=store, provider=provider, acting_role=acting_role)
    get_protocol_tool = toolkit.tools[3]
    propose_action_tool = toolkit.tools[4]

    # Triage protocol citation (read from Protocols table)
    protocol_topic = str(incident.get("protocol_topic") or "road_clearance_cascade")
    protocol = get_protocol_tool(topic=protocol_topic)
    protocol_label = protocol.get("title") or protocol_topic
    decision_basis = f"Decision based on: {protocol_label}"

    blocked_attempts: List[Dict[str, Any]] = []

    for attempt in range(1, max_attempts + 1):
        # Canonical deterministic snapshots for stable SHA-256 replay hashing
        resources_snap = sorted(
            [
                {"id": r["id"], "kind": r["kind"], "status": r["status"], "village_id": r["village_id"]}
                for r in store.scan("Resources")
            ],
            key=lambda r: r["id"],
        )
        roads_snap = sorted(
            [
                {
                    "id": rd["id"],
                    "from": rd["from"],
                    "to": rd["to"],
                    "status": rd["status"],
                    "alt_mode": rd.get("alt_mode", "none"),
                }
                for rd in store.scan("Roads")
            ],
            key=lambda rd: rd["id"],
        )
        shelters_snap = sorted(
            [
                {"id": s["id"], "village_id": s["village_id"], "status": s["status"]}
                for s in store.scan("Shelters")
            ],
            key=lambda s: s["id"],
        )
        incident_snap = {
            "id": incident["id"],
            "emergency_type": incident["emergency_type"],
            "village_id": incident["village_id"],
            "severity": incident["severity"],
            "needs_helicopter": bool(incident.get("needs_helicopter", False)),
            "estimated_flight_time_min": incident.get("estimated_flight_time_min"),
        }

        plan_payload = {
            "incident": incident_snap,
            "resources": resources_snap,
            "roads": roads_snap,
            "shelters": shelters_snap,
            "blocked_attempts": blocked_attempts,
            "attempt": attempt,
        }
        raw_plan = provider.complete(
            "plan_dispatch",
            plan_payload,
            system_prompt="Propose a safe dispatch action as valid JSON.",
        )

        try:
            plan = DispatchPlanProposal.model_validate_json(raw_plan)
        except ValidationError as exc:
            blocked_attempts.append(
                {
                    "attempt": attempt,
                    "action": "INVALID_PLAN",
                    "resource_id": None,
                    "road_id": None,
                    "policy_id": "INVALID_MODEL_OUTPUT",
                    "reason": str(exc),
                }
            )
            continue

        if plan.action == "ESCALATE_HUMAN_REVIEW" or not plan.resource_id:
            break

        decision = propose_action_tool(
            action=plan.action,
            incident_id=incident_id,
            resource_id=plan.resource_id,
            road_id=plan.road_id or "",
            shelter_id=plan.shelter_id or "",
            beds=plan.shelter_delta.beds,
            fuel_liters=plan.shelter_delta.fuel_liters,
            food_rations=plan.shelter_delta.food_rations,
            medical_kits=plan.shelter_delta.medical_kits,
            flight_time_min=plan.flight_time_min or 0,
            location_consent=bool(plan.location_consent),
        )

        if decision["allowed"]:
            store.update_item(
                "Incidents",
                incident_id,
                updates={
                    "status": "assigned",
                    "assigned_resource": plan.resource_id,
                    "assignment_id": decision["assignment_id"],
                    "decision_basis": decision_basis,
                    "replan_attempts": attempt,
                },
            )
            return {
                "status": "assigned",
                "attempts": attempt,
                "decision": decision,
                "decision_basis": decision_basis,
                "blocked_attempts": blocked_attempts,
            }

        if decision["status"] == "pending_approval":
            store.update_item(
                "Incidents",
                incident_id,
                updates={
                    "status": "pending_approval",
                    "assigned_resource": plan.resource_id,
                    "assignment_id": decision["assignment_id"],
                    "decision_basis": decision_basis,
                    "replan_attempts": attempt,
                },
            )
            return {
                "status": "pending_approval",
                "attempts": attempt,
                "decision": decision,
                "decision_basis": decision_basis,
                "blocked_attempts": blocked_attempts,
            }

        # Denied by Cedar or conditional write -> feed policy + reason back to agent for replanning
        blocked_attempts.append(
            {
                "attempt": attempt,
                "action": plan.action,
                "resource_id": plan.resource_id,
                "road_id": plan.road_id,
                "policy_id": decision["policy_id"],
                "reason": decision["reason"],
            }
        )

    # All attempts exhausted or escalated -> human review queue
    reason = (
        f"Escalated to human review after {len(blocked_attempts)} blocked attempt(s): "
        + "; ".join(f"{b['policy_id']}" for b in blocked_attempts)
        if blocked_attempts
        else "Escalated to human review: no safe dispatch candidate available."
    )
    store.update_item(
        "Incidents",
        incident_id,
        updates={
            "status": "human_review",
            "needs_human_review": True,
            "review_reason": reason,
            "blocked_attempts": blocked_attempts,
            "decision_basis": decision_basis,
            "replan_attempts": len(blocked_attempts),
        },
    )
    _write_human_review_audit(
        store,
        agent=f"{acting_role.value}:{toolkit.actor_id}",
        incident_id=incident_id,
        reason=reason,
    )
    return {
        "status": "human_review",
        "attempts": len(blocked_attempts),
        "decision_basis": decision_basis,
        "blocked_attempts": blocked_attempts,
        "reason": reason,
    }


def load_seeded_messages() -> List[DistressMessage]:
    """Load deterministic 50 distress messages from data/messages.json (or generator)."""
    messages_path = DEFAULT_DATA_DIR / "messages.json"
    if messages_path.exists():
        raw = json.loads(messages_path.read_text(encoding="utf-8"))
        return [DistressMessage.model_validate(item) for item in raw]
    return generate_dataset(seed=DEFAULT_SEED).messages


def run_surge(
    store: StoreType,
    provider: VigilanceModelProvider,
    *,
    messages: Optional[List[DistressMessage | Dict[str, Any]]] = None,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """Run Intake -> Triage -> Dispatch-with-replanning across distress messages."""
    raw_msgs = messages if messages is not None else load_seeded_messages()
    if limit is not None:
        raw_msgs = raw_msgs[:limit]

    parsed_msgs: List[DistressMessage] = [
        m if isinstance(m, DistressMessage) else DistressMessage.model_validate(m)
        for m in raw_msgs
    ]

    # Phase 1: IntakeAgent parses every message into validated Incidents
    intake_kit = VigilanceToolkit(
        store=store,
        provider=provider,
        acting_role=ActingRole.INTAKE_AGENT,
        actor_id="intake-agent-1",
    )
    parsed_incidents: List[Dict[str, Any]] = []
    parse_human_review: List[Dict[str, Any]] = []

    for msg in parsed_msgs:
        hints = {
            "expected_emergency_type": msg.expected_emergency_type.value,
            "expected_severity": msg.expected_severity.value,
            "people_affected_hint": msg.people_affected_hint,
            "estimated_flight_time_min": msg.estimated_flight_time_min,
            "requires_helicopter_conflict": msg.requires_helicopter_conflict,
        }
        res = intake_kit.parse_message_record(
            message_id=msg.id,
            text=msg.text,
            language=msg.language,
            village_id=msg.village_id,
            village=msg.village,
            metadata_hints=hints,
        )
        if res["status"] == "parsed":
            parsed_incidents.append(res["incident"])
        else:
            parse_human_review.append(res["incident"])

    # Phase 2: TriageAgent ranks open incidents (CRITICAL first, helicopter conflict deterministic order)
    parsed_incidents.sort(
        key=lambda inc: (
            SEVERITY_RANK.get(str(inc.get("severity")), 9),
            0 if inc.get("needs_helicopter") else 1,
            str(inc.get("id")),
        )
    )

    # Phase 3: DispatchAgent proposes actions through Cedar guard with replanning
    dispatch_results: List[Dict[str, Any]] = []
    for inc in parsed_incidents:
        outcome = run_dispatch_with_replanning(
            inc["id"],
            store,
            provider,
            max_attempts=3,
            acting_role=ActingRole.DISPATCH_AGENT,
        )
        dispatch_results.append({"incident_id": inc["id"], **outcome})

    all_incidents = store.scan("Incidents")
    human_review_items = [i for i in all_incidents if i.get("status") == "human_review"]
    pending_items = [i for i in all_incidents if i.get("status") == "pending_approval"]
    assigned_items = [i for i in all_incidents if i.get("status") == "assigned"]

    return {
        "is_simulation": True,
        "model_mode": provider.mode.value,
        "messages_processed": len(parsed_msgs),
        "incidents_created": len(all_incidents),
        "assigned_count": len(assigned_items),
        "pending_approval_count": len(pending_items),
        "human_review_count": len(human_review_items),
        "parse_human_review_count": len(parse_human_review),
        "dispatch_results": dispatch_results,
    }
