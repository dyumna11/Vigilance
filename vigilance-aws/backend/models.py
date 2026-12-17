import datetime
from enum import Enum
from typing import List, Optional, Set
from pydantic import BaseModel, Field


class EmergencyType(str, Enum):
    MEDICAL = "MEDICAL"
    AVALANCHE = "AVALANCHE"
    POWER_OUTAGE = "POWER_OUTAGE"
    STRANDED_CIVILIANS = "STRANDED_CIVILIANS"


class Urgency(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class IncidentStatus(str, Enum):
    OPEN = "OPEN"
    ASSIGNED = "ASSIGNED"
    RESOLVED = "RESOLVED"


class ResourceType(str, Enum):
    AMBULANCE = "AMBULANCE"
    RESCUE_TEAM = "RESCUE_TEAM"
    GENERATOR = "GENERATOR"
    SHELTER = "SHELTER"


class ResourceStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    ASSIGNED = "ASSIGNED"
    MAINTENANCE = "MAINTENANCE"
    OFFLINE = "OFFLINE"


class ProposalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"


class ActorType(str, Enum):
    AI_AGENT = "AI_AGENT"
    HUMAN_DISPATCHER = "HUMAN_DISPATCHER"
    SYSTEM = "SYSTEM"


class ActionType(str, Enum):
    PROPOSE = "PROPOSE"
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    BLOCK = "BLOCK"


class Incident(BaseModel):
    id: str = Field(..., description="Unique incident UUID")
    emergency_type: EmergencyType
    location: str
    people_affected: int = Field(default=1, ge=0)
    urgency: Urgency
    missing_info: List[str] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    status: IncidentStatus = IncidentStatus.OPEN
    created_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc))


class Resource(BaseModel):
    id: str = Field(..., description="Unique resource ID (e.g. AMB-01)")
    name: str
    type: ResourceType
    status: ResourceStatus = ResourceStatus.AVAILABLE
    capabilities: Set[str] = Field(default_factory=set, description="e.g. {'BLS', 'ALS', 'AVALANCHE_RESCUE', 'HEAVY_GEN'}")
    capacity: int = Field(default=0, description="Current total capacity (e.g., shelter capacity or generator kW)")
    available_capacity: int = Field(default=0, description="Available remaining capacity")
    is_icu: bool = False
    is_reserve: bool = False
    is_specialized: bool = False
    specialty: Optional[str] = None
    min_icu_reserve: int = 1
    available_icu_count: int = 3
    version: int = Field(default=1, description="For optimistic locking / stale check")


class Proposal(BaseModel):
    id: str
    incident_id: str
    resource_id: str
    proposed_by: str = "triage_agent"
    proposed_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc))
    status: ProposalStatus = ProposalStatus.PENDING
    resource_version_snapshot: int = 1
    validation_failure_code: Optional[str] = None
    validation_message: Optional[str] = None


class AuditEntry(BaseModel):
    id: str
    proposal_id: Optional[str] = None
    incident_id: str
    resource_id: str
    actor_id: str
    actor_type: ActorType
    action: ActionType
    status: str  # "SUCCESS", "BLOCKED", "FAILED"
    failure_code: Optional[str] = None
    message: str
    timestamp: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc))
    policy_snapshot: Optional[str] = None
