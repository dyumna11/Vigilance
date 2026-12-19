import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App, { POLL_INTERVAL_MS } from "../App";
import { get_protocol } from "../api/client";
import districtGraph from "../data/district_graph.json";
import sheltersSeed from "../data/shelters.json";
import type { Shelter } from "../types";
import { forecast_supply } from "../utils/supplyForecast";

describe("forecast_supply & get_protocol", () => {
  it("computes deterministic stock/usage-rate runway and flags SHL-02 warning", () => {
    const shl01 = sheltersSeed.find((s) => s.id === "SHL-01") as Shelter;
    const shl02 = sheltersSeed.find((s) => s.id === "SHL-02") as Shelter;

    const f1 = forecast_supply(shl01);
    expect(f1.alert_level).toBe("ok");
    expect(f1.needs_resupply).toBe(false);
    expect(f1.categories.fuel_liters.hours_to_reserve).toBe(70);

    const f2 = forecast_supply(shl02);
    expect(f2.alert_level).toBe("critical");
    expect(f2.needs_resupply).toBe(true);
    expect(f2.min_hours_to_reserve).toBe(1.5);
  });

  it("resolves protocols via get_protocol fallback with demo disclaimer", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new Error("offline fallback"))
    );
    const proto = await get_protocol("avalanche_burial_window");
    expect(proto.found).toBe(true);
    expect(proto.id).toBe("PROTO-01");
    expect(proto.disclaimer).toContain("NOT MEDICAL");
  });
});

