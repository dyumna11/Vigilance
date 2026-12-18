import React from "react";
import type { DistrictGraph, Incident, Resource, Shelter } from "../types";

interface RoadGraphSvgProps {
  graph: DistrictGraph | null;
  incidents: Incident[];
  resources: Resource[];
  shelters: Shelter[];
  selectedVillageId: string | null;
  onSelectVillage: (villageId: string) => void;
}

export const RoadGraphSvg: React.FC<RoadGraphSvgProps> = ({
  graph,
  incidents,
  resources,
  shelters,
  selectedVillageId,
  onSelectVillage,
}) => {
  if (!graph) {
    return (
      <section className="panel" aria-label="District Road Graph">
        <div className="panel-header">
          <h2>District Road Network</h2>
        </div>
        <p className="muted">Loading Rudragiri district graph...</p>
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

  const shelterByVillage = new Map(shelters.map((s) => [s.village_id, s]));
  const heli = resources.find((r) => r.kind === "helicopter");

  return (
    <section className="panel" aria-label="District Road Graph">
      <div className="panel-header">
        <div>
          <h2>{graph.district_name}</h2>
          <p className="panel-subtitle">
            {graph.villages.length} villages • {openRoadsCount} open roads •{" "}
            <span className="text-danger">{blockedRoadsCount} blocked corridors</span>
          </p>
        </div>
        {heli && (
          <div className={`heli-chip ${heli.status === "assigned" ? "heli-assigned" : "heli-ready"}`}>
            Heli ({heli.id}): <strong>{heli.status}</strong> • Window{" "}
            {heli.weather_window_min ?? "?"}m
          </div>
        )}
      </div>

      <div className="graph-legend">
        <span><i className="legend-line open" /> Open road</span>
        <span><i className="legend-line blocked-alt" /> Blocked (alt mode)</span>
        <span><i className="legend-line blocked-none" /> Blocked (no alt)</span>
        <span><i className="legend-dot critical" /> Critical / Escalated</span>
        <span><i className="legend-dot shelter-warn" /> Low-supply shelter</span>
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
                    {road.id}: {road.from_village} → {road.to_village} ({road.status}
                    {isBlocked ? `, alt=${road.alt_mode}` : ""})
                  </title>
                </line>
                {isBlocked && (
                  <g transform={`translate(${midX}, ${midY})`}>
                    <rect x="-12" y="-8" width="24" height="16" rx="4" className="road-badge-bg" />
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
            const hasCritical = vIncidents.some((i) => i.severity === "CRITICAL");
            const hasPending = vIncidents.some(
              (i) => i.status === "pending_approval" || i.status === "human_review"
            );
            const shelter = shelterByVillage.get(v.id);
            const shelterWarn = Boolean(shelter?.forecast?.needs_resupply);
            const isSelected = selectedVillageId === v.id;

            let nodeClass = "village-node";
            if (hasCritical) nodeClass += " critical";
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
                aria-label={`Village ${v.name} (${vIncidents.length} incidents)`}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") onSelectVillage(v.id);
                }}
              >
                {hasPending && <circle r="19" className="village-halo" />}
                <circle r="12" className={nodeClass} />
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
                {shelterWarn && (
                  <circle cx="11" cy="-11" r="5" className="shelter-warn-dot">
                    <title>{shelter?.name}: low supply warning</title>
                  </circle>
                )}
                <text y="24" textAnchor="middle" className="village-label">
                  {v.name}
                </text>
                <text y="34" textAnchor="middle" className="village-elev">
                  {v.elevation_m}m
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </section>
  );
};
