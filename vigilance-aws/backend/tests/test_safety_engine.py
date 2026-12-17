import pytest
from backend.models import (
    Incident, Resource, Proposal, EmergencyType, Urgency, IncidentStatus,
    ResourceType, ResourceStatus, ActorType
)
from backend.safety_engine import SafetyEngine, FailureCodes


@pytest.fixture
def engine():
    return SafetyEngine(cedar_policy_path="policies/scenario_policies.cedar")


@pytest.fixture
def sample_incident_medical():
    return Incident(
        id="inc-med-01",
        emergency_type=EmergencyType.MEDICAL,
        location="Sector 4 - Route 9",
        people_affected=1,
        urgency=Urgency.HIGH,
        status=IncidentStatus.OPEN
    )


@pytest.fixture
def sample_incident_critical_med():
    return Incident(
        id="inc-crit-01",
        emergency_type=EmergencyType.MEDICAL,
        location="Sector 2 - Clinic",
        people_affected=1,
        urgency=Urgency.CRITICAL,
        status=IncidentStatus.OPEN
    )


@pytest.fixture
def sample_ambulance():
    return Resource(
        id="AMB-01",
        name="Ambulance 1",
        type=ResourceType.AMBULANCE,
        status=ResourceStatus.AVAILABLE,
        capabilities={"MEDICAL"},
        version=1
    )


# ============================================================================
# RULE GROUP A TESTS: RESOURCE ELIGIBILITY
# ============================================================================

def test_rule_a1_unavailable_resource(engine, sample_incident_medical, sample_ambulance):
    sample_ambulance.status = ResourceStatus.MAINTENANCE
    prop = Proposal(id="p-1", incident_id=sample_incident_medical.id, resource_id=sample_ambulance.id)

    ok, code, msg = engine.validate_proposal(sample_incident_medical, sample_ambulance, prop, {}, set())
    assert not ok
    assert code == FailureCodes.ERR_A1_UNAVAILABLE


def test_rule_a2_capability_mismatch(engine, sample_ambulance):
    inc_avalanche = Incident(
        id="inc-av-01",
        emergency_type=EmergencyType.AVALANCHE,
        location="Alpine Pass",
        people_affected=2,
        urgency=Urgency.HIGH
    )
    prop = Proposal(id="p-2", incident_id=inc_avalanche.id, resource_id=sample_ambulance.id)

    ok, code, msg = engine.validate_proposal(inc_avalanche, sample_ambulance, prop, {}, set())
    assert not ok
    assert code == FailureCodes.ERR_A2_CAPABILITY_MISMATCH


def test_rule_a3_capacity_exceeded(engine):
    shelter = Resource(
        id="SHL-01",
        name="Sector 1 Shelter",
        type=ResourceType.SHELTER,
        status=ResourceStatus.AVAILABLE,
        capabilities={"RESCUE"},
        capacity=10,
        available_capacity=5
    )
    inc_stranded = Incident(
        id="inc-str-01",
        emergency_type=EmergencyType.STRANDED_CIVILIANS,
        location="Highway Rest Stop",
        people_affected=12,
        urgency=Urgency.HIGH
    )
    prop = Proposal(id="p-3", incident_id=inc_stranded.id, resource_id=shelter.id)

    ok, code, msg = engine.validate_proposal(inc_stranded, shelter, prop, {}, set())
    assert not ok
    assert code == FailureCodes.ERR_A3_CAPACITY_EXCEEDED


# ============================================================================
# RULE GROUP B TESTS: PROTECTED RESOURCES (CEDAR POLICIES)
# ============================================================================

def test_rule_b1_icu_reserve_protected_blocked(engine, sample_incident_medical):
    icu_ambulance = Resource(
        id="AMB-ICU-01",
        name="ICU Reserve Unit",
        type=ResourceType.AMBULANCE,
        status=ResourceStatus.AVAILABLE,
        capabilities={"MEDICAL"},
        is_icu=True,
        is_reserve=True,
        available_icu_count=2,
        min_icu_reserve=1
    )
    prop = Proposal(id="p-4", incident_id=sample_incident_medical.id, resource_id=icu_ambulance.id)

    # Urgent HIGH is blocked because it's NOT CRITICAL
    ok, code, msg = engine.validate_proposal(sample_incident_medical, icu_ambulance, prop, {}, set())
    assert not ok
    assert code == FailureCodes.ERR_B1_ICU_RESERVE_PROTECTED


def test_rule_b1_icu_reserve_allowed_for_critical(engine, sample_incident_critical_med):
    icu_ambulance = Resource(
        id="AMB-ICU-01",
        name="ICU Reserve Unit",
        type=ResourceType.AMBULANCE,
        status=ResourceStatus.AVAILABLE,
        capabilities={"MEDICAL"},
        is_icu=True,
        is_reserve=True,
        available_icu_count=2,
        min_icu_reserve=1
    )
    prop = Proposal(id="p-5", incident_id=sample_incident_critical_med.id, resource_id=icu_ambulance.id)

    ok, code, msg = engine.validate_proposal(sample_incident_critical_med, icu_ambulance, prop, {}, set())
    assert ok
    assert code is None