describe("Vigilance 3-Page Control Room Dashboard", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  function buildMockFetch() {
    let heliApproved = false;
    let surgeTriggered = false;

    const baseResources = [
      {
        id: "RES-HEL-01",
        name: "Garuda-1 Rescue Helicopter",
        kind: "helicopter",
        location: "Kailashpur",
        village_id: "V01",
        status: "available",
        current_assignment: null,
        capacity: 4,
        weather_window_min: 35,
        cruise_speed_kmh: 140,
        requires_supervisor_approval: true,
      },
      {
        id: "RES-AMB-01",
        name: "Mountain Ambulance 01",
        kind: "ambulance",
        location: "Kailashpur",
        village_id: "V01",
        status: "available",
        current_assignment: null,
        capacity: 2,
        weather_window_min: null,
        cruise_speed_kmh: null,
        requires_supervisor_approval: false,
      },
      {
        id: "RES-SNOW-01",
        name: "Snow-Clearing Team Alpha",
        kind: "snow_clearing_team",
        location: "Kailashpur",
        village_id: "V01",
        status: "assigned",
        current_assignment: "INC-MSG-003",
        capacity: 1,
        weather_window_min: null,
        cruise_speed_kmh: null,
        requires_supervisor_approval: false,
      },
    ];

    return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";

      if (url.endsWith("/surge") && method === "POST") {
        surgeTriggered = true;
        return new Response(
          JSON.stringify({
            is_simulation: true,
            model_mode: "replay",
            messages_processed: 50,
            incidents_created: 50,
            assigned_count: 18,
            pending_approval_count: 1,
            human_review_count: 31,
            parse_human_review_count: 0,
            dispatch_results: [],
          }),
          { status: 200 }
        );
      }

      if (url.endsWith("/approve") && method === "POST") {
        heliApproved = true;
        return new Response(
          JSON.stringify({
            status: "allowed",
            allowed: true,
            action: "AssignHelicopter",
            acting_role: "Supervisor",
            incident_id: "INC-MSG-001",
            resource_id: "RES-HEL-01",
            assignment_id: "ASN-HELI-01",
            audit_id: "AUD-APP-1",
            policy_id: "PERMIT_DISPATCH_AGENT",
            deciding_policies: ["PERMIT_DISPATCH_AGENT"],
            reason: "Allowed by Cedar policy.",
          }),
          { status: 200 }
        );
      }

      if (url.includes("/incidents")) {
        const items = surgeTriggered
          ? [
              {
                id: "INC-MSG-001",
                source_message_id: "MSG-001",
                emergency_type: "avalanche",
                village_id: "V08",
                village: "Surya Top",
                people_affected: 6,
                severity: "CRITICAL",
                estimated_flight_time_min: 20,
                needs_helicopter: true,
                recommended_resource_kind: "helicopter",
                protocol_topic: "avalanche_burial_window",
                summary: "CRITICAL avalanche at Surya Top",
                source_message: "URGENT SOS from Surya Top ridge!",
                language: "en",
                status: heliApproved ? "assigned" : "pending_approval",
                assigned_resource: "RES-HEL-01",
                assignment_id: "ASN-HELI-01",
                decision_basis: "Decision based on: Avalanche Burial Survival Window",
                blocked_attempts: [],
                replan_attempts: 1,
              },
              {
                id: "INC-MSG-002",
                source_message_id: "MSG-002",
                emergency_type: "hypothermia_frostbite",
                village_id: "V12",
                village: "Meghdoot Valley",
                people_affected: 1,
                severity: "CRITICAL",
                estimated_flight_time_min: 22,
                needs_helicopter: true,
                recommended_resource_kind: "helicopter",
                protocol_topic: "hypothermia_triage",
                summary: "CRITICAL hypothermia frostbite at Meghdoot Valley",
                source_message: "Emergency Meghdoot Valley!! Dada ji unconscious hain",
                language: "hinglish",
                status: "human_review",
                decision_basis: "Decision based on: Hypothermia and Frostbite Staging",
                review_reason:
                  "Escalated to human review after 3 blocked attempt(s): HELI_CRITICAL_AND_WEATHER_WINDOW; NO_BLOCKED_ROAD_DISPATCH; NO_BLOCKED_ROAD_DISPATCH",
                replan_attempts: 3,
                blocked_attempts: [
                  {
                    attempt: 1,
                    action: "AssignHelicopter",
                    resource_id: "RES-HEL-01",
                    road_id: null,
                    policy_id: "HELI_CRITICAL_AND_WEATHER_WINDOW",
                    reason:
                      "Helicopter can only be assigned to CRITICAL incidents whose flight time fits inside the remaining weather window.",
                  },
                  {
                    attempt: 2,
                    action: "Dispatch",
                    resource_id: "RES-AMB-01",
                    road_id: "ROAD-16",
                    policy_id: "NO_BLOCKED_ROAD_DISPATCH",
                    reason:
                      "Cannot dispatch down a blocked road when no alternative mode is available.",
                  },
                ],
              },
              {
                id: "INC-MSG-003",
                source_message_id: "MSG-003",
                emergency_type: "heavy_snowfall_road_block",
                village_id: "V05",
                village: "Shikhar Ridge",
                people_affected: 0,
                severity: "HIGH",
                needs_helicopter: false,
                recommended_resource_kind: "snow_clearing_team",
                protocol_topic: "road_clearance_cascade",
                summary: "HIGH heavy snowfall road block at Shikhar Ridge",
                source_message: "Heavy snowfall blocked Shikhar Ridge road.",
                language: "en",
                status: "assigned",
                assigned_resource: "RES-SNOW-01",
                decision_basis: "Decision based on: Road Clearance Before Ground Dispatch",
                blocked_attempts: [],
                replan_attempts: 1,
              },
            ]
          : [];
        return new Response(JSON.stringify({ is_simulation: true, count: items.length, items }), {
          status: 200,
        });
      }

      if (url.includes("/resources")) {
        const items = baseResources.map((r) =>
          r.id === "RES-HEL-01"
            ? {
                ...r,
                status: heliApproved ? "assigned" : "available",
                current_assignment: heliApproved ? "INC-MSG-001" : null,
              }
            : r
        );
        return new Response(JSON.stringify({ is_simulation: true, count: items.length, items }), {
          status: 200,
        });
      }

      if (url.includes("/audit")) {
        const items = surgeTriggered
          ? [
              {
                id: "AUD-0",
                time: "2026-12-18T21:00:00+05:30",
                agent: "DispatchAgent:dispatch-agent-1",
                action: "AssignHelicopter",
                cedar_result: "DENY",
                policy_id: "HELI_SUPERVISOR_APPROVAL",
                incident_id: "INC-MSG-001",
                resource_id: "RES-HEL-01",
                assignment_id: "ASN-HELI-01",
                reason: "Every helicopter dispatch requires explicit human supervisor approval.",
              },
              {
                id: "AUD-1",
                time: "2026-12-18T21:00:10+05:30",
                agent: "DispatchAgent:dispatch-agent-1",
                action: "AssignHelicopter",
                cedar_result: "DENY",
                policy_id: "HELI_CRITICAL_AND_WEATHER_WINDOW",
                incident_id: "INC-MSG-002",
                resource_id: "RES-HEL-01",
                reason: "Remaining weather window too small.",
              },
              ...(heliApproved
                ? [
                    {
                      id: "AUD-2",
                      time: "2026-12-18T21:01:00+05:30",
                      agent: "DispatchAgent:dispatch-agent-1",
                      action: "AssignHelicopter",
                      cedar_result: "ALLOW",
                      policy_id: "PERMIT_DISPATCH_AGENT",
                      incident_id: "INC-MSG-001",
                      resource_id: "RES-HEL-01",
                      assignment_id: "ASN-HELI-01",
                      reason: "Allowed by Cedar policy.",
                    },
                  ]
                : []),
            ]
          : [];
        return new Response(JSON.stringify({ is_simulation: true, count: items.length, items }), {
          status: 200,
        });
      }

      if (url.endsWith("/district-graph")) {
        return new Response(JSON.stringify(districtGraph), { status: 200 });
      }

      if (url.endsWith("/shelters")) {
        const items = (sheltersSeed as Shelter[]).map((s) => ({
          ...s,
          forecast: forecast_supply(s),
        }));
        return new Response(JSON.stringify({ is_simulation: true, count: items.length, items }), {
          status: 200,
        });
      }

      if (url.includes("/protocols/")) {
        const topic = decodeURIComponent(url.split("/protocols/")[1] ?? "");
        const protoMap: Record<string, { id: string; title: string; text: string }> = {
          avalanche_burial_window: {
            id: "PROTO-01",
            title: "Avalanche Burial Survival Window",
            text: "[DEMO ONLY - NOT MEDICAL ADVICE] Survival drops rapidly after 30 minutes.",
          },
          hypothermia_triage: {
            id: "PROTO-02",
            title: "Hypothermia and Frostbite Staging",
            text: "[DEMO ONLY - NOT MEDICAL ADVICE] Severe hypothermia with altered consciousness is CRITICAL.",
          },
          road_clearance_cascade: {
            id: "PROTO-04",
            title: "Road Clearance Before Ground Dispatch",
            text: "[DEMO ONLY - NOT MEDICAL ADVICE] Assign a snow-clearing team first to reopen the corridor.",
          },
        };
        const match = protoMap[topic];
        return new Response(
          JSON.stringify(
            match
              ? {
                  found: true,
                  ...match,
                  topic,
                  disclaimer: "DEMO CONTENT ONLY — NOT MEDICAL OR OPERATIONAL ADVICE.",
                }
              : {
                  found: false,
                  topic,
                  disclaimer: "DEMO CONTENT ONLY — NOT MEDICAL OR OPERATIONAL ADVICE.",
                }
          ),
          { status: 200 }
        );
      }

      return new Response("{}", { status: 404 });
    });
  }

  it("supports 3-page navigation, map interaction, surge, supervisor approval, protocols, and shelters/resources", async () => {
    const fetchMock = buildMockFetch();
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();

    render(<App />);

    // Preserved header
    expect(screen.getByText(/SIMULATION ONLY \(SYNTHETIC DATA\)/i)).toBeInTheDocument();
    expect(screen.getByTestId("mode-badge")).toHaveTextContent("MODE: REPLAY");

    // Page 1 (Home): SVG map with all 12 villages + interactive selection
    await waitFor(() => {
      expect(screen.getByRole("img", { name: /SVG Road Graph/i })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Village Surya Top/i })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Village Kailashpur/i })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Village Kailashpur/i }));
    expect(screen.getByLabelText("Selected Village Details")).toHaveTextContent(/Kailashpur \(V01\)/i);

    // Trigger POST /surge in REPLAY mode
    await user.click(screen.getByRole("button", { name: /Simulate Surge \(REPLAY\)/i }));

    await waitFor(() => {
      const approvalsSection = screen.getByLabelText("Supervisor Approvals");
      expect(
        within(approvalsSection).getByRole("button", { name: /Approve Helicopter Dispatch/i })
      ).toBeInTheDocument();
      expect(within(approvalsSection).getByText(/Remaining Weather Window/i)).toBeInTheDocument();
      expect(within(approvalsSection).getByText(/35 min/i)).toBeInTheDocument();
      expect(within(approvalsSection).getByText(/20 min/i)).toBeInTheDocument();
      const auditSection = screen.getByLabelText("Cedar Audit Log");
      expect(within(auditSection).getByText(/HELI_CRITICAL_AND_WEATHER_WINDOW/i)).toBeInTheDocument();
    });

    // Verify surge payload defaulted to REPLAY
    const surgeCalls = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/surge"));
    expect(surgeCalls).toHaveLength(1);
    expect(JSON.parse(String(surgeCalls[0][1]?.body))).toMatchObject({ mode: "replay" });

    // Supervisor approves helicopter dispatch on Home page
    await user.click(screen.getByRole("button", { name: /Approve Helicopter Dispatch/i }));

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent(/APPROVED/i);
      const auditSection = screen.getByLabelText("Cedar Audit Log");
      expect(within(auditSection).getByText(/PERMIT_DISPATCH_AGENT/i)).toBeInTheDocument();
    });

    // Navigate to Page 2: Incidents & Protocols (state persists)
    await user.click(screen.getByRole("button", { name: /Incidents & Protocols/i }));

    await waitFor(() => {
      expect(screen.getByLabelText("Incident Overview")).toBeInTheDocument();
      expect(screen.getByTestId("incident-count-summary")).toHaveTextContent(
        "Showing 3 of 3 incidents"
      );
      const queueRegion = screen.getByRole("region", { name: "Incident Queue" });
      expect(within(queueRegion).getByText("INC-MSG-001")).toBeInTheDocument();
      expect(within(queueRegion).getByText("INC-MSG-002")).toBeInTheDocument();
      expect(within(queueRegion).getByText("INC-MSG-003")).toBeInTheDocument();
      expect(screen.getByLabelText("Extracted Incident Information")).toBeInTheDocument();
      expect(screen.getByLabelText("Protocol-Based Recommendations")).toHaveTextContent(
        /Avalanche Burial Survival Window/i
      );
      expect(screen.getByLabelText("Actual Cedar Authorization Decisions")).toBeInTheDocument();
    });

    // Test Village filter + Condition filter + Severity filter + Search together
    const villageSelect = screen.getByLabelText("Filter by Village");
    const conditionSelect = screen.getByLabelText("Filter by Condition");
    const severitySelect = screen.getByLabelText("Filter by Severity");
    const queueRegion = screen.getByRole("region", { name: "Incident Queue" });

    // Village filter -> Meghdoot Valley
    await user.selectOptions(villageSelect, "Meghdoot Valley");
    expect(screen.getByTestId("incident-count-summary")).toHaveTextContent(
      "Showing 1 of 3 incidents"
    );
    expect(within(queueRegion).getByText("INC-MSG-002")).toBeInTheDocument();
    expect(within(queueRegion).queryByText("INC-MSG-001")).not.toBeInTheDocument();

    // Reset back to all villages, then test Condition filter
    await user.selectOptions(villageSelect, "ALL");
    await user.selectOptions(conditionSelect, "heavy_snowfall_road_block");
    expect(screen.getByTestId("incident-count-summary")).toHaveTextContent(
      "Showing 1 of 3 incidents"
    );
    expect(within(queueRegion).getByText("INC-MSG-003")).toBeInTheDocument();

    // Combine Condition + Severity filter -> 0 matches -> helpful empty state
    await user.selectOptions(severitySelect, "CRITICAL");
    expect(screen.getByTestId("incident-count-summary")).toHaveTextContent(
      "Showing 0 of 3 incidents"
    );
    expect(
      screen.getByText(/No incidents match the current search and dropdown filters/i)
    ).toBeInTheDocument();

    // Reset filters, then combine Severity=CRITICAL + Search="Meghdoot"
    await user.click(screen.getByRole("button", { name: /Reset Filters/i }));
    await user.selectOptions(severitySelect, "CRITICAL");
    await user.type(screen.getByLabelText("Search incidents"), "Meghdoot");
    expect(screen.getByTestId("incident-count-summary")).toHaveTextContent(
      "Showing 1 of 3 incidents"
    );
    expect(within(queueRegion).getByText("INC-MSG-002")).toBeInTheDocument();
    expect(within(queueRegion).queryByText("INC-MSG-003")).not.toBeInTheDocument();

    // Clicking INC-MSG-002 row selects it and updates right-side Protocol panel
    await user.click(within(queueRegion).getByText("INC-MSG-002"));
    await waitFor(() => {
      expect(screen.getByLabelText("Protocol-Based Recommendations")).toHaveTextContent(
        /Hypothermia and Frostbite Staging/i
      );
    });

    const expandBtns = screen.getAllByRole("button", { name: /Expand Details/i });
    await user.click(expandBtns[0]);
    expect(screen.getByText(/Review \/ Block Reason:/i)).toBeInTheDocument();

    // Navigate to Page 3: Shelters & Resources (state persists)
    await user.click(screen.getByRole("button", { name: /Shelters & Resources/i }));

    await waitFor(() => {
      expect(screen.getByTestId("shelter-card-SHL-01")).toBeInTheDocument();
      expect(screen.getByTestId("shelter-card-SHL-02")).toHaveTextContent(/Low supply warning/i);
      expect(screen.getByTestId("shelter-card-SHL-03")).toBeInTheDocument();
      expect(screen.getByLabelText("Helicopter Conflict Analysis")).toHaveTextContent(
        /42 min total \(15 min left after #1\)/i
      );
      expect(screen.getByLabelText("Supply Forecast")).toBeInTheDocument();
    });

    // Test Dispatchable Resources filters on Page 3
    const resourcesSection = screen.getByLabelText("Dispatchable Resources");
    await user.selectOptions(
      within(resourcesSection).getByLabelText("Filter resources by availability"),
      "assigned"
    );
    expect(within(resourcesSection).getByText(/RES-HEL-01/i)).toBeInTheDocument();
    expect(within(resourcesSection).queryByText(/RES-AMB-01/i)).not.toBeInTheDocument();

    // Return to Home without losing simulation data
    await user.click(screen.getByRole("button", { name: /^Home/i }));
    expect(screen.getByLabelText("Control Room Summary")).toHaveTextContent(/Active Incidents3/i);
  });

  it("polls dashboard endpoints every 2 seconds", async () => {
    vi.useFakeTimers();
    const fetchMock = buildMockFetch();
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    await act(async () => {
      await Promise.resolve();
    });

    const initialIncidentCalls = fetchMock.mock.calls.filter(([u]) =>
      String(u).includes("/incidents")
    ).length;
    expect(initialIncidentCalls).toBe(1);

    await act(async () => {
      vi.advanceTimersByTime(POLL_INTERVAL_MS);
      await Promise.resolve();
    });

    const afterOneTick = fetchMock.mock.calls.filter(([u]) =>
      String(u).includes("/incidents")
    ).length;
    expect(afterOneTick).toBe(2);
  });
});
