import React, { useMemo, useState } from "react";
import type { AuditEntry, Incident, ProtocolNote } from "../types";

interface IncidentsPanelProps {
  incidents: Incident[];
  auditEntries: AuditEntry[];
  selectedIncident: Incident | null;
  selectedProtocol: ProtocolNote | null;
  selectedVillageId: string | null;
  isLoading?: boolean;
  onClearVillageFilter: () => void;
  onSelectIncident: (incident: Incident) => void;
}

function formatLanguage(lang: string): string {
  const norm = (lang || "").toLowerCase();
  if (norm === "en") return "English";
  if (norm === "hi") return "Hindi";
  if (norm === "hinglish") return "Hinglish";
  return lang || "Unknown";
}

function formatCondition(etype: string): string {
  const clean = (etype || "unknown").replace(/_/g, " ");
  return clean.charAt(0).toUpperCase() + clean.slice(1);
}

function formatStatus(status: string): string {
  const clean = (status || "open").replace(/_/g, " ");
  return clean.charAt(0).toUpperCase() + clean.slice(1);
}

function explainProtocolApplicability(
  incident: Incident,
  protocol: ProtocolNote | null
): string {
  if (incident.decision_basis) {
    return `${incident.decision_basis} (matched topic "${incident.protocol_topic}" for ${formatCondition(incident.emergency_type)} at ${incident.severity} severity).`;
  }
  if (protocol?.found && protocol.title) {
    return `Matched project protocol "${protocol.title}" via topic "${incident.protocol_topic}" for ${formatCondition(incident.emergency_type)}.`;
  }
  return `Matched topic "${incident.protocol_topic}" for ${formatCondition(incident.emergency_type)}.`;
}

