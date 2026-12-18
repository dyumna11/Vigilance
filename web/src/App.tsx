import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchAuditLog,
  fetchDistrictGraph,
  fetchIncidents,
  fetchResources,
  fetchShelters,
  get_protocol,
  submitSupervisorApproval,
  triggerSurge,
} from "./api/client";
import { AuditLogPanel } from "./components/AuditLogPanel";
import { IncidentsPanel } from "./components/IncidentsPanel";
import { ResourcesAndSheltersPanel } from "./components/ResourcesAndSheltersPanel";
import { RoadGraphSvg } from "./components/RoadGraphSvg";
import { SimulationBanner } from "./components/SimulationBanner";
import { SupervisorApprovalPanel } from "./components/SupervisorApprovalPanel";
import type {
  AuditEntry,
  DistrictGraph,
  GuardDecision,
  Incident,
  ProtocolNote,
  Resource,
  Shelter,
  SurgeResponse,
} from "./types";

export const POLL_INTERVAL_MS = 2000;

export const App: React.FC = () => {
  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [resources, setResources] = useState<Resource[]>([]);
  const [auditEntries, setAuditEntries] = useState<AuditEntry[]>([]);
  const [graph, setGraph] = useState<DistrictGraph | null>(null);
  const [shelters, setShelters] = useState<Shelter[]>([]);

  const [selectedVillageId, setSelectedVillageId] = useState<string | null>(null);
  const [selectedIncidentId, setSelectedIncidentId] = useState<string | null>(null);
  const [selectedProtocol, setSelectedProtocol] = useState<ProtocolNote | null>(null);

  const [isSimulating, setIsSimulating] = useState(false);
  const [busyAssignmentId, setBusyAssignmentId] = useState<string | null>(null);
  const [pollingEnabled, setPollingEnabled] = useState(true);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);
  const [surgeSummary, setSurgeSummary] = useState<SurgeResponse | null>(null);
  const [lastDecision, setLastDecision] = useState<GuardDecision | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  const isFetchingRef = useRef(false);

  const refreshDashboard = useCallback(async () => {
    if (isFetchingRef.current) return;
    isFetchingRef.current = true;
    try {
      const [incRes, resRes, audRes, graphRes, shlRes] = await Promise.all([
        fetchIncidents(),
        fetchResources(),
        fetchAuditLog(),
        fetchDistrictGraph(),
        fetchShelters(),
      ]);
      setIncidents(incRes.items);
      setResources(resRes.items);
      setAuditEntries(audRes.items);
      setGraph(graphRes);
      setShelters(shlRes.items);
      setLastUpdated(new Date().toLocaleTimeString());
      setErrorBanner(null);

      setSelectedIncidentId((prev) => {
        if (prev && incRes.items.some((i) => i.id === prev)) return prev;
        const preferred =
          incRes.items.find((i) => i.status === "pending_approval") ?? incRes.items[0];
        return preferred ? preferred.id : null;
      });
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to refresh dashboard data.");
    } finally {
      isFetchingRef.current = false;
    }
  }, []);

  useEffect(() => {
    void refreshDashboard();
  }, [refreshDashboard]);

  useEffect(() => {
    if (!pollingEnabled) return;
    const timer = window.setInterval(() => {
      void refreshDashboard();
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [pollingEnabled, refreshDashboard]);

  const selectedIncident =
    incidents.find((inc) => inc.id === selectedIncidentId) ?? null;

  useEffect(() => {
    let active = true;
    if (!selectedIncident?.protocol_topic) {
      setSelectedProtocol(null);
      return;
    }
    void get_protocol(selectedIncident.protocol_topic).then((note) => {
      if (active) setSelectedProtocol(note);
    });
    return () => {
      active = false;
    };
  }, [selectedIncident?.id, selectedIncident?.protocol_topic]);

  const handleSimulateSurge = async () => {
    setIsSimulating(true);
    setErrorBanner(null);
    try {
      const summary = await triggerSurge({ mode: "replay", reset: true });
      setSurgeSummary(summary);
      setLastDecision(null);
      await refreshDashboard();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed to run surge simulation.");
    } finally {
      setIsSimulating(false);
    }
  };

  const handleApprovalDecision = async (assignmentId: string, approved: boolean) => {
    setBusyAssignmentId(assignmentId);
    setErrorBanner(null);
    try {
      const decision = await submitSupervisorApproval({
        assignment_id: assignmentId,
        supervisor_id: "supervisor-duty-1",
        approved,
      });
      setLastDecision(decision);
      await refreshDashboard();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Supervisor decision failed.");
    } finally {
      setBusyAssignmentId(null);
    }
  };

  const criticalCount = incidents.filter((i) => i.severity === "CRITICAL").length;
  const assignedCount = incidents.filter((i) => i.status === "assigned").length;
  const pendingCount = incidents.filter((i) => i.status === "pending_approval").length;
  const reviewCount = incidents.filter((i) => i.status === "human_review").length;

  return (
    <div className="app-shell">
      <SimulationBanner
        mode="replay"
        isSimulating={isSimulating}
        lastUpdated={lastUpdated}
        pollingEnabled={pollingEnabled}
        onTogglePolling={() => setPollingEnabled((v) => !v)}
        onSimulateSurge={() => void handleSimulateSurge()}
        onRefresh={() => void refreshDashboard()}
      />

      {errorBanner && (
        <div className="error-banner" role="alert">
          <strong>API Connection Notice:</strong> {errorBanner}
        </div>
      )}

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
          <small>Helicopter sign-off gate</small>
        </div>
        <div className="kpi-card">
          <span className="kpi-label">Human Review</span>
          <strong className="kpi-value text-danger">{reviewCount}</strong>
          <small>Blocked / escalated after replans</small>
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

      <main className="dashboard-grid">
        <div className="col-wide">
          <RoadGraphSvg
            graph={graph}
            incidents={incidents}
            resources={resources}
            shelters={shelters}
            selectedVillageId={selectedVillageId}
            onSelectVillage={(vid) =>
              setSelectedVillageId((prev) => (prev === vid ? null : vid))
            }
          />
        </div>

        <div className="col-side">
          <SupervisorApprovalPanel
            incidents={incidents}
            busyAssignmentId={busyAssignmentId}
            lastDecision={lastDecision}
            onDecision={(aid, ok) => void handleApprovalDecision(aid, ok)}
            onSelectIncident={(inc) => setSelectedIncidentId(inc.id)}
          />
        </div>

        <div className="col-full">
          <IncidentsPanel
            incidents={incidents}
            selectedIncident={selectedIncident}
            selectedProtocol={selectedProtocol}
            selectedVillageId={selectedVillageId}
            onClearVillageFilter={() => setSelectedVillageId(null)}
            onSelectIncident={(inc) => setSelectedIncidentId(inc.id)}
          />
        </div>

        <div className="col-half">
          <ResourcesAndSheltersPanel resources={resources} shelters={shelters} />
        </div>

        <div className="col-half">
          <AuditLogPanel entries={auditEntries} />
        </div>
      </main>
    </div>
  );
};

export default App;
