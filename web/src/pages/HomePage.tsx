import React from "react";
import { AuditLogPanel } from "../components/AuditLogPanel";
import { RoadGraphSvg } from "../components/RoadGraphSvg";
import { SupervisorApprovalPanel } from "../components/SupervisorApprovalPanel";
import type {
  AuditEntry,
  DistrictGraph,
  GuardDecision,
  Incident,
  Resource,
  Shelter,
  SurgeResponse,
} from "../types";

interface HomePageProps {
  incidents: Incident[];
  resources: Resource[];
  auditEntries: AuditEntry[];
  graph: DistrictGraph | null;
  shelters: Shelter[];
  selectedVillageId: string | null;
  busyAssignmentId: string | null;
  lastDecision: GuardDecision | null;
  surgeSummary: SurgeResponse | null;
  isLoading: boolean;
  onSelectVillage: (villageId: string) => void;
  onDecision: (assignmentId: string, approved: boolean) => void;
  onInspectIncident: (incident: Incident) => void;
}

export const HomePage: React.FC<HomePageProps> = ({
  incidents,
  resources,
  auditEntries,
  graph,
  shelters,
  selectedVillageId,
  busyAssignmentId,
  lastDecision,
  surgeSummary,
  isLoading,
  onSelectVillage,
  onDecision,
  onInspectIncident,
}) => {
  const criticalCount = incidents.filter((i) => i.severity === "CRITICAL").length;
  const assignedCount = incidents.filter((i) => i.status === "assigned").length;
  const pendingCount = incidents.filter((i) => i.status === "pending_approval").length;
  const reviewCount = incidents.filter((i) => i.status === "human_review").length;

  return (
    <div className="page-stack">
      <section className="kpi-strip" aria-label="Control Room Summary">
        <div className="kpi-card">
          <span className="kpi-label">Active Incidents</span>
          <strong className="kpi-value">{incidents.length}</strong>
          <small>{criticalCount} CRITICAL</small>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Dispatched</span>
          <strong className="kpi-value text-ok">{assignedCount}</strong>
          <small>Cedar + DynamoDB verified</small>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Pending Approval</span>
          <strong className="kpi-value text-amber">{pendingCount}</strong>
          <small>Supervisor sign-off gate</small>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Human Review</span>
          <strong className="kpi-value text-danger">{reviewCount}</strong>
          <small>Escalated after replans</small>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Audit Events</span>
          <strong className="kpi-value">{auditEntries.length}</strong>
          <small>
            {surgeSummary
              ? `Last surge: ${surgeSummary.messages_processed} msgs (${surgeSummary.model_mode})`
              : "REPLAY cache ready"}
          </small>
        </div>
      </section>

      <div className="home-grid">
        <div className="col-wide">
          <RoadGraphSvg
            graph={graph}
            incidents={incidents}
            resources={resources}
            shelters={shelters}
            selectedVillageId={selectedVillageId}
            isLoading={isLoading}
            onSelectVillage={onSelectVillage}
            onInspectIncident={onInspectIncident}
          />
        </div>

        <div className="col-side">
          <SupervisorApprovalPanel
            incidents={incidents}
            resources={resources}
            auditEntries={auditEntries}
            busyAssignmentId={busyAssignmentId}
            lastDecision={lastDecision}
            isLoading={isLoading}
            onDecision={onDecision}
            onSelectIncident={onInspectIncident}
          />
        </div>

        <div className="col-full">
          <AuditLogPanel entries={auditEntries} isLoading={isLoading} />
        </div>
      </div>
    </div>
  );
};
