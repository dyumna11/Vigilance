import React from "react";
import type { DistrictGraph, Incident, Resource, Shelter } from "../types";

interface RoadGraphSvgProps {
  graph: DistrictGraph | null;
  incidents: Incident[];
  resources: Resource[];
  shelters: Shelter[];
  selectedVillageId: string | null;
  isLoading?: boolean;
  onSelectVillage: (villageId: string) => void;
  onInspectIncident?: (incident: Incident) => void;
}

const SEVERITY_ORDER: Record<string, number> = {
  CRITICAL: 0,
  HIGH: 1,
  MEDIUM: 2,
  LOW: 3,
};

export const RoadGraphSvg: React.FC<RoadGraphSvgProps> = ({
  graph,
  incidents,
  resources,
  shelters,
  selectedVillageId,
  isLoading = false,
  onSelectVillage,
  onInspectIncident,
}) => {
  if (!graph) {
    return (
      <section className="panel" aria-label="District Road Graph">
        <div className="panel-header">
          <h2>Disaster Response Map — Rudragiri Hill District</h2>
        </div>
        <p className="muted">
          {isLoading ? "Loading Rudragiri district graph..." : "District map data unavailable."}
        </p>
      </section>
    );
  }

  const villageById = new Map(graph.villages.map((v) => [v.id, v]));
  const openRoadsCount = graph.roads.filter((r) => r.status === "open").length;
  const blockedRoadsCount = graph.roads.filter((r) => r.status === "blocked").length;

  const incidentsByVillage = new Map<string, Incident[]>();
  for (const inc of incidents) {
    const arr = incidentsByVillage.get(inc.village_id) ?? [];
    arr.push(inc);
    incidentsByVillage.set(inc.village_id, arr);
  }

  const resourcesByVillage = new Map<string, Resource[]>();
  for (const res of resources) {
    const arr = resourcesByVillage.get(res.village_id) ?? [];
    arr.push(res);
    resourcesByVillage.set(res.village_id, arr);
  }

  const shelterByVillage = new Map(shelters.map((s) => [s.village_id, s]));
  const heli = resources.find((r) => r.kind === "helicopter");

  const selectedVillage = selectedVillageId
    ? villageById.get(selectedVillageId) ?? null
    : null;
  const selectedVillageIncidents = selectedVillage
    ? [...(incidentsByVillage.get(selectedVillage.id) ?? [])].sort(
        (a, b) => (SEVERITY_ORDER[a.severity] ?? 9) - (SEVERITY_ORDER[b.severity] ?? 9)
      )
    : [];
  const selectedVillageResources = selectedVillage
    ? resourcesByVillage.get(selectedVillage.id) ?? []
    : [];
  const selectedVillageShelter = selectedVillage
    ? shelterByVillage.get(selectedVillage.id) ?? null
    : null;
  const selectedVillageRoads = selectedVillage
    ? graph.roads.filter(
        (r) => r.from === selectedVillage.id || r.to === selectedVillage.id
      )
    : [];

  return (
    <section className="panel map-panel" aria-label="District Road Graph">
      <div className="panel-header">
        <div>
          <h2>Disaster Response Map — {graph.district_name}</h2>
          <p className="panel-subtitle">
            {graph.villages.length} villages •{" "}
            <span className="text-ok">{openRoadsCount} open roads</span> •{" "}
            <span className="text-danger">{blockedRoadsCount} blocked corridors</span> •{" "}
            {shelters.length} shelters
          </p>
        </div>
        {heli && (
          <div className={`heli-chip ${heli.status === "assigned" ? "heli-assigned" : "heli-ready"}`}>
            Heli ({heli.id}): <strong>{heli.status}</strong> • Window{" "}
            {heli.weather_window_min ?? "?"}m
          </div>
        )}
      </div>

      <div className="graph-legend" aria-label="Map Legend">
        <span><i className="legend-line open" /> Open road</span>
        <span><i className="legend-line blocked" /> Blocked road (BLK / ALT)</span>
        <span><i className="legend-dot critical" /> Critical incident</span>
        <span><i className="legend-dot high" /> High/Med incident</span>
        <span><i className="legend-square shelter" /> Shelter (amber = low supply)</span>
        <span><i className="legend-square resource" /> Available resources</span>
      </div>

      <div className="svg-wrap">
        <svg
          viewBox="80 20 610 490"
          className="road-svg"
          role="img"
          aria-label="Rudragiri Hill District SVG Road Graph"
        >
          {graph.roads.map((road) => {
            const fromV = villageById.get(road.from);
            const toV = villageById.get(road.to);
            if (!fromV || !toV) return null;

            const isBlocked = road.status === "blocked";
            const hasAlt = road.alt_mode && road.alt_mode !== "none";
            const strokeClass = isBlocked
              ? hasAlt
                ? "road-edge blocked-alt"
                : "road-edge blocked-none"
              : "road-edge open";
            const midX = (fromV.x + toV.x) / 2;
            const midY = (fromV.y + toV.y) / 2;

            return (
              <g key={road.id}>
                <line
                  x1={fromV.x}
                  y1={fromV.y}
                  x2={toV.x}
                  y2={toV.y}
                  className={strokeClass}
                >
                  <title>
                    {road.id}: {road.from_village} → {road.to_village} ({road.status}, {road.distance_km}km / {road.travel_time_min}m
                    {isBlocked ? `, alt=${road.alt_mode}` : ""})
                  </title>
                </line>
                {isBlocked && (
                  <g transform={`translate(${midX}, ${midY})`}>
                    <rect x="-13" y="-8" width="26" height="16" rx="4" className="road-badge-bg" />
                    <text textAnchor="middle" dy="3.5" className="road-badge-text">
                      {hasAlt ? "ALT" : "BLK"}
                    </text>
                  </g>
                )}
              </g>
            );
          })}

          {graph.villages.map((v) => {
            const vIncidents = incidentsByVillage.get(v.id) ?? [];
            const vResources = resourcesByVillage.get(v.id) ?? [];
            const availableResources = vResources.filter((r) => r.status === "available");
            const topSeverity = vIncidents.reduce<string | null>((best, cur) => {
              if (!best) return cur.severity;
              return (SEVERITY_ORDER[cur.severity] ?? 9) < (SEVERITY_ORDER[best] ?? 9)
                ? cur.severity
                : best;
            }, null);

            const hasPending = vIncidents.some(
              (i) => i.status === "pending_approval" || i.status === "human_review"
            );
            const shelter = shelterByVillage.get(v.id);
            const shelterWarn = Boolean(shelter?.forecast?.needs_resupply);
            const isSelected = selectedVillageId === v.id;

            let nodeClass = "village-node";
            if (topSeverity === "CRITICAL") nodeClass += " critical";
            else if (topSeverity === "HIGH") nodeClass += " high";
            else if (vIncidents.length > 0) nodeClass += " active";
            if (isSelected) nodeClass += " selected";

            return (
              <g
                key={v.id}
                transform={`translate(${v.x}, ${v.y})`}
                className="village-group"
                onClick={() => onSelectVillage(v.id)}
                role="button"
                tabIndex={0}
                aria-label={`Village ${v.name} (${vIncidents.length} incidents, ${availableResources.length} available resources)`}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    onSelectVillage(v.id);
                  }
                }}
              >
                {hasPending && <circle r="20" className="village-halo" />}
                <circle r="13" className={nodeClass} />

                {v.has_helipad && (
                  <text textAnchor="middle" dy="3.5" className="village-icon">
                    H
                  </text>
                )}
                {!v.has_helipad && vIncidents.length > 0 && (
                  <text textAnchor="middle" dy="3.5" className="village-icon">
                    {vIncidents.length}
                  </text>
                )}

                {vIncidents.length > 0 && topSeverity && (
                  <circle
                    cx="-12"
                    cy="-11"
                    r="5.5"
                    className={`inc-sev-marker sev-marker-${topSeverity.toLowerCase()}`}
                  >
                    <title>
                      {vIncidents.length} incident(s), highest severity: {topSeverity}
                    </title>
                  </circle>
                )}

                {(v.has_shelter || shelter) && (
                  <g transform="translate(10, -16)">
                    <rect
                      width="11"
                      height="11"
                      rx="2"
                      className={shelterWarn ? "shelter-marker warn" : "shelter-marker ok"}
                    />
                    <text x="5.5" y="8.2" textAnchor="middle" className="marker-mini-text">
                      S
                    </text>
                    <title>
                      {shelter ? `${shelter.name} (${shelter.status})` : "District Shelter"}
                    </title>
                  </g>
                )}

                {availableResources.length > 0 && (
                  <g transform="translate(10, 4)">
                    <rect width="12" height="11" rx="2" className="resource-marker" />
                    <text x="6" y="8.2" textAnchor="middle" className="marker-mini-text">
                      {availableResources.length}
                    </text>
                    <title>
                      {availableResources.length} available resource(s) stationed at {v.name}
                    </title>
                  </g>
                )}

                <text y="26" textAnchor="middle" className="village-label">
                  {v.name}
                </text>
                <text y="36" textAnchor="middle" className="village-elev">
                  {v.elevation_m}m
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {selectedVillage ? (
        <div className="map-inspector" aria-label="Selected Village Details">
          <div className="map-inspector-head">
            <div>
              <strong>
                {selectedVillage.name} ({selectedVillage.id})
              </strong>{" "}
              <span className="muted-sm">
                • Elev {selectedVillage.elevation_m}m • Pop {selectedVillage.population.toLocaleString()}
                {selectedVillage.has_helipad ? " • Helipad" : ""}
              </span>
            </div>
            <button
              type="button"
              className="btn btn-xs"
              onClick={() => onSelectVillage(selectedVillage.id)}
            >
              Close
            </button>
          </div>

          <div className="map-inspector-grid">
            <div>
              <span className="inspector-label">Connected Corridors</span>
              <ul className="inspector-list">
                {selectedVillageRoads.map((rd) => (
                  <li key={rd.id}>
                    <span className={rd.status === "blocked" ? "text-danger" : "text-ok"}>
                      {rd.id}
                    </span>{" "}
                    ({rd.from_village} ↔ {rd.to_village}, {rd.travel_time_min}m):{" "}
                    <strong>{rd.status}</strong>
                    {rd.status === "blocked" ? ` [alt: ${rd.alt_mode}]` : ""}
                  </li>
                ))}
              </ul>
            </div>

            <div>
              <span className="inspector-label">
                Resources ({selectedVillageResources.length}) & Shelter
              </span>
              {selectedVillageShelter && (
                <p className="inspector-note">
                  <strong>{selectedVillageShelter.name}:</strong> {selectedVillageShelter.beds_free}/
                  {selectedVillageShelter.beds_total} beds free ({selectedVillageShelter.status})
                </p>
              )}
              {selectedVillageResources.length === 0 ? (
                <p className="muted-sm">No dispatchable assets stationed at this village.</p>
              ) : (
                <ul className="inspector-list">
                  {selectedVillageResources.map((r) => (
                    <li key={r.id}>
                      <span className="mono-sm">{r.id}</span> — {r.name} (
                      <span className={r.status === "available" ? "text-ok" : "text-amber"}>
                        {r.status}
                      </span>
                      )
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div>
              <span className="inspector-label">
                Incidents Here ({selectedVillageIncidents.length})
              </span>
              {selectedVillageIncidents.length === 0 ? (
                <p className="muted-sm">No active incidents reported at {selectedVillage.name}.</p>
              ) : (
                <ul className="inspector-list">
                  {selectedVillageIncidents.slice(0, 4).map((inc) => (
                    <li key={inc.id} className="inspector-inc-row">
                      <span>
                        <span className={`badge sev-${inc.severity.toLowerCase()}`}>
                          {inc.severity}
                        </span>{" "}
                        <span className="mono-sm">{inc.id}</span> ({inc.status})
                      </span>
                      {onInspectIncident && (
                        <button
                          type="button"
                          className="btn btn-link btn-xs"
                          onClick={() => onInspectIncident(inc)}
                        >
                          Inspect
                        </button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      ) : (
        <p className="muted-sm map-hint">
          Click any village node on the map to inspect connected roads, stationed resources, shelter
          capacity, and local incidents.
        </p>
      )}
    </section>
  );
};
