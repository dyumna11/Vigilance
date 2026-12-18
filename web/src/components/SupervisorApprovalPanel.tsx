import React from "react";
import type { GuardDecision, Incident } from "../types";

interface SupervisorApprovalPanelProps {
  incidents: Incident[];
  busyAssignmentId: string | null;
  lastDecision: GuardDecision | null;
  onDecision: (assignmentId: string, approved: boolean) => void;
  onSelectIncident: (incident: Incident) => void;
}

export const SupervisorApprovalPanel: React.FC<SupervisorApprovalPanelProps> = ({
  incidents,
  busyAssignmentId,
  lastDecision,
  onDecision,
  onSelectIncident,
}) => {
  const pendingApprovals = incidents.filter(
    (inc) => inc.status === "pending_approval" && inc.assignment_id
  );
  const humanReviews = incidents.filter((inc) => inc.status === "human_review");

  return (
    <section className="panel" aria-label="Supervisor Approvals">
      <div className="panel-header">
        <div>
          <h2>Supervisor Approvals & Escalations</h2>
          <p className="panel-subtitle">
            {pendingApprovals.length} awaiting helicopter sign-off • {humanReviews.length} human
            review queue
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

      {pendingApprovals.length === 0 && humanReviews.length === 0 ? (
        <p className="muted">
          No pending supervisor actions. Run <strong>Simulate Surge (REPLAY)</strong> to surface
          the helicopter conflict and Cedar escalations.
        </p>
      ) : (
        <div className="approval-stack">
          {pendingApprovals.map((inc) => (
            <div key={inc.id} className="approval-card pending">
              <div className="approval-top">
                <div>
                  <span className="badge badge-critical">{inc.severity}</span>{" "}
                  <strong>{inc.id}</strong> — {inc.village}
                </div>
                <span className="mono">{inc.assigned_resource}</span>
              </div>
              <p className="approval-summary">{inc.summary}</p>
              <p className="approval-meta">
                Assignment <code>{inc.assignment_id}</code> • Est. flight{" "}
                <strong>{inc.estimated_flight_time_min ?? "?"} min</strong> •{" "}
                {inc.decision_basis ?? "Protocol pending"}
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
          ))}

          {humanReviews.slice(0, 6).map((inc) => (
            <div
              key={inc.id}
              className="approval-card review"
              onClick={() => onSelectIncident(inc)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") onSelectIncident(inc);
              }}
            >
              <div className="approval-top">
                <div>
                  <span className="badge badge-review">HUMAN REVIEW</span>{" "}
                  <strong>{inc.id}</strong> — {inc.village}
                </div>
                <span className="badge badge-severity">{inc.severity}</span>
              </div>
              <p className="approval-summary">{inc.review_reason ?? inc.summary}</p>
              {inc.blocked_attempts && inc.blocked_attempts.length > 0 && (
                <div className="replan-chips">
                  {inc.blocked_attempts.map((b) => (
                    <span key={`${inc.id}-${b.attempt}`} className="chip-block">
                      Attempt {b.attempt}: {b.policy_id}
                    </span>
                  ))}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
};
