import React from "react";
import type { AuditEntry, GuardDecision, Incident, Resource } from "../types";

interface SupervisorApprovalPanelProps {
  incidents: Incident[];
  resources: Resource[];
  auditEntries: AuditEntry[];
  busyAssignmentId: string | null;
  lastDecision: GuardDecision | null;
  isLoading?: boolean;
  onDecision: (assignmentId: string, approved: boolean) => void;
  onSelectIncident: (incident: Incident) => void;
}

export const SupervisorApprovalPanel: React.FC<SupervisorApprovalPanelProps> = ({
  incidents,
  resources,
  auditEntries,
  busyAssignmentId,
  lastDecision,
  isLoading = false,
  onDecision,
  onSelectIncident,
}) => {
  const pendingApprovals = incidents.filter(
    (inc) => inc.status === "pending_approval" && inc.assignment_id
  );
  const humanReviews = incidents.filter((inc) => inc.status === "human_review");

  const heli = resources.find((r) => r.kind === "helicopter");

  return (
    <section className="panel" aria-label="Supervisor Approvals">
      <div className="panel-header">
        <div>
          <h2>Supervisor Approvals & Escalations</h2>
          <p className="panel-subtitle">
            {pendingApprovals.length} awaiting supervisor sign-off • {humanReviews.length} human
            review escalations
          </p>
        </div>
      </div>

      {lastDecision && (
        <div
          className={`decision-toast ${lastDecision.allowed ? "toast-ok" : "toast-blocked"}`}
          role="status"
        >
          <strong>
            {lastDecision.allowed ? "APPROVED" : lastDecision.status.toUpperCase()} (
            {lastDecision.policy_id ?? "CEDAR"}):
          </strong>{" "}
          {lastDecision.reason}
        </div>
      )}

      {isLoading && incidents.length === 0 ? (
        <p className="muted">Loading supervisor queue...</p>
      ) : pendingApprovals.length === 0 && humanReviews.length === 0 ? (
        <p className="muted">
          No pending supervisor actions. Run <strong>Simulate Surge (REPLAY)</strong> to surface
          the helicopter conflict and Cedar escalations.
        </p>
      ) : (
        <div className="approval-stack">
          {pendingApprovals.map((inc) => {
            const matchingResource = resources.find((r) => r.id === inc.assigned_resource);
            const isHelicopter =
              matchingResource?.kind === "helicopter" || inc.assigned_resource === "RES-HEL-01";
            const remainingWindow = matchingResource?.weather_window_min ?? heli?.weather_window_min;
            const latestAudit = [...auditEntries]
              .reverse()
              .find((a) => a.incident_id === inc.id && a.assignment_id === inc.assignment_id);

            return (
              <div key={inc.id} className="approval-card pending">
                <div className="approval-top">
                  <div>
                    <span className="badge badge-critical">{inc.severity}</span>{" "}
                    <strong className="mono">{inc.id}</strong> — {inc.village}
                  </div>
                  <span className="cedar-badge cedar-escalated">
                    Cedar: {latestAudit?.policy_id ?? "HELI_SUPERVISOR_APPROVAL"} (
                    {latestAudit?.cedar_result ?? "DENY"} → pending_approval)
                  </span>
                </div>

                <p className="approval-summary">{inc.summary}</p>

                <dl className="approval-facts">
                  <div>
                    <dt>Requested Resource</dt>
                    <dd className="mono-sm">
                      {inc.assigned_resource}
                      {matchingResource ? ` (${matchingResource.name})` : ""}
                    </dd>
                  </div>
                  <div>
                    <dt>Assignment ID</dt>
                    <dd className="mono-sm">{inc.assignment_id}</dd>
                  </div>
                  {isHelicopter && (
                    <>
                      <div>
                        <dt>Remaining Weather Window</dt>
                        <dd>{remainingWindow ?? "?"} min</dd>
                      </div>
                      <div>
                        <dt>Estimated Flight Duration</dt>
                        <dd>{inc.estimated_flight_time_min ?? "?"} min</dd>
                      </div>
                    </>
                  )}
                </dl>

                <p className="approval-meta">
                  <strong>Escalation reason:</strong>{" "}
                  {isHelicopter
                    ? "Cedar policy HELI_SUPERVISOR_APPROVAL requires explicit human supervisor approval for every helicopter dispatch."
                    : inc.decision_basis ?? "Supervisor authorization required."}
                </p>

                <div className="approval-actions">
                  <button
                    type="button"
                    className="btn btn-approve"
                    disabled={busyAssignmentId === inc.assignment_id}
                    onClick={() => onDecision(inc.assignment_id!, true)}
                  >
                    Approve Helicopter Dispatch
                  </button>
                  <button
                    type="button"
                    className="btn btn-reject"
                    disabled={busyAssignmentId === inc.assignment_id}
                    onClick={() => onDecision(inc.assignment_id!, false)}
                  >
                    Reject
                  </button>
                  <button
                    type="button"
                    className="btn btn-link"
                    onClick={() => onSelectIncident(inc)}
                  >
                    Inspect Protocol
                  </button>
                </div>
              </div>
            );
          })}

          {humanReviews.slice(0, 6).map((inc) => (
            <div key={inc.id} className="approval-card review">
              <div className="approval-top">
                <div>
                  <span className="badge badge-review">HUMAN REVIEW</span>{" "}
                  <strong className="mono">{inc.id}</strong> — {inc.village}
                </div>
                <span className={`badge sev-${inc.severity.toLowerCase()}`}>{inc.severity}</span>
              </div>
              <p className="approval-summary">
                <strong>Escalation reason:</strong> {inc.review_reason ?? inc.summary}
              </p>
              <div className="approval-review-footer">
                {inc.blocked_attempts && inc.blocked_attempts.length > 0 && (
                  <div className="replan-chips">
                    {inc.blocked_attempts.map((b) => (
                      <span key={`${inc.id}-${b.attempt}`} className="chip-block">
                        Attempt {b.attempt}: {b.policy_id}
                      </span>
                    ))}
                  </div>
                )}
                <button
                  type="button"
                  className="btn btn-link btn-xs"
                  onClick={() => onSelectIncident(inc)}
                >
                  Open Incident & Protocol
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
};