def test_rule_b2_specialized_team_only(engine):
    avalanche_team = Resource(
        id="TEAM-AV-01",
        name="Avalanche Search Team",
        type=ResourceType.RESCUE_TEAM,
        status=ResourceStatus.AVAILABLE,
        capabilities={"AVALANCHE_RESCUE", "RESCUE"},
        is_specialized=True,
        specialty="AVALANCHE"
    )
    # Task is standard medical
    inc_medical = Incident(
        id="inc-med-02",
        emergency_type=EmergencyType.MEDICAL,
        location="Downtown",
        urgency=Urgency.MEDIUM
    )
    prop = Proposal(id="p-6", incident_id=inc_medical.id, resource_id=avalanche_team.id)

    ok, code, msg = engine.validate_proposal(inc_medical, avalanche_team, prop, {}, set())
    assert not ok
    assert code == FailureCodes.ERR_B2_SPECIALIZED_TEAM_ONLY


def test_rule_b3_min_icu_reserve_breached(engine, sample_incident_medical):
    icu_ambulance = Resource(
        id="AMB-ICU-01",
        name="ICU Reserve Unit",
        type=ResourceType.AMBULANCE,
        status=ResourceStatus.AVAILABLE,
        capabilities={"MEDICAL"},
        is_icu=True,
        is_reserve=True,
        available_icu_count=1,  # matches min_icu_reserve limit
        min_icu_reserve=1
    )
    prop = Proposal(id="p-7", incident_id=sample_incident_medical.id, resource_id=icu_ambulance.id)

    ok, code, msg = engine.validate_proposal(sample_incident_medical, icu_ambulance, prop, {}, set())
    assert not ok
    assert code == FailureCodes.ERR_B3_MIN_RESERVE_BREACHED


# ============================================================================
# RULE GROUP C TESTS: CONSISTENCY
# ============================================================================

def test_rule_c1_double_booking(engine, sample_incident_medical, sample_ambulance):
    active_assignments = {"AMB-01": "inc-med-00"}
    prop = Proposal(id="p-8", incident_id=sample_incident_medical.id, resource_id=sample_ambulance.id)

    ok, code, msg = engine.validate_proposal(sample_incident_medical, sample_ambulance, prop, active_assignments, set())
    assert not ok
    assert code == FailureCodes.ERR_C1_DOUBLE_BOOKING


def test_rule_c2_stale_proposal(engine, sample_incident_medical, sample_ambulance):
    prop = Proposal(
        id="p-9",
        incident_id=sample_incident_medical.id,
        resource_id=sample_ambulance.id,
        resource_version_snapshot=1
    )

    # Simulate resource state modification before approval
    live_resource = sample_ambulance.model_copy()
    live_resource.version = 2  # updated in background

    ok, code, msg = engine.validate_approval(
        prop, sample_incident_medical, live_resource,
        actor_id="usr-disp-1", actor_type=ActorType.HUMAN_DISPATCHER,
        user_roles={"Dispatcher"}, active_assignments={}, assigned_incidents=set()
    )
    assert not ok
    assert code == FailureCodes.ERR_C2_STALE_PROPOSAL


def test_rule_c3_incident_already_assigned(engine, sample_incident_medical, sample_ambulance):
    assigned_incidents = {"inc-med-01"}
    prop = Proposal(id="p-10", incident_id=sample_incident_medical.id, resource_id=sample_ambulance.id)

    ok, code, msg = engine.validate_proposal(sample_incident_medical, sample_ambulance, prop, {}, assigned_incidents)
    assert not ok
    assert code == FailureCodes.ERR_C3_INCIDENT_ALREADY_ASSIGNED


# ============================================================================
# RULE GROUP D TESTS: AUTHORIZATION
# ============================================================================

def test_rule_d1_ai_self_approval_denied(engine, sample_incident_medical, sample_ambulance):
    prop = Proposal(id="p-11", incident_id=sample_incident_medical.id, resource_id=sample_ambulance.id)

    ok, code, msg = engine.validate_approval(
        prop, sample_incident_medical, sample_ambulance,
        actor_id="agent-01", actor_type=ActorType.AI_AGENT,
        user_roles=set(), active_assignments={}, assigned_incidents=set()
    )
    assert not ok
    assert code == FailureCodes.ERR_D1_AI_SELF_APPROVAL_DENIED


def test_rule_d2_unauthorized_dispatcher(engine, sample_incident_medical, sample_ambulance):
    prop = Proposal(id="p-12", incident_id=sample_incident_medical.id, resource_id=sample_ambulance.id)

    # Actor is an Observer, missing Dispatcher role
    ok, code, msg = engine.validate_approval(
        prop, sample_incident_medical, sample_ambulance,
        actor_id="usr-obs-1", actor_type=ActorType.HUMAN_DISPATCHER,
        user_roles={"Observer"}, active_assignments={}, assigned_incidents=set()
    )
    assert not ok
    assert code == FailureCodes.ERR_D2_UNAUTHORIZED_DISPATCHER
