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

describe("Vigilance Control Room Dashboard", () => {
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
            assigned_count: 30,
            pending_approval_count: 1,
            human_review_count: 19,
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
            policy_id: "PERMIT_SUPERVISOR_DISPATCH",
            deciding_policies: ["PERMIT_SUPERVISOR_DISPATCH"],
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
                protocol_topic: "hypothermia_triage",
                summary: "CRITICAL hypothermia frostbite at Meghdoot Valley",
                source_message: "Emergency Meghdoot Valley!! Dada ji unconscious hain",
                language: "hinglish",
                status: "human_review",
                decision_basis: "Decision based on: Hypothermia and Frostbite Staging",
                review_reason: "Escalated after 3 blocked attempts",
                replan_attempts: 3,
                blocked_attempts: [
                  {
                    attempt: 1,
                    action: "AssignHelicopter",
                    resource_id: "RES-HEL-01",
                    road_id: null,
                    policy_id: "HELI_CRITICAL_AND_WEATHER_WINDOW",
                    reason: "Remaining weather window too small.",
                  },
                ],
              },
            ]
          : [];
        return new Response(JSON.stringify({ is_simulation: true, count: items.length, items }), {
          status: 200,
        });
      }

      if (url.includes("/resources")) {
        const items = baseResources.map((r) => ({
          ...r,
          status: heliApproved ? "assigned" : "available",
          current_assignment: heliApproved ? "INC-MSG-001" : null,
        }));
        return new Response(JSON.stringify({ is_simulation: true, count: items.length, items }), {
          status: 200,
        });
      }

      if (url.includes("/audit")) {
        const items = surgeTriggered
          ? [
              {
                id: "AUD-1",
                time: "2026-12-18T21:00:00+05:30",
                agent: "DispatchAgent:dispatch-agent-1",
                action: "AssignHelicopter",
                cedar_result: "DENY",
                policy_id: "HELI_CRITICAL_AND_WEATHER_WINDOW",
                incident_id: "INC-MSG-002",
                resource_id: "RES-HEL-01",
                reason: "Weather window insufficient after pending assignment.",
              },
              ...(heliApproved
                ? [
                    {
                      id: "AUD-2",
                      time: "2026-12-18T21:01:00+05:30",
                      agent: "Supervisor:supervisor-duty-1",
                      action: "AssignHelicopter",
                      cedar_result: "ALLOW",
                      policy_id: "PERMIT_SUPERVISOR_DISPATCH",
                      incident_id: "INC-MSG-001",
                      resource_id: "RES-HEL-01",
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
        return new Response(
          JSON.stringify({
            found: true,
            id: "PROTO-01",
            topic: "avalanche_burial_window",
            title: "Avalanche Burial Survival Window",
            text: "[DEMO ONLY - NOT MEDICAL ADVICE] Survival drops rapidly after 30 minutes.",
            disclaimer: "DEMO CONTENT ONLY — NOT MEDICAL OR OPERATIONAL ADVICE.",
          }),
          { status: 200 }
        );
      }

      return new Response("{}", { status: 404 });
    });
  }

  it("renders simulation disclaimer, REPLAY default, SVG road graph, shelter warning, surge & approval flow", async () => {
    const fetchMock = buildMockFetch();
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(screen.getByText(/SIMULATION ONLY \(SYNTHETIC DATA\)/i)).toBeInTheDocument();
    expect(screen.getByTestId("mode-badge")).toHaveTextContent("MODE: REPLAY");

    await waitFor(() => {
      expect(screen.getByRole("img", { name: /SVG Road Graph/i })).toBeInTheDocument();
      expect(screen.getByTestId("shelter-card-SHL-02")).toHaveTextContent(/Low supply warning/i);
    });

    // Trigger POST /surge in REPLAY mode
    await user.click(screen.getByRole("button", { name: /Simulate Surge \(REPLAY\)/i }));

    await waitFor(() => {
      expect(screen.getByText(/Approve Helicopter Dispatch/i)).toBeInTheDocument();
      const protocolAside = screen.getByLabelText("Selected Incident Protocol Explanation");
      expect(
        within(protocolAside).getByText(/Decision based on: Avalanche Burial Survival Window/i)
      ).toBeInTheDocument();
      expect(within(protocolAside).getByText(/NOT MEDICAL OR OPERATIONAL ADVICE/i)).toBeInTheDocument();
      const auditSection = screen.getByLabelText("Cedar Audit Log");
      expect(within(auditSection).getByText(/HELI_CRITICAL_AND_WEATHER_WINDOW/i)).toBeInTheDocument();
    });

    const surgeCalls = fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/surge"));
    expect(surgeCalls).toHaveLength(1);
    expect(JSON.parse(String(surgeCalls[0][1]?.body))).toMatchObject({ mode: "replay" });

    // Supervisor approves helicopter dispatch
    await user.click(screen.getByRole("button", { name: /Approve Helicopter Dispatch/i }));

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent(/APPROVED/i);
      const auditSection = screen.getByLabelText("Cedar Audit Log");
      expect(within(auditSection).getByText(/PERMIT_SUPERVISOR_DISPATCH/i)).toBeInTheDocument();
    });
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
