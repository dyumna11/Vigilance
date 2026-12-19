import React, { useState } from "react";
import type { AuditEntry } from "../types";

interface AuditLogPanelProps {
  entries: AuditEntry[];
  isLoading?: boolean;
}

function formatTimestamp(iso: string): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function decisionBadgeClass(result: string): string {
  const norm = result.toUpperCase();
  if (norm === "ALLOW") return "cedar-badge cedar-allow";
  if (norm === "DENY" || norm === "DENY_RACE") return "cedar-badge cedar-deny";
  if (norm === "ESCALATED") return "cedar-badge cedar-escalated";
  return "cedar-badge cedar-na";
}

export const AuditLogPanel: React.FC<AuditLogPanelProps> = ({
  entries,
  isLoading = false,
}) => {
  const [resultFilter, setResultFilter] = useState<string>("ALL");

  const filtered = entries
    .filter((e) => resultFilter === "ALL" || e.cedar_result === resultFilter)
    .slice()
    .reverse();

  return (
    <section className="panel" aria-label="Cedar Audit Log">
      <div className="panel-header">
        <div>
          <h2>Cedar Guard Audit Log</h2>
          <p className="panel-subtitle">
            {filtered.length} recorded decision(s) — every proposal, block, race check, and
            supervisor approval
          </p>
        </div>
        <select
          aria-label="Filter audit log by Cedar result"
          value={resultFilter}
          onChange={(e) => setResultFilter(e.target.value)}
          className="select-sm"
        >
          <option value="ALL">All results ({entries.length})</option>
          <option value="ALLOW">ALLOW</option>
          <option value="DENY">DENY</option>
          <option value="DENY_RACE">DENY_RACE</option>
          <option value="ESCALATED">ESCALATED</option>
          <option value="N/A">N/A</option>
        </select>
      </div>

      {isLoading && entries.length === 0 ? (
        <p className="muted">Loading Cedar audit log...</p>
      ) : filtered.length === 0 ? (
        <p className="muted">No audit entries match the selected Cedar decision filter.</p>
      ) : (
        <div className="audit-scroll">
          <table className="data-table">
            <thead>
              <tr>
                <th>Time</th>
                <th>Cedar Decision</th>
                <th>Incident</th>
                <th>Action & Agent</th>
                <th>Policy / Reason</th>
              </tr>
            </thead>
            <tbody>
              {filtered.slice(0, 80).map((entry) => (
                <tr key={entry.id}>
                  <td className="mono-sm" title={entry.time}>
                    {formatTimestamp(entry.time)}
                  </td>
                  <td>
                    <span className={decisionBadgeClass(entry.cedar_result)}>
                      {entry.cedar_result}
                    </span>
                  </td>
                  <td className="mono-sm">
                    {entry.incident_id ?? "—"}
                    {entry.resource_id ? (
                      <div className="muted-sm">{entry.resource_id}</div>
                    ) : null}
                  </td>
                  <td>
                    <div className="mono-sm">{entry.action}</div>
                    <small className="muted">{entry.agent}</small>
                  </td>
                  <td className="audit-reason">
                    {entry.policy_id && (
                      <div className="mono-sm policy-label">{entry.policy_id}</div>
                    )}
                    <div>{entry.reason}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
};
