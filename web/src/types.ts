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
  // Optional voice intake metadata preserved separately from source_message
  english_translation?: string | null;
  translation_status?: string | null;
  translation_note?: string | null;
  language_confidence?: number | null;
  language_uncertain?: boolean;
  intake_channel?: string | null;
  capture_method?: string | null;
  session_id?: string | null;
  call_started_at?: string | null;
  call_duration_sec?: number | null;
  medical_or_environmental_risks?: string[];
  injuries_or_immediate_risks?: string[];
  road_or_weather_concerns?: string[];
  requested_assistance?: string | null;
  missing_info?: string[];
  people_affected_unknown?: boolean;
  priority_rank?: number | null;
  caller_ref_masked?: string | null;
  whisper_language?: string | null;
  whisper_confidence?: number | null;
  caller_verified?: boolean;
  verification_status?: string | null;
  llm_provider?: string | null;
  llm_model?: string | null;
  llm_fallback_used?: boolean;
  llm_note?: string | null;
  llm_summary?: string | null;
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

export type VoiceLanguageOption = "auto" | "hi" | "en" | "hinglish";

export interface LanguageDetectionResult {
  detected_language: "hi" | "en" | "hinglish" | "uncertain" | string;
  confidence: number;
  uncertain: boolean;
  reason: string;
  provider: string;
}

export interface TranslationResult {
  original_text: string;
  english_translation: string | null;
  source_language: string;
  status: "translated" | "not_needed" | "partial" | "unavailable" | "error" | string;
  provider: string;
  note?: string | null;
}

export interface TranslateResponse {
  is_simulation: boolean;
  language_detection: LanguageDetectionResult;
  translation: TranslationResult;
  extraction?: VoiceExtractionResult;
  interpreter?: InterpreterSummary;
}

export interface TranscribeResponse {
  is_simulation: boolean;
  status: "transcribed" | "no_speech" | string;
  transcript: string;
  whisper_language: string;
  detected_language: string;
  language_probability: number;
  confidence: number;
  duration_sec: number;
  model_size: string;
  provider: string;
  no_speech_probability?: number;
  note?: string | null;
  language_detection?: LanguageDetectionResult | null;
}

export interface VoiceExtractionResult {
  village_id: string;
  village: string;
  emergency_type: string;
  severity: string;
  people_affected: number | null;
  medical_or_environmental_risks: string[];
  injuries_or_immediate_risks?: string[];
  road_or_weather_concerns: string[];
  requested_assistance?: string;
  missing_info: string[];
  recommended_resource_kind: string;
  protocol_topic: string;
}

export type PipelineStageStatus =
  | "waiting"
  | "processing"
  | "completed"
  | "failed"
  | "escalated";

export interface PipelineStage {
  step: number;
  label: string;
  status: PipelineStageStatus;
}

export interface RecommendedResourceSummary {
  kind: string;
  available_count: number;
  total_count: number;
  candidate_id: string | null;
  availability_status: string;
}

export interface VoiceCedarDecisionSummary {
  status: string;
  policy_id?: string | null;
  reason?: string | null;
  audit_id?: string | null;
}

export type InterpreterProvider = "auto" | "ollama" | "gemini" | "local";

export interface LlmStatusResponse {
  recommended_provider: InterpreterProvider;
  gemini: {
    configured: boolean;
    default_model: string;
    env_var: string;
  };
  ollama: {
    reachable: boolean;
    base_url: string;
    models: string[];
    default_model: string | null;
    error: string | null;
  };
  local: {
    available: boolean;
    description: string;
  };
  whisper?: {
    installed: boolean;
    provider: string;
    model_size: string;
    device: string;
    compute_type: string;
    loaded_models: string[];
    supported_languages: string[];
  };
}

export interface InterpreterSummary {
  requested_provider: string;
  provider_used: string;
  model_used: string | null;
  fallback_used: boolean;
  note: string | null;
  summary: string | null;
}

export interface VoiceIntakePayload {
  session_id: string;
  channel?: string;
  capture_method?: string;
  original_transcript: string;
  english_translation?: string | null;
  selected_language?: VoiceLanguageOption;
  whisper_language?: string | null;
  whisper_confidence?: number | null;
  call_duration_sec?: number;
  call_started_at?: string;
  location_consent?: boolean;
  caller_verified?: boolean;
  village_hint?: string | null;
  caller_ref_masked?: string | null;
  interpreter_provider?: InterpreterProvider;
  interpreter_model?: string | null;
}

export interface VoiceIntakeResponse {
  is_simulation: boolean;
  model_mode: string;
  interpreter?: InterpreterSummary;
  incident_id: string;
  incident: Incident;
  language_detection: LanguageDetectionResult;
  translation: TranslationResult;
  extraction: VoiceExtractionResult;
  priority_rank: number;
  recommended_resource: RecommendedResourceSummary;
  route_constraints: string[];
  cedar_decision: VoiceCedarDecisionSummary;
  supervisor_approval_status: string;
  protocol: ProtocolNote;
  pipeline_stages: PipelineStage[];
  dispatch_outcome?: Record<string, unknown> | null;
}

export interface VoiceVerifyResponse {
  is_simulation: boolean;
  verified: boolean;
  audit_id: string;
  incident: Incident;
}
