import React from "react";
import { IncidentsPanel } from "../components/IncidentsPanel";
import type { AuditEntry, Incident, ProtocolNote } from "../types";

interface IncidentsPageProps {
  incidents: Incident[];
  auditEntries: AuditEntry[];
  selectedIncident: Incident | null;
  selectedProtocol: ProtocolNote | null;
  selectedVillageId: string | null;
  isLoading: boolean;
  onClearVillageFilter: () => void;
  onSelectIncident: (incident: Incident) => void;
}

export const IncidentsPage: React.FC<IncidentsPageProps> = ({
  incidents,
  auditEntries,
  selectedIncident,
  selectedProtocol,
  selectedVillageId,
  isLoading,
  onClearVillageFilter,
  onSelectIncident,
}) => {
  const totalCount = incidents.length;
  const criticalCount = incidents.filter((i) => i.severity === "CRITICAL").length;
  const highCount = incidents.filter((i) => i.severity === "HIGH").length;
  const assignedCount = incidents.filter((i) => i.status === "assigned").length;
  const pendingCount = incidents.filter((i) => i.status === "pending_approval").length;
  const reviewCount = incidents.filter((i) => i.status === "human_review").length;

  return (
    <div className="page-stack">
      <section className="kpi-strip kpi-strip-6" aria-label="Incident Overview">
        <div className="kpi-card">
          <span className="kpi-label">Total Incidents</span>
          <strong className="kpi-value">{totalCount}</strong>
          <small>Parsed from surge queue</small>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Critical</span>
          <strong className="kpi-value text-danger">{criticalCount}</strong>
          <small>Immediate life-safety tier</small>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">High Priority</span>
          <strong className="kpi-value text-amber">{highCount}</strong>
          <small>Urgent ground response</small>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Assigned</span>
          <strong className="kpi-value text-ok">{assignedCount}</strong>
          <small>Dispatched assets</small>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Pending Approval</span>
          <strong className="kpi-value text-amber">{pendingCount}</strong>
          <small>Awaiting supervisor sign-off</small>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Human Review Required</span>
          <strong className="kpi-value text-danger">{reviewCount}</strong>
          <small>Cedar blocks / max replans</small>
        </div>
      </section>

      <IncidentsPanel
        incidents={incidents}
        auditEntries={auditEntries}
        selectedIncident={selectedIncident}
        selectedProtocol={selectedProtocol}
        selectedVillageId={selectedVillageId}
        isLoading={isLoading}
        onClearVillageFilter={onClearVillageFilter}
        onSelectIncident={onSelectIncident}
      />
    </div>
  );
};
