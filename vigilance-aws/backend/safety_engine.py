from pathlib import Path
from typing import Tuple, Optional, Dict
from backend.models import (
    Incident, Resource, Proposal, ResourceStatus,
    IncidentStatus, ActorType, Urgency, ResourceType, EmergencyType
)


class FailureCodes:
    # Rule Group A: Resource Eligibility
    ERR_A1_UNAVAILABLE = "ERR_A1_UNAVAILABLE"
    ERR_A2_CAPABILITY_MISMATCH = "ERR_A2_CAPABILITY_MISMATCH"
    ERR_A3_CAPACITY_EXCEEDED = "ERR_A3_CAPACITY_EXCEEDED"

    # Rule Group B: Protected Resources (Cedar Policies)
    ERR_B1_ICU_RESERVE_PROTECTED = "ERR_B1_ICU_RESERVE_PROTECTED"
    ERR_B2_SPECIALIZED_TEAM_ONLY = "ERR_B2_SPECIALIZED_TEAM_ONLY"
    ERR_B3_MIN_RESERVE_BREACHED = "ERR_B3_MIN_RESERVE_BREACHED"

    # Rule Group C: Consistency
    ERR_C1_DOUBLE_BOOKING = "ERR_C1_DOUBLE_BOOKING"
    ERR_C2_STALE_PROPOSAL = "ERR_C2_STALE_PROPOSAL"
    ERR_C3_INCIDENT_ALREADY_ASSIGNED = "ERR_C3_INCIDENT_ALREADY_ASSIGNED"

    # Rule Group D: Authorization
    ERR_D1_AI_SELF_APPROVAL_DENIED = "ERR_D1_AI_SELF_APPROVAL_DENIED"
    ERR_D2_UNAUTHORIZED_DISPATCHER = "ERR_D2_UNAUTHORIZED_DISPATCHER"


