import React, { useState } from "react";
import type { Incident, ProtocolNote } from "../types";

interface IncidentsPanelProps {
  incidents: Incident[];
  selectedIncident: Incident | null;
  selectedProtocol: ProtocolNote | null;
  selectedVillageId: string | null;
  onClearVillageFilter: () => void;
  onSelectIncident: (incident: Incident) => void;
}

export const IncidentsPanel: React.FC<IncidentsPanelProps> = ({
  incidents,
  selectedIncident,
  selectedProtocol,
  selectedVillageId,
  onClearVillageFilter,
  onSelectIncident,
}) => {
  const [statusFilter, setStatusFilter] = useState<string>("all");

  const filtered = incidents.filter((inc) => {
    if (selectedVillageId && inc.village_id !== selectedVillageId) return false;
    if (statusFilter !== "all" && inc.status !== statusFilter) return false;
    return true;
  });

  return (
    <section className="panel" aria-label="Incidents and Protocol Explanations">
      <div className="panel-header">
        <div>
          <h2>Incidents & Protocol Explanations</h2>
          <p className="panel-subtitle">
            Showing {filtered.length} of {incidents.length} incidents
            {selectedVillageId ? ` in ${selectedVillageId}` : ""}
          </p>
        </div>
        <div className="filter-row">
          {selectedVillageId && (
            <button type="button" className="btn btn-xs" onClick={onClearVillageFilter}>
              Clear Village
            </button>
          )}
          <select
            aria-label="Filter incidents by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="select-sm"
          >
            <option value="all">All statuses</option>
            <option value="pending_approval">Pending Approval</option>
            <option value="human_review">Human Review</option>
            <option value="assigned">Assigned</option>
            <option value="open">Open</option>
          </select>
        </div>
      </div>

      <div className="incidents-split">
        <div className="incident-list" role="list">
          {filtered.length === 0 ? (
            <p className="muted">No incidents match the current filter.</p>
          ) : (
            filtered.map((inc) => {
              const isSelected = selectedIncident?.id === inc.id;
              return (
                <button
                  key={inc.id}
                  type="button"
                  role="listitem"
                  className={`incident-row ${isSelected ? "selected" : ""}`}
                  onClick={() => onSelectIncident(inc)}
                >
                  <div className="incident-row-top">
                    <span className={`badge sev-${inc.severity.toLowerCase()}`}>
                      {inc.severity}
                    </span>
                    <strong className="mono">{inc.id}</strong>
                    <span className="village-pill">{inc.village}</span>
                    <span className={`status-tag status-${inc.status}`}>{inc.status}</span>
                  </div>
                  <div className="incident-row-summary">{inc.summary}</div>
                  <div className="incident-row-meta">
                    <span>Lang: {inc.language}</span>
                    {inc.assigned_resource && <span>Asset: {inc.assigned_resource}</span>}
                    {typeof inc.replan_attempts === "number" && inc.replan_attempts > 1 && (
                      <span>Replans: {inc.replan_attempts}</span>
                    )}
                  </div>
                </button>
              );
            })
          )}
        </div>

        <aside className="protocol-detail" aria-label="Selected Incident Protocol Explanation">
          {selectedIncident ? (
            <>
              <div className="detail-header">
                <h3>{selectedIncident.id}</h3>
                <span className={`badge sev-${selectedIncident.severity.toLowerCase()}`}>
                  {selectedIncident.severity}
                </span>
              </div>
              <p className="detail-village">
                {selectedIncident.village} ({selectedIncident.village_id}) •{" "}
                {selectedIncident.people_affected} affected
              </p>

              <div className="distress-box">
                <span className="distress-label">
                  Original Distress Message ({selectedIncident.language})
                </span>
                <p>{selectedIncident.source_message}</p>
              </div>

              <div className="decision-basis-box">
                <strong>
                  {selectedIncident.decision_basis ??
                    `Decision based on: ${selectedProtocol?.title ?? selectedIncident.protocol_topic}`}
                </strong>
                {selectedProtocol && (
                  <>
                    <p className="protocol-text">{selectedProtocol.text ?? "No matching protocol note."}</p>
                    <p className="protocol-disclaimer">{selectedProtocol.disclaimer}</p>
                  </>
                )}
              </div>

              {selectedIncident.blocked_attempts && selectedIncident.blocked_attempts.length > 0 && (
                <div className="blocked-trail">
                  <h4>Cedar Guard & Replan Trail</h4>
                  <ul>
                    {selectedIncident.blocked_attempts.map((b) => (
                      <li key={`${selectedIncident.id}-attempt-${b.attempt}`}>
                        <strong>Attempt {b.attempt}</strong> ({b.action}{" "}
                        {b.resource_id ?? "none"}
                        {b.road_id ? ` via ${b.road_id}` : ""}):{" "}
                        <code>{b.policy_id}</code> — {b.reason}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          ) : (
            <p className="muted">Select an incident to inspect its distress text, Cedar replan trail, and protocol explanation.</p>
          )}
        </aside>
      </div>
    </section>
  );
};
