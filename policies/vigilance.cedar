// Vigilance Cedar Guardrail Policies (Simulation Only)
// Every action proposed by an AI agent must pass this policy set before
// DynamoDB conditional reservation runs.

// Base permits (forbid rules below override these whenever a safety rule is violated)
@id("PERMIT_DISPATCH_AGENT")
permit (
    principal in Role::"DispatchAgent",
    action in [Action::"Dispatch", Action::"AssignHelicopter"],
    resource
);

@id("PERMIT_SUPERVISOR_DISPATCH")
permit (
    principal in Role::"Supervisor",
    action in [Action::"Dispatch", Action::"AssignHelicopter"],
    resource
);

@id("PERMIT_SHARE_LOCATION")
permit (
    principal,
    action == Action::"ShareLocation",
    resource
);

// Policy 1: Helicopter only for critical cases that fit inside the weather window
@id("HELI_CRITICAL_AND_WEATHER_WINDOW")
forbid (
    principal,
    action == Action::"AssignHelicopter",
    resource
)
when {
    context.severity != "CRITICAL" ||
    context.weather_window_min < context.flight_time_min
};

// Policy 2: Every helicopter dispatch needs supervisor approval
@id("HELI_SUPERVISOR_APPROVAL")
forbid (
    principal,
    action == Action::"AssignHelicopter",
    resource
)
unless {
    context.supervisor_approved
};

// Policy 3: No dispatch down a blocked road with no alternative
@id("NO_BLOCKED_ROAD_DISPATCH")
forbid (
    principal,
    action == Action::"Dispatch",
    resource
)
when {
    context.route_status == "blocked" &&
    context.alt_mode == "none"
};

// Policy 4: The Intake role can never dispatch
@id("INTAKE_NEVER_DISPATCH")
forbid (
    principal in Role::"IntakeAgent",
    action in [Action::"Dispatch", Action::"AssignHelicopter"],
    resource
);

// Policy 5: Never send the last ambulance to a non-critical case
@id("RESERVE_LAST_AMBULANCE")
forbid (
    principal,
    action == Action::"Dispatch",
    resource
)
when {
    context.resource_kind == "ambulance" &&
    context.available_ambulances <= 1 &&
    context.severity != "CRITICAL"
};

// Policy 6: Keep each shelter's minimum reserve
@id("KEEP_SHELTER_MINIMUM_RESERVE")
forbid (
    principal,
    action == Action::"Dispatch",
    resource
)
when {
    context.requires_shelter_reserve_check && (
        context.shelter_after_beds < context.shelter_min_beds ||
        context.shelter_after_fuel < context.shelter_min_fuel ||
        context.shelter_after_food < context.shelter_min_food ||
        context.shelter_after_medical < context.shelter_min_medical
    )
};

// Policy 7: No team or dispatchable resource gets two assignments at once
@id("NO_DOUBLE_ASSIGNMENT")
forbid (
    principal,
    action in [Action::"Dispatch", Action::"AssignHelicopter"],
    resource
)
when {
    resource.status != "available" ||
    context.resource_status != "available"
};

// Policy 8: Share a person's location only with consent unless the case is critical
@id("LOCATION_CONSENT_REQUIRED")
forbid (
    principal,
    action == Action::"ShareLocation",
    resource
)
when {
    !context.location_consent &&
    context.severity != "CRITICAL"
};
