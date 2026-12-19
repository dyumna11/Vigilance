import React, { useState } from "react";
import type { AuditEntry, DistrictGraph, Incident, Resource, Shelter } from "../types";
import { forecast_supply } from "../utils/supplyForecast";

interface SheltersResourcesPageProps {
  shelters: Shelter[];
  resources: Resource[];
  incidents: Incident[];
  auditEntries: AuditEntry[];
  graph: DistrictGraph | null;
  isLoading: boolean;
  onInspectIncident: (incident: Incident) => void;
}

const WARNING_HORIZON_HOURS = 3;

function formatKind(kind: string): string {
  return (kind || "unknown").replace(/_/g, " ");
}

function estimateTravelTime(
  resource: Resource,
  graph: DistrictGraph | null,
  incidentById: Map<string, Incident>
): string {
  if (resource.current_assignment) {
    const inc = incidentById.get(resource.current_assignment);
    if (inc?.estimated_flight_time_min != null && resource.kind === "helicopter") {
      return `${inc.estimated_flight_time_min} min flight`;
    }
  }
  if (!graph) {
    return resource.cruise_speed_kmh ? `${resource.cruise_speed_kmh} km/h cruise` : "—";
  }
  const connected = graph.roads.filter(
    (rd) => rd.from === resource.village_id || rd.to === resource.village_id
  );
  const openTimes = connected
    .filter((rd) => rd.status === "open")
    .map((rd) => rd.travel_time_min);
  if (openTimes.length > 0) {
    const minT = Math.min(...openTimes);
    return `~${minT} min (nearest open leg)`;
  }
  if (resource.cruise_speed_kmh) {
    return `${resource.cruise_speed_kmh} km/h air cruise`;
  }
  return connected.length > 0 ? "Corridor blocked" : "—";
}

function formatConstraints(resource: Resource): string {
  const parts: string[] = [`Cap ${resource.capacity}`];
  if (resource.weather_window_min != null) {
    parts.push(`${resource.weather_window_min}m weather window`);
  }
  if (resource.cruise_speed_kmh != null) {
    parts.push(`${resource.cruise_speed_kmh} km/h`);
  }
  if (resource.requires_supervisor_approval) {
    parts.push("Supervisor approval req.");
  }
  return parts.join(" • ");
}

