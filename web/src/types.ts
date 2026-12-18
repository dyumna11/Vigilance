export type ModelMode = "replay" | "mock";

export type Severity = "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";

export interface BlockedAttempt {
  attempt: number;
  action: string;
  resource_id: string | null;
  road_id: string | null;
  policy_id: string;
  reason: string;
}

export interface Incident {
  id: string;
  source_message_id: string;
  emergency_type: string;
  village_id: string;
  village: string;
  people_affected: number;
  severity: Severity;
  estimated_flight_time_min?: number | null;
  location_consent?: boolean;
  needs_helicopter?: boolean;
  recommended_resource_kind?: string | null;
  protocol_topic: string;
  summary: string;
  source_message: string;
  language: string;
  status: "open" | "assigned" | "pending_approval" | "human_review" | string;
  assigned_resource?: string | null;
  assignment_id?: string | null;
  decision_basis?: string | null;
  blocked_attempts?: BlockedAttempt[];
  replan_attempts?: number;
  needs_human_review?: boolean;
  review_reason?: string | null;
  approved_by?: string | null;
  is_simulation?: boolean;
}

export interface Resource {
  id: string;
  name: string;
  kind: string;
  location: string;
  village_id: string;
  status: "available" | "assigned" | string;
  current_assignment?: string | null;
  capacity: number;
  weather_window_min?: number | null;
  cruise_speed_kmh?: number | null;
  requires_supervisor_approval: boolean;
  is_simulation?: boolean;
}

export interface AuditEntry {
  id: string;
  time: string;
  agent: string;
  action: string;
  cedar_result: "ALLOW" | "DENY" | "DENY_RACE" | "ESCALATED" | "N/A" | string;
  policy_id?: string | null;
  deciding_policies?: string[];
  incident_id?: string | null;
  resource_id?: string | null;
  assignment_id?: string | null;
  reason: string;
  is_simulation?: boolean;
}

export interface Village {
  id: string;
  name: string;
  elevation_m: number;
  population: number;
  x: number;
  y: number;
  has_helipad: boolean;
  has_shelter: boolean;
  is_simulation?: boolean;
}

export interface Road {
  id: string;
  from: string;
  to: string;
  from_village: string;
  to_village: string;
  distance_km: number;
  travel_time_min: number;
  status: "open" | "blocked" | string;
  alt_mode: string;
  block_reason?: string | null;
  is_simulation?: boolean;
}

export interface DistrictGraph {
  is_simulation?: boolean;
  district_name: string;
  seed: number;
  villages: Village[];
  roads: Road[];
}

export interface ShelterReserve {
  beds: number;
  fuel_liters: number;
  food_rations: number;
  medical_kits: number;
}

export interface SupplyCategoryForecast {
  current: number;
  minimum_reserve: number;
  above_reserve: number;
  usage_rate_per_hour: number;
  hours_to_reserve: number;
  hours_to_depletion: number;
  status: "ok" | "warning" | "breached";
}

export interface SupplyForecast {
  shelter_id: string;
  shelter_name: string;
  village_id: string;
  village: string;
  shelter_status: string;
  alert_level: "ok" | "warning" | "critical";
  needs_resupply: boolean;
  min_hours_to_reserve: number;
  limiting_category: string | null;
  categories: Record<string, SupplyCategoryForecast>;
  is_simulation: boolean;
}

export interface Shelter {
  id: string;
  name: string;
  village_id: string;
  village: string;
  beds_total: number;
  beds_free: number;
  fuel_liters: number;
  food_rations: number;
  medical_kits: number;
  minimum_reserve: ShelterReserve;
  status: string;
  forecast?: SupplyForecast;
  is_simulation?: boolean;
}

export interface ProtocolNote {
  id?: string;
  topic: string;
  title?: string;
  text?: string;
  disclaimer: string;
  found?: boolean;
  is_simulation?: boolean;
}

export interface ListEnvelope<T> {
  is_simulation: boolean;
  count: number;
  items: T[];
}

export interface SurgeResponse {
  is_simulation: boolean;
  model_mode: string;
  messages_processed: number;
  incidents_created: number;
  assigned_count: number;
  pending_approval_count: number;
  human_review_count: number;
  parse_human_review_count: number;
  dispatch_results: Array<Record<string, unknown>>;
}

export interface GuardDecision {
  status: "allowed" | "blocked" | "pending_approval" | "rejected" | string;
  allowed: boolean;
  action: string;
  acting_role: string;
  incident_id: string;
  resource_id: string;
  assignment_id?: string | null;
  audit_id: string;
  policy_id?: string | null;
  deciding_policies: string[];
  reason: string;
  cedar_context?: Record<string, unknown>;
}
