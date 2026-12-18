import React, { useState } from "react";
import type { AuditEntry } from "../types";

interface AuditLogPanelProps {
  entries: AuditEntry[];
}

export const AuditLogPanel: React.FC<AuditLogPanelProps> = ({ entries }) => {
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
        </select>
      </div>

      <div className="audit-scroll">
        <table className="data-table">
          <thead>
            <tr>
              <th>Result</th>
              <th>Policy</th>
              <th>Actor & Action</th>
              <th>Target</th>
              <th>Reason</th>
            </tr>
          </thead>
          <tbody>
            {filtered.slice(0, 60).map((entry) => (
              <tr key={entry.id}>
                <td>
                  <span className={`cedar-badge cedar-${entry.cedar_result.toLowerCase()}`}>
                    {entry.cedar_result}
                  </span>
                </td>
                <td className="mono-sm">{entry.policy_id ?? "—"}</td>
                <td>
                  <div className="mono-sm">{entry.action}</div>
                  <small className="muted">{entry.agent}</small>
                </td>
                <td className="mono-sm">
                  {entry.incident_id ?? "—"}
                  {entry.resource_id ? ` / ${entry.resource_id}` : ""}
                </td>
                <td className="audit-reason">{entry.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
};
