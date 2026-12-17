// ============================================================================
// VIGILANCE EMERGENCY POLICY STORE: SCENARIO POLICIES (RULE GROUP B)
// ============================================================================

// Rule B1: Protected ICU Reserve Policy
// A protected ICU-capable ambulance cannot be assigned to non-critical incidents
// when reserved for critical life-support operations.
forbid (
    principal,
    action == Action::"DISPATCH",
    resource
)
when {
    resource.is_icu == true &&
    resource.is_reserve == true &&
    principal.incident_urgency != "CRITICAL"
};

// Rule B2: Specialized Rescue Team Eligibility
// Specialized rescue teams (e.g., AVALANCHE) cannot be allocated to non-matching tasks
forbid (
    principal,
    action == Action::"DISPATCH",
    resource
)
when {
    resource.type == "RESCUE_TEAM" &&
    resource.is_specialized == true &&
    resource.specialty == "AVALANCHE" &&
    !(principal.emergency_type in ["AVALANCHE", "STRANDED_CIVILIANS"])
};

// Rule B3: Minimum Resource Reserve Buffer Protection
// Prevent dispatch of reserve-restricted assets if current available count
// falls below or equals configured minimum threshold, unless incident is CRITICAL.
forbid (
    principal,
    action == Action::"DISPATCH",
    resource
)
when {
    resource.is_reserve == true &&
    resource.available_icu_count <= resource.min_icu_reserve &&
    principal.incident_urgency != "CRITICAL"
};