class SafetyEngine:
    def __init__(self, cedar_policy_path: str = "policies/scenario_policies.cedar"):
        self.cedar_policy_path = cedar_policy_path
        self._load_cedar_policy()

    def _load_cedar_policy(self) -> str:
        policy_file = Path(self.cedar_policy_path)
        if not policy_file.exists() and not policy_file.is_absolute():
            policy_file = Path(__file__).resolve().parent.parent / self.cedar_policy_path
        try:
            with open(policy_file, "r", encoding="utf-8") as f:
                self.policy_text = f.read()
            return self.policy_text
        except Exception:
            self.policy_text = ""
            return ""

    def evaluate_cedar_rules(self, incident: Incident, resource: Resource) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Interprets policies/scenario_policies.cedar logic deterministically.
        """
        # Rule B3: Minimum ICU Reserve Capacity Protection (checked before B1 so reserve threshold breach surfaces distinctly)
        # forbid when available_icu_count <= min_icu_reserve && incident.urgency != CRITICAL
        if resource.is_icu and resource.is_reserve:
            if resource.available_icu_count <= resource.min_icu_reserve and incident.urgency != Urgency.CRITICAL:
                return False, FailureCodes.ERR_B3_MIN_RESERVE_BREACHED, f"Minimum ICU reserve count of {resource.min_icu_reserve} reached; non-critical dispatch forbidden."

        # Rule B1: Protected ICU Reserve
        # forbid when resource.is_icu == true && resource.is_reserve == true && incident.urgency != "CRITICAL"
        if resource.is_icu and resource.is_reserve:
            if incident.urgency != Urgency.CRITICAL:
                return False, FailureCodes.ERR_B1_ICU_RESERVE_PROTECTED, "ICU ambulance is protected reserve and cannot be assigned to lower-priority incident."

        # Rule B2: Specialized Rescue Team Eligibility
        # forbid when resource.type == "RESCUE_TEAM" && resource.is_specialized == true && specialty == "AVALANCHE" && !(emergency_type in [AVALANCHE, STRANDED_CIVILIANS])
        if resource.type == ResourceType.RESCUE_TEAM and resource.is_specialized and resource.specialty == "AVALANCHE":
            if incident.emergency_type not in [EmergencyType.AVALANCHE, EmergencyType.STRANDED_CIVILIANS]:
                return False, FailureCodes.ERR_B2_SPECIALIZED_TEAM_ONLY, "Avalanche rescue team can only be assigned to avalanche or stranded civilian operations."

        return True, None, None

    def validate_proposal(
        self,
        incident: Incident,
        resource: Resource,
        proposal: Proposal,
        active_assignments: Dict[str, str],  # resource_id -> incident_id
        assigned_incidents: set              # set of incident_ids already assigned
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Checkpoint 1: Runs when Strands Agent proposes an assignment.
        Validates Rule Group A, Rule Group B (Cedar), and Rule Group C.
        """
        # --- Rule Group C: Consistency (Pre-checks) ---
        if incident.id in assigned_incidents or incident.status == IncidentStatus.ASSIGNED:
            return False, FailureCodes.ERR_C3_INCIDENT_ALREADY_ASSIGNED, "Incident is already assigned to a resource."

        if resource.id in active_assignments:
            return False, FailureCodes.ERR_C1_DOUBLE_BOOKING, f"Resource {resource.id} is already holding an active assignment."

        # --- Rule Group A: Resource Eligibility (Availability) ---
        if resource.status != ResourceStatus.AVAILABLE:
            return False, FailureCodes.ERR_A1_UNAVAILABLE, f"Resource {resource.id} is currently {resource.status.value}."

        # --- Rule Group B: Cedar Policy Evaluation ---
        allowed, fail_code, fail_msg = self.evaluate_cedar_rules(incident, resource)
        if not allowed:
            return False, fail_code, fail_msg

        # --- Rule Group A: Capability & Capacity Eligibility ---
        required_caps = set()
        if incident.emergency_type == EmergencyType.MEDICAL:
            required_caps.add("MEDICAL")
        elif incident.emergency_type == EmergencyType.AVALANCHE:
            required_caps.add("AVALANCHE_RESCUE")
        elif incident.emergency_type == EmergencyType.POWER_OUTAGE:
            required_caps.add("GENERATOR")
        elif incident.emergency_type == EmergencyType.STRANDED_CIVILIANS:
            required_caps.add("RESCUE")

        if not required_caps.issubset(resource.capabilities):
            return False, FailureCodes.ERR_A2_CAPABILITY_MISMATCH, f"Resource lacks required capabilities. Missing: {required_caps - resource.capabilities}"

        # Capacity check (Shelter / Generator)
        if resource.type in [ResourceType.SHELTER, ResourceType.GENERATOR]:
            if resource.available_capacity < incident.people_affected:
                return False, FailureCodes.ERR_A3_CAPACITY_EXCEEDED, f"Insufficient capacity: requested {incident.people_affected}, available {resource.available_capacity}."

        return True, None, None

    def validate_approval(
        self,
        proposal: Proposal,
        incident: Incident,
        live_resource: Resource,
        actor_id: str,
        actor_type: ActorType,
        user_roles: set,
        active_assignments: Dict[str, str],
        assigned_incidents: set
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        """
        Checkpoint 2: Runs at human dispatcher approval time.
        Validates Rule Group C (race conditions / stale state) and Rule Group D (Auth).
        """
        # --- Rule Group D: Authorization & Actor Validation ---
        if actor_type == ActorType.AI_AGENT:
            return False, FailureCodes.ERR_D1_AI_SELF_APPROVAL_DENIED, "Autonomous AI Agent cannot approve its own dispatch proposal."

        if actor_type != ActorType.HUMAN_DISPATCHER or "Dispatcher" not in user_roles:
            return False, FailureCodes.ERR_D2_UNAUTHORIZED_DISPATCHER, "User is unauthorized; missing Dispatcher permissions."

        # --- Rule Group C: Stale Proposal Check ---
        if live_resource.version != proposal.resource_version_snapshot:
            return False, FailureCodes.ERR_C2_STALE_PROPOSAL, f"Proposal is stale. Resource version changed from {proposal.resource_version_snapshot} to {live_resource.version}."

        # --- Rule Group C: Re-check Availability at Approval Time ---
        if live_resource.status != ResourceStatus.AVAILABLE:
            return False, FailureCodes.ERR_A1_UNAVAILABLE, f"Resource {live_resource.id} became unavailable after proposal was created."

        if live_resource.id in active_assignments:
            return False, FailureCodes.ERR_C1_DOUBLE_BOOKING, f"Resource {live_resource.id} was assigned elsewhere while proposal was pending."

        if incident.id in assigned_incidents or incident.status == IncidentStatus.ASSIGNED:
            return False, FailureCodes.ERR_C3_INCIDENT_ALREADY_ASSIGNED, "Incident was already assigned."

        # Re-run Rule Group B (Cedar) to ensure no policy drift
        allowed, fail_code, fail_msg = self.evaluate_cedar_rules(incident, live_resource)
        if not allowed:
            return False, fail_code, fail_msg

        return True, None, None
