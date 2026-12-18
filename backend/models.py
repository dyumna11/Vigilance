"""Pydantic schemas and constants for Vigilance synthetic data and DynamoDB records."""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class EmergencyType(str, Enum):
    HEAVY_SNOWFALL_ROAD_BLOCK = "heavy_snowfall_road_block"
    AVALANCHE = "avalanche"
    STRANDED_TRAVELLERS = "stranded_travellers"
    HYPOTHERMIA_FROSTBITE = "hypothermia_frostbite"
    POWER_OUTAGE = "power_outage"
    SHELTER_SUPPLY_SHORTAGE = "shelter_supply_shortage"


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ResourceKind(str, Enum):
    HELICOPTER = "helicopter"
    SNOW_CLEARING_TEAM = "snow_clearing_team"
    AVALANCHE_RESCUE_TEAM = "avalanche_rescue_team"
    AMBULANCE = "ambulance"
    MEDICAL_TEAM = "medical_team"
    GENERATOR = "generator"
    SUPPLY_CONVOY = "supply_convoy"
    RESCUE_VEHICLE = "rescue_vehicle"


class RoadStatus(str, Enum):
    OPEN = "open"
    BLOCKED = "blocked"


class Village(BaseModel):
    id: str
    name: str
    elevation_m: int
    population: int
    x: int
    y: int
    has_helipad: bool = False
    has_shelter: bool = False
    is_simulation: bool = True


class Road(BaseModel):
    id: str
    from_village_id: str = Field(..., alias="from")
    to_village_id: str = Field(..., alias="to")
    from_village: str
    to_village: str
    distance_km: float
    travel_time_min: int
    status: RoadStatus
    alt_mode: str = "none"
    block_reason: Optional[str] = None
    is_simulation: bool = True

    model_config = {"populate_by_name": True}


class ShelterReserve(BaseModel):
    beds: int = Field(..., gt=0)
    fuel_liters: int = Field(..., gt=0)
    food_rations: int = Field(..., gt=0)
    medical_kits: int = Field(..., gt=0)


class Shelter(BaseModel):
    id: str
    name: str
    village_id: str
    village: str
    beds_total: int
    beds_free: int
    fuel_liters: int
    food_rations: int
    medical_kits: int
    minimum_reserve: ShelterReserve
    status: str = "operational"
    is_simulation: bool = True


class Resource(BaseModel):
    id: str
    name: str
    kind: ResourceKind
    location: str
    village_id: str
    status: str = "available"
    current_assignment: Optional[str] = None
    capacity: int = 1
    weather_window_min: Optional[int] = None
    cruise_speed_kmh: Optional[int] = None
    requires_supervisor_approval: bool = False
    is_simulation: bool = True


class ProtocolNote(BaseModel):
    id: str
    topic: str
    title: str
    text: str
    disclaimer: str
    is_simulation: bool = True


class DistressMessage(BaseModel):
    id: str
    received_at: str
    language: str
    channel: str
    village_id: str
    village: str
    text: str
    expected_emergency_type: EmergencyType
    expected_severity: Severity
    people_affected_hint: Optional[int] = None
    estimated_flight_time_min: Optional[int] = None
    requires_helicopter_conflict: bool = False
    conflict_group: Optional[str] = None
    is_vague: bool = False
    duplicate_of: Optional[str] = None
    is_simulation: bool = True


class DistrictGraph(BaseModel):
    district_name: str
    seed: int
    is_simulation: bool = True
    villages: List[Village]
    roads: List[Road]


class SyntheticDataset(BaseModel):
    seed: int
    generated_at: str
    district_graph: DistrictGraph
    resources: List[Resource]
    shelters: List[Shelter]
    protocols: List[ProtocolNote]
    messages: List[DistressMessage]

    def to_dynamo_tables(self) -> Dict[str, List[Dict[str, Any]]]:
        """Return initial seed items keyed by logical DynamoDB table name."""
        return {
            "Roads": [r.model_dump(mode="json", by_alias=True) for r in self.district_graph.roads],
            "Resources": [r.model_dump(mode="json") for r in self.resources],
            "Shelters": [s.model_dump(mode="json") for s in self.shelters],
            "Protocols": [p.model_dump(mode="json") for p in self.protocols],
        }