export const IncidentsPanel: React.FC<IncidentsPanelProps> = ({
  incidents,
  auditEntries,
  selectedIncident,
  selectedProtocol,
  selectedVillageId,
  isLoading = false,
  onClearVillageFilter,
  onSelectIncident,
}) => {
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [villageFilter, setVillageFilter] = useState<string>("ALL");
  const [conditionFilter, setConditionFilter] = useState<string>("ALL");
  const [severityFilter, setSeverityFilter] = useState<string>("ALL");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});

  const uniqueVillages = useMemo(() => {
    const names = new Set<string>();
    for (const inc of incidents) {
      if (inc.village) names.add(inc.village);
    }
    return Array.from(names).sort((a, b) => a.localeCompare(b));
  }, [incidents]);

  const uniqueConditions = useMemo(() => {
    const conditions = new Set<string>();
    for (const inc of incidents) {
      if (inc.emergency_type) conditions.add(inc.emergency_type);
    }
    return Array.from(conditions).sort((a, b) => a.localeCompare(b));
  }, [incidents]);

  const normalizedQuery = searchQuery.trim().toLowerCase();

  const filtered = incidents.filter((inc) => {
    if (selectedVillageId && inc.village_id !== selectedVillageId) return false;
    if (villageFilter !== "ALL" && inc.village !== villageFilter) return false;
    if (conditionFilter !== "ALL" && inc.emergency_type !== conditionFilter) return false;
    if (severityFilter !== "ALL" && inc.severity !== severityFilter) return false;
    if (statusFilter !== "all" && inc.status !== statusFilter) return false;
    if (normalizedQuery) {
      const haystack = [
        inc.id,
        inc.village,
        inc.village_id,
        inc.emergency_type,
        formatCondition(inc.emergency_type),
        inc.source_message,
        inc.english_translation ?? "",
        inc.summary,
        inc.assigned_resource ?? "",
        inc.language,
        inc.session_id ?? "",
      ]
        .join(" ")
        .toLowerCase();
      if (!haystack.includes(normalizedQuery)) return false;
    }
    return true;
  });

  const hasActiveFilters =
    Boolean(normalizedQuery) ||
    villageFilter !== "ALL" ||
    conditionFilter !== "ALL" ||
    severityFilter !== "ALL" ||
    statusFilter !== "all" ||
    Boolean(selectedVillageId);

  const resetFilters = () => {
    setSearchQuery("");
    setVillageFilter("ALL");
    setConditionFilter("ALL");
    setSeverityFilter("ALL");
    setStatusFilter("all");
    if (selectedVillageId) onClearVillageFilter();
  };

  const toggleExpanded = (id: string) => {
    setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const selectedIncidentAudits = selectedIncident
    ? auditEntries.filter((a) => a.incident_id === selectedIncident.id)
    : [];

  return (
    <section className="panel" aria-label="Incidents and Protocol Explanations">
      <div className="panel-header incidents-header">
        <div>
          <h2>Incident Queue & Protocol Explanations</h2>
          <p className="panel-subtitle" data-testid="incident-count-summary">
            Showing {filtered.length} of {incidents.length} incidents
            {selectedVillageId ? ` (village ${selectedVillageId})` : ""}
          </p>
        </div>

        <div className="filter-bar" aria-label="Incident Filters">
          <input
            type="search"
            aria-label="Search incidents"
            placeholder="Search ID, village, condition, message..."
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            className="input-sm"
          />

          <select
            aria-label="Filter by Village"
            value={villageFilter}
            onChange={(e) => setVillageFilter(e.target.value)}
            className="select-sm"
          >
            <option value="ALL">Show All Villages</option>
            {uniqueVillages.map((villageName) => (
              <option key={villageName} value={villageName}>
                {villageName}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by Condition"
            value={conditionFilter}
            onChange={(e) => setConditionFilter(e.target.value)}
            className="select-sm"
          >
            <option value="ALL">All Conditions</option>
            {uniqueConditions.map((cond) => (
              <option key={cond} value={cond}>
                {formatCondition(cond)}
              </option>
            ))}
          </select>

          <select
            aria-label="Filter by Severity"
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
            className="select-sm"
          >
            <option value="ALL">All Severities</option>
            <option value="CRITICAL">Critical</option>
            <option value="HIGH">High</option>
            <option value="MEDIUM">Medium</option>
            <option value="LOW">Low</option>
          </select>

          <select
            aria-label="Filter incidents by status"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="select-sm"
          >
            <option value="all">All Statuses</option>
            <option value="pending_approval">Pending Approval</option>
            <option value="human_review">Human Review</option>
            <option value="assigned">Assigned</option>
            <option value="open">Open</option>
          </select>

          {hasActiveFilters && (
            <button type="button" className="btn btn-xs" onClick={resetFilters}>
              Reset Filters
            </button>
          )}
        </div>
      </div>

      <div className="incidents-split">
        <div className="incident-queue-wrap" role="region" aria-label="Incident Queue">
          {isLoading && incidents.length === 0 ? (
            <p className="muted queue-empty-state">Loading incidents from backend...</p>
          ) : incidents.length === 0 ? (
            <p className="muted queue-empty-state">
              No incidents recorded yet. Run <strong>Simulate Surge (REPLAY)</strong> from the
              header to process the 50 synthetic distress messages.
            </p>
          ) : filtered.length === 0 ? (
            <div className="queue-empty-state">
              <p className="muted">No incidents match the current search and dropdown filters.</p>
              <button type="button" className="btn btn-xs" onClick={resetFilters}>
                Clear Filters
              </button>
            </div>
          ) : (
            <table className="data-table incident-queue-table">
              <thead>
                <tr>
                  <th>Incident ID</th>
                  <th>Village</th>
                  <th>Condition</th>
                  <th>Severity</th>
                  <th>People</th>
                  <th>Status</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((inc) => {
                  const isSelected = selectedIncident?.id === inc.id;
                  const isExpanded = Boolean(expandedIds[inc.id]);
                  return (
                    <React.Fragment key={inc.id}>
                      <tr
                        className={`incident-table-row ${isSelected ? "selected" : ""}`}
                        onClick={() => onSelectIncident(inc)}
                        tabIndex={0}
                        aria-selected={isSelected}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            onSelectIncident(inc);
                          }
                        }}
                      >
                        <td>
                          <strong className="mono incident-id-cell">{inc.id}</strong>
                          <div className="muted-sm">{formatLanguage(inc.language)}</div>
                        </td>
                        <td>
                          <div>{inc.village}</div>
                          <small className="muted-sm">{inc.village_id}</small>
                        </td>
                        <td>
                          <div>{formatCondition(inc.emergency_type)}</div>
                          {inc.assigned_resource && (
                            <small className="mono-sm text-ok">{inc.assigned_resource}</small>
                          )}
                        </td>
                        <td>
                          <span className={`badge sev-${inc.severity.toLowerCase()}`}>
                            {inc.severity}
                          </span>
                        </td>
                        <td className="mono-sm">{inc.people_affected}</td>
                        <td>
                          <span className={`status-tag status-${inc.status}`}>
                            {formatStatus(inc.status)}
                          </span>
                        </td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-link btn-xs"
                            aria-expanded={isExpanded}
                            onClick={(e) => {
                              e.stopPropagation();
                              onSelectIncident(inc);
                              toggleExpanded(inc.id);
                            }}
                          >
                            {isExpanded ? "Hide Details" : "Expand Details"}
                          </button>
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr className={`incident-expand-row ${isSelected ? "selected" : ""}`}>
                          <td colSpan={7}>
                            <div className="incident-expanded-body">
                              <div>
                                <strong>Message ({formatLanguage(inc.language)}):</strong>{" "}
                                {inc.source_message}
                              </div>
                              {inc.english_translation &&
                                inc.english_translation !== inc.source_message && (
                                  <div>
                                    <strong>English Translation:</strong>{" "}
                                    {inc.english_translation}
                                    {inc.translation_status ? ` (${inc.translation_status})` : ""}
                                  </div>
                                )}
                              <div>
                                <strong>Summary:</strong> {inc.summary} •{" "}
                                <strong>Protocol:</strong>{" "}
                                <span className="mono-sm">{inc.protocol_topic}</span>
                                {inc.assigned_resource ? (
                                  <>
                                    {" "}
                                    • <strong>Assigned:</strong>{" "}
                                    <span className="mono-sm">{inc.assigned_resource}</span>
                                  </>
                                ) : null}
                              </div>
                              {inc.review_reason && (
                                <div className="text-danger">
                                  <strong>Review / Block Reason:</strong> {inc.review_reason}
                                </div>
                              )}
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        <aside className="protocol-detail" aria-label="Selected Incident Protocol Explanation">
          {selectedIncident ? (
            <>
              <div className="detail-header">
                <h3>{selectedIncident.id} — Incident Details & Protocol</h3>
                <span className={`badge sev-${selectedIncident.severity.toLowerCase()}`}>
                  {selectedIncident.severity}
                </span>
              </div>

              {/* 1. Information Extracted from Incident */}
              <div className="detail-section" aria-label="Extracted Incident Information">
                <span className="section-eyebrow">1. Information Extracted from Incident</span>
                <dl className="compact-facts">
                  <div>
                    <dt>Classification</dt>
                    <dd>
                      {formatCondition(selectedIncident.emergency_type)} (
                      {selectedIncident.severity})
                    </dd>
                  </div>
                  <div>
                    <dt>Village</dt>
                    <dd>
                      {selectedIncident.village} ({selectedIncident.village_id})
                    </dd>
                  </div>
                  <div>
                    <dt>People Affected</dt>
                    <dd>
                      {selectedIncident.people_affected_unknown
                        ? "Unknown"
                        : selectedIncident.people_affected}
                    </dd>
                  </div>
                  <div>
                    <dt>Language</dt>
                    <dd>
                      {formatLanguage(selectedIncident.language)}
                      {typeof selectedIncident.language_confidence === "number" && (
                        <span className="mono-sm muted">
                          {" "}
                          ({Math.round(selectedIncident.language_confidence * 100)}%)
                        </span>
                      )}
                      {selectedIncident.language_uncertain && (
                        <span className="voice-uncertain-badge">Uncertain</span>
                      )}
                    </dd>
                  </div>
                  {selectedIncident.priority_rank != null && (
                    <div>
                      <dt>Priority Rank</dt>
                      <dd className="mono-sm">#{selectedIncident.priority_rank}</dd>
                    </div>
                  )}
                  {selectedIncident.intake_channel && (
                    <div>
                      <dt>Intake Channel</dt>
                      <dd className="mono-sm">
                        {selectedIncident.intake_channel}
                        {selectedIncident.session_id ? ` • ${selectedIncident.session_id}` : ""}
                      </dd>
                    </div>
                  )}
                  {selectedIncident.llm_provider && (
                    <div>
                      <dt>AI Interpreter</dt>
                      <dd className="mono-sm">
                        {selectedIncident.llm_provider}
                        {selectedIncident.llm_model ? ` (${selectedIncident.llm_model})` : ""}
                        {selectedIncident.llm_fallback_used ? " • fallback" : ""}
                      </dd>
                    </div>
                  )}
                  <div>
                    <dt>Recommended Resource Type</dt>
                    <dd className="mono-sm">
                      {selectedIncident.recommended_resource_kind ?? "Not specified"}
                    </dd>
                  </div>
                  <div>
                    <dt>Helicopter / Flight Window</dt>
                    <dd>
                      {selectedIncident.needs_helicopter
                        ? `Yes (${selectedIncident.estimated_flight_time_min ?? "?"} min)`
                        : "Not required"}
                    </dd>
                  </div>
                </dl>
                <div className="distress-box">
                  <span className="distress-label">
                    Original Distress Message ({formatLanguage(selectedIncident.language)})
                  </span>
                  <p>{selectedIncident.source_message}</p>
                </div>
                {selectedIncident.english_translation && (
                  <div className="distress-box distress-translation-box">
                    <span className="distress-label">
                      English Translation
                      {selectedIncident.translation_status
                        ? ` (${selectedIncident.translation_status})`
                        : ""}
                    </span>
                    <p>{selectedIncident.english_translation}</p>
                    {selectedIncident.translation_note && (
                      <small className="muted-sm">{selectedIncident.translation_note}</small>
                    )}
                  </div>
                )}
                {(selectedIncident.medical_or_environmental_risks?.length ||
                  selectedIncident.road_or_weather_concerns?.length ||
                  selectedIncident.missing_info?.length) && (
                  <div className="voice-incident-signals">
                    {selectedIncident.medical_or_environmental_risks &&
                      selectedIncident.medical_or_environmental_risks.length > 0 && (
                        <div>
                          <strong>Risks:</strong>{" "}
                          {selectedIncident.medical_or_environmental_risks.join("; ")}
                        </div>
                      )}
                    {selectedIncident.road_or_weather_concerns &&
                      selectedIncident.road_or_weather_concerns.length > 0 && (
                        <div>
                          <strong>Road / Weather:</strong>{" "}
                          {selectedIncident.road_or_weather_concerns.join("; ")}
                        </div>
                      )}
                    {selectedIncident.missing_info &&
                      selectedIncident.missing_info.length > 0 && (
                        <div>
                          <strong>Missing Info:</strong>{" "}
                          {selectedIncident.missing_info.join(", ")}
                        </div>
                      )}
                  </div>
                )}
              </div>

              {/* 2. Protocol-Based Recommendations */}
              <div className="detail-section" aria-label="Protocol-Based Recommendations">
                <span className="section-eyebrow">
                  2. Protocol-Based Recommendations (Demo Content)
                </span>
                <div className="decision-basis-box">
                  <div>
                    <strong>
                      Applicable Protocol:{" "}
                      {selectedProtocol?.title ?? selectedIncident.protocol_topic}
                    </strong>{" "}
                    {selectedProtocol?.id && (
                      <span className="mono-sm muted">({selectedProtocol.id})</span>
                    )}
                  </div>
                  <p className="protocol-why">
                    <strong>Why it applies:</strong>{" "}
                    {explainProtocolApplicability(selectedIncident, selectedProtocol)}
                  </p>
                  <p className="protocol-text">
                    <strong>Recommended response & safety considerations:</strong>{" "}
                    {selectedProtocol?.text ?? "Loading protocol guidance note..."}
                  </p>
                  <p className="protocol-text">
                    <strong>Recommended resource type:</strong>{" "}
                    <span className="mono-sm">
                      {selectedIncident.recommended_resource_kind ?? "Dispatchable asset"}
                    </span>
                  </p>
                  <p className="protocol-disclaimer">
                    {selectedProtocol?.disclaimer ??
                      "DEMO CONTENT ONLY — NOT MEDICAL OR OPERATIONAL ADVICE."}
                  </p>
                </div>
              </div>

              {/* 3. Actual Cedar Authorization Decisions */}
              <div className="detail-section" aria-label="Actual Cedar Authorization Decisions">
                <span className="section-eyebrow">3. Actual Cedar Authorization Decisions</span>
                <div className="cedar-decision-box">
                  <p className="cedar-status-line">
                    <strong>Current Status:</strong>{" "}
                    <span className={`status-tag status-${selectedIncident.status}`}>
                      {selectedIncident.status}
                    </span>
                    {selectedIncident.assigned_resource && (
                      <span className="mono-sm">
                        {" "}
                        • Assigned: <strong>{selectedIncident.assigned_resource}</strong>
                      </span>
                    )}
                    {selectedIncident.approved_by && (
                      <span className="mono-sm">
                        {" "}
                        • Approved by: {selectedIncident.approved_by}
                      </span>
                    )}
                  </p>

                  <p className="cedar-human-req">
                    <strong>Human-review requirement:</strong>{" "}
                    {selectedIncident.status === "pending_approval"
                      ? "Explicit human supervisor approval required via POST /approve before helicopter dispatch."
                      : selectedIncident.needs_human_review ||
                          selectedIncident.status === "human_review"
                        ? `Human officer review required (${selectedIncident.review_reason ?? "escalated after policy blocks"}).`
                        : "No pending human override required; action cleared Cedar policies."}
                  </p>

                  {selectedIncident.blocked_attempts &&
                    selectedIncident.blocked_attempts.length > 0 && (
                      <div className="blocked-trail">
                        <h4>Replan & Cedar Block Trail</h4>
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

                  {selectedIncidentAudits.length > 0 && (
                    <div className="incident-audit-mini">
                      <h4>Recorded AuditLog Events ({selectedIncidentAudits.length})</h4>
                      <ul>
                        {selectedIncidentAudits.map((aud) => (
                          <li key={aud.id}>
                            <span className="mono-sm">{aud.cedar_result}</span>{" "}
                            <code>{aud.policy_id ?? "N/A"}</code> ({aud.action} by {aud.agent}) —{" "}
                            {aud.reason}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              </div>
            </>
          ) : (
            <p className="muted">
              Select an incident row from the queue to inspect extracted incident details,
              matching demo protocol guidance, and actual Cedar authorization decisions.
            </p>
          )}
        </aside>
      </div>
    </section>
  );
};