export const SheltersResourcesPage: React.FC<SheltersResourcesPageProps> = ({
  shelters,
  resources,
  incidents,
  auditEntries,
  graph,
  isLoading,
  onInspectIncident,
}) => {
  const [availabilityFilter, setAvailabilityFilter] = useState<string>("all");
  const [kindFilter, setKindFilter] = useState<string>("all");

  const incidentById = new Map(incidents.map((inc) => [inc.id, inc]));
  const resourceKinds = Array.from(new Set(resources.map((r) => r.kind))).sort();

  const filteredResources = resources.filter((res) => {
    const isAvail = res.status === "available";
    const isAssigned = res.status === "assigned";
    if (availabilityFilter === "available" && !isAvail) return false;
    if (availabilityFilter === "assigned" && !isAssigned) return false;
    if (availabilityFilter === "unavailable" && (isAvail || isAssigned)) return false;
    if (kindFilter !== "all" && res.kind !== kindFilter) return false;
    return true;
  });

  const assignedResources = resources.filter((r) => r.status === "assigned");
  const availableResources = resources.filter((r) => r.status === "available");
  const unassignedIncidents = incidents.filter((inc) => inc.status !== "assigned");

  // Helicopter conflict data from live state + seeded conflict incidents
  const heli = resources.find((r) => r.kind === "helicopter");
  const heliWindow = heli?.weather_window_min ?? 35;
  const conflictPrimary =
    incidents.find((i) => i.id === "INC-MSG-001") ??
    incidents.find((i) => i.needs_helicopter && i.status !== "human_review");
  const conflictCompeting =
    incidents.find((i) => i.id === "INC-MSG-002") ??
    incidents.find(
      (i) => i.needs_helicopter && i.id !== conflictPrimary?.id
    );

  const primaryFlightMin = conflictPrimary?.estimated_flight_time_min ?? 20;
  const competingFlightMin = conflictCompeting?.estimated_flight_time_min ?? 22;
  const combinedFlightMin = primaryFlightMin + competingFlightMin;
  const remainingAfterFirst = Math.max(0, heliWindow - primaryFlightMin);

  const competingAuditDenies = conflictCompeting
    ? auditEntries.filter(
        (a) =>
          a.incident_id === conflictCompeting.id &&
          (a.cedar_result === "DENY" || a.cedar_result === "ESCALATED")
      )
    : [];

  return (
    <div className="page-stack">
      {/* A. Shelter Overview */}
      <section className="panel" aria-label="Shelter Overview">
        <div className="panel-header">
          <div>
            <h2>Shelter Overview ({shelters.length})</h2>
            <p className="panel-subtitle">
              District refuge capacity, occupancy, remaining beds, and reserve thresholds
            </p>
          </div>
        </div>

        {isLoading && shelters.length === 0 ? (
          <p className="muted">Loading shelter overview...</p>
        ) : shelters.length === 0 ? (
          <p className="muted">No shelter records available.</p>
        ) : (
          <div className="shelter-overview-grid">
            {shelters.map((shelter) => {
              const forecast = shelter.forecast ?? forecast_supply(shelter);
              const occupiedBeds = Math.max(0, shelter.beds_total - shelter.beds_free);
              const occupancyPct =
                shelter.beds_total > 0
                  ? Math.round((occupiedBeds / shelter.beds_total) * 100)
                  : 0;

              return (
                <article
                  key={shelter.id}
                  className={`shelter-card alert-${forecast.alert_level}`}
                  data-testid={`shelter-card-${shelter.id}`}
                >
                  <div className="shelter-top">
                    <div>
                      <strong>{shelter.name}</strong>{" "}
                      <span className="mono muted">({shelter.id})</span>
                      <div className="muted-sm">
                        {shelter.village} ({shelter.village_id})
                      </div>
                    </div>
                    <span className={`badge alert-badge-${forecast.alert_level}`}>
                      {shelter.status} • {forecast.alert_level.toUpperCase()}
                    </span>
                  </div>

                  {forecast.needs_resupply && (
                    <div className="shelter-warning-banner" role="alert">
                      Low supply warning: <strong>{forecast.limiting_category}</strong> reaches
                      minimum reserve in <strong>{forecast.min_hours_to_reserve}h</strong>.
                    </div>
                  )}

                  <div className="capacity-block">
                    <div className="capacity-labels">
                      <span>
                        Occupancy: <strong>{occupiedBeds}</strong> / {shelter.beds_total} beds (
                        {occupancyPct}%)
                      </span>
                      <span
                        className={
                          shelter.beds_free <= shelter.minimum_reserve.beds + 10
                            ? "text-amber"
                            : "text-ok"
                        }
                      >
                        Remaining: <strong>{shelter.beds_free}</strong> free (min reserve{" "}
                        {shelter.minimum_reserve.beds})
                      </span>
                    </div>
                    <div className="capacity-bar" aria-hidden="true">
                      <div
                        className={`capacity-fill ${forecast.alert_level}`}
                        style={{ width: `${Math.min(100, occupancyPct)}%` }}
                      />
                    </div>
                  </div>

                  <div className="supply-metrics">
                    <div className="metric-box">
                      <span className="metric-name">Beds Free</span>
                      <span className="metric-val">
                        {shelter.beds_free} <small>/ min {shelter.minimum_reserve.beds}</small>
                      </span>
                    </div>
                    <div className="metric-box">
                      <span className="metric-name">Heating Fuel</span>
                      <span className="metric-val">
                        {shelter.fuel_liters} L{" "}
                        <small>/ min {shelter.minimum_reserve.fuel_liters}</small>
                      </span>
                    </div>
                    <div className="metric-box">
                      <span className="metric-name">Food Rations</span>
                      <span className="metric-val">
                        {shelter.food_rations}{" "}
                        <small>/ min {shelter.minimum_reserve.food_rations}</small>
                      </span>
                    </div>
                    <div className="metric-box">
                      <span className="metric-name">Medical Kits</span>
                      <span className="metric-val">
                        {shelter.medical_kits}{" "}
                        <small>/ min {shelter.minimum_reserve.medical_kits}</small>
                      </span>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {/* B. Dispatchable Resources */}
      <section className="panel" aria-label="Dispatchable Resources">
        <div className="panel-header">
          <div>
            <h2>Dispatchable Resources ({filteredResources.length} of {resources.length})</h2>
            <p className="panel-subtitle">
              {availableResources.length} available • {assignedResources.length} assigned •{" "}
              {resources.length - availableResources.length - assignedResources.length} unavailable
            </p>
          </div>
          <div className="filter-row">
            <select
              aria-label="Filter resources by availability"
              value={availabilityFilter}
              onChange={(e) => setAvailabilityFilter(e.target.value)}
              className="select-sm"
            >
              <option value="all">All statuses ({resources.length})</option>
              <option value="available">Available ({availableResources.length})</option>
              <option value="assigned">Assigned ({assignedResources.length})</option>
              <option value="unavailable">
                Unavailable ({resources.length - availableResources.length - assignedResources.length})
              </option>
            </select>
            <select
              aria-label="Filter resources by type"
              value={kindFilter}
              onChange={(e) => setKindFilter(e.target.value)}
              className="select-sm"
            >
              <option value="all">All resource types</option>
              {resourceKinds.map((k) => (
                <option key={k} value={k}>
                  {formatKind(k)}
                </option>
              ))}
            </select>
          </div>
        </div>

        {isLoading && resources.length === 0 ? (
          <p className="muted">Loading dispatchable resources...</p>
        ) : filteredResources.length === 0 ? (
          <p className="muted">No resources match the selected status or type filter.</p>
        ) : (
          <div className="resource-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Resource ID</th>
                  <th>Name & Type</th>
                  <th>Location</th>
                  <th>Status</th>
                  <th>Assigned Incident</th>
                  <th>Operational Constraints</th>
                  <th>Est. Travel / Response</th>
                </tr>
              </thead>
              <tbody>
                {filteredResources.map((res) => {
                  const assignedInc = res.current_assignment
                    ? incidentById.get(res.current_assignment)
                    : undefined;
                  return (
                    <tr key={res.id}>
                      <td className="mono">{res.id}</td>
                      <td>
                        <div>{res.name}</div>
                        <small className="muted">{formatKind(res.kind)}</small>
                      </td>
                      <td>
                        {res.location}{" "}
                        <span className="muted-sm">({res.village_id})</span>
                      </td>
                      <td>
                        <span className={`status-tag status-${res.status}`}>{res.status}</span>
                      </td>
                      <td className="mono-sm">
                        {res.current_assignment ? (
                          assignedInc ? (
                            <button
                              type="button"
                              className="btn btn-link btn-xs"
                              onClick={() => onInspectIncident(assignedInc)}
                            >
                              {res.current_assignment} ({assignedInc.village})
                            </button>
                          ) : (
                            res.current_assignment
                          )
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="mono-sm">{formatConstraints(res)}</td>
                      <td className="mono-sm">
                        {estimateTravelTime(res, graph, incidentById)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* C. Resource Coordination & Helicopter Conflict */}
      <section className="panel" aria-label="Resource Coordination">
        <div className="panel-header">
          <div>
            <h2>Resource Coordination & Helicopter Weather-Window Conflict</h2>
            <p className="panel-subtitle">
              Live assignment mapping, unassigned incident blockers, and Cedar conflict resolution
            </p>
          </div>
        </div>

        <div className="conflict-card" aria-label="Helicopter Conflict Analysis">
          <div className="conflict-header">
            <h3>
              Single Helicopter Conflict — {heli?.id ?? "RES-HEL-01"} (
              {heli?.name ?? "Garuda-1 Rescue Helicopter"})
            </h3>
            <span className={`status-tag status-${heli?.status ?? "available"}`}>
              Heli status: {heli?.status ?? "available"}
            </span>
          </div>

          <div className="conflict-metrics">
            <div className="conflict-stat">
              <span className="metric-name">Weather Window</span>
              <strong>{heliWindow} min</strong>
            </div>
            <div className="conflict-stat">
              <span className="metric-name">
                1st Critical Request ({conflictPrimary?.id ?? "INC-MSG-001"})
              </span>
              <strong>
                {primaryFlightMin} min ({conflictPrimary?.village ?? "Surya Top"})
              </strong>
            </div>
            <div className="conflict-stat">
              <span className="metric-name">
                Competing Request ({conflictCompeting?.id ?? "INC-MSG-002"})
              </span>
              <strong>
                {competingFlightMin} min ({conflictCompeting?.village ?? "Meghdoot Valley"})
              </strong>
            </div>
            <div className="conflict-stat">
              <span className="metric-name">Combined / Remaining Window</span>
              <strong className="text-danger">
                {combinedFlightMin} min total ({remainingAfterFirst} min left after #1)
              </strong>
            </div>
          </div>

          <p className="conflict-explanation">
            <strong>Why both cannot be completed:</strong> Only one helicopter serves the district
            within a <strong>{heliWindow}-minute</strong> closing weather window. Allocating{" "}
            <strong>{primaryFlightMin} min</strong> to {conflictPrimary?.village ?? "Surya Top"} (
            {conflictPrimary?.id ?? "INC-MSG-001"}) leaves only{" "}
            <strong>{remainingAfterFirst} min</strong> remaining, which is shorter than the{" "}
            <strong>{competingFlightMin} min</strong> flight required for{" "}
            {conflictCompeting?.village ?? "Meghdoot Valley"} (
            {conflictCompeting?.id ?? "INC-MSG-002"}); combined demand is{" "}
            <strong>{combinedFlightMin} min</strong>.
          </p>

          <div className="conflict-cedar-box">
            <strong>Cedar Denial & Escalation Reason:</strong>{" "}
            {conflictCompeting?.blocked_attempts && conflictCompeting.blocked_attempts.length > 0 ? (
              <ul className="conflict-trail-list">
                {conflictCompeting.blocked_attempts.map((b) => (
                  <li key={`conflict-${b.attempt}`}>
                    Attempt {b.attempt} (<code>{b.policy_id}</code>): {b.reason}
                  </li>
                ))}
              </ul>
            ) : competingAuditDenies.length > 0 ? (
              <ul className="conflict-trail-list">
                {competingAuditDenies.map((a) => (
                  <li key={a.id}>
                    <code>{a.policy_id ?? a.cedar_result}</code>: {a.reason}
                  </li>
                ))}
              </ul>
            ) : (
              <span>
                Run <strong>Simulate Surge (REPLAY)</strong> to inspect live Cedar{" "}
                <code>HELI_CRITICAL_AND_WEATHER_WINDOW</code> and{" "}
                <code>NO_BLOCKED_ROAD_DISPATCH</code> audit events for <code>INC-MSG-002</code>.
              </span>
            )}
            {conflictCompeting?.review_reason && (
              <div className="text-danger mono-sm">
                Escalation: {conflictCompeting.review_reason}
              </div>
            )}
          </div>
        </div>

        <div className="coord-grid">
          <div className="coord-box">
            <h3>Assigned Resources → Incidents ({assignedResources.length})</h3>
            {assignedResources.length === 0 ? (
              <p className="muted-sm">No resources currently assigned.</p>
            ) : (
              <ul className="coord-list">
                {assignedResources.map((r) => {
                  const inc = r.current_assignment
                    ? incidentById.get(r.current_assignment)
                    : undefined;
                  return (
                    <li key={r.id}>
                      <span className="mono-sm">{r.id}</span> ({r.name}) →{" "}
                      <strong>{r.current_assignment}</strong>
                      {inc ? ` • ${inc.village} [${inc.severity}]` : ""}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>

          <div className="coord-box">
            <h3>Available Resources ({availableResources.length})</h3>
            {availableResources.length === 0 ? (
              <p className="muted-sm">All resources are currently assigned or unavailable.</p>
            ) : (
              <ul className="coord-list">
                {availableResources.map((r) => (
                  <li key={r.id}>
                    <span className="mono-sm">{r.id}</span> — {r.name} ({r.location})
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="coord-box">
            <h3>Unassigned Incidents & Blockers ({unassignedIncidents.length})</h3>
            {unassignedIncidents.length === 0 ? (
              <p className="muted-sm">
                {incidents.length === 0
                  ? "No active incidents yet."
                  : "All active incidents are currently assigned."}
              </p>
            ) : (
              <ul className="coord-list">
                {unassignedIncidents.slice(0, 12).map((inc) => {
                  const lastBlock = inc.blocked_attempts?.[inc.blocked_attempts.length - 1];
                  return (
                    <li key={inc.id}>
                      <button
                        type="button"
                        className="btn btn-link btn-xs"
                        onClick={() => onInspectIncident(inc)}
                      >
                        {inc.id}
                      </button>{" "}
                      ({inc.village}, <span className="mono-sm">{inc.status}</span>):{" "}
                      {inc.status === "pending_approval"
                        ? `Awaiting supervisor sign-off for ${inc.assigned_resource}`
                        : inc.review_reason ??
                          lastBlock?.reason ??
                          "Pending dispatch evaluation"}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </div>
      </section>

      {/* D. Supply Forecast */}
      <section className="panel" aria-label="Supply Forecast">
        <div className="panel-header">
          <div>
            <h2>Shelter Supply Forecast (Deterministic Runway)</h2>
            <p className="panel-subtitle">
              Stock vs. hourly usage rate and minimum reserve buffers ({WARNING_HORIZON_HOURS}h
              warning horizon)
            </p>
          </div>
        </div>

        <div className="forecast-grid">
          {shelters.map((shelter) => {
            const forecast = shelter.forecast ?? forecast_supply(shelter);
            return (
              <div
                key={`forecast-${shelter.id}`}
                className={`shelter-card alert-${forecast.alert_level}`}
              >
                <div className="shelter-top">
                  <div>
                    <strong>{shelter.name}</strong>{" "}
                    <span className="mono-sm muted">({shelter.id})</span>
                    <div className="muted-sm">
                      Limiting category:{" "}
                      <strong>{forecast.limiting_category ?? "none"}</strong> • Min runway:{" "}
                      <strong>{forecast.min_hours_to_reserve}h</strong>
                    </div>
                  </div>
                  <span className={`badge alert-badge-${forecast.alert_level}`}>
                    {forecast.needs_resupply ? "RESUPPLY NEEDED" : "ADEQUATE"}
                  </span>
                </div>

                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Supply</th>
                      <th>Available</th>
                      <th>Min Reserve</th>
                      <th>Est. Demand</th>
                      <th>Runway to Reserve</th>
                      <th>Resupply Req. ({WARNING_HORIZON_HOURS}h buffer)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(forecast.categories).map(([cat, stats]) => {
                      const targetForHorizon =
                        stats.minimum_reserve +
                        Math.ceil(stats.usage_rate_per_hour * WARNING_HORIZON_HOURS);
                      const resupplyNeeded = Math.max(0, targetForHorizon - stats.current);
                      return (
                        <tr key={`${shelter.id}-${cat}`}>
                          <td>{formatKind(cat)}</td>
                          <td className="mono-sm">{stats.current}</td>
                          <td className="mono-sm">{stats.minimum_reserve}</td>
                          <td className="mono-sm">{stats.usage_rate_per_hour}/hr</td>
                          <td
                            className={`mono-sm ${
                              stats.status === "breached"
                                ? "text-danger"
                                : stats.status === "warning"
                                  ? "text-amber"
                                  : "text-ok"
                            }`}
                          >
                            {stats.hours_to_reserve}h ({stats.status})
                          </td>
                          <td className="mono-sm">
                            {resupplyNeeded > 0 ? `+${resupplyNeeded}` : "0 (buffered)"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
};
