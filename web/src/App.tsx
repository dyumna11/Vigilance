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
import { SimulationBanner } from "./components/SimulationBanner";
import { CallForHelpPage } from "./pages/CallForHelpPage";
import { HomePage } from "./pages/HomePage";
import { IncidentsPage } from "./pages/IncidentsPage";
import { SheltersResourcesPage } from "./pages/SheltersResourcesPage";
import type {
  AuditEntry,
  DistrictGraph,
  GuardDecision,
  Incident,
  ProtocolNote,
  Resource,
  Shelter,
  SurgeResponse,
  VoiceIntakeResponse,
} from "./types";

export const POLL_INTERVAL_MS = 2000;

export type DashboardPage = "home" | "incidents" | "resources" | "call";

export const App: React.FC = () => {
  const [activePage, setActivePage] = useState<DashboardPage>("home");

  const [incidents, setIncidents] = useState<Incident[]>([]);
  const [resources, setResources] = useState<Resource[]>([]);
  const [auditEntries, setAuditEntries] = useState<AuditEntry[]>([]);
  const [graph, setGraph] = useState<DistrictGraph | null>(null);
  const [shelters, setShelters] = useState<Shelter[]>([]);

  const [selectedVillageId, setSelectedVillageId] = useState<string | null>(null);
  const [selectedIncidentId, setSelectedIncidentId] = useState<string | null>(null);
  const [selectedProtocol, setSelectedProtocol] = useState<ProtocolNote | null>(null);

  const [isInitialLoading, setIsInitialLoading] = useState(true);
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
      setIsInitialLoading(false);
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

  const handleInspectIncident = (incident: Incident) => {
    setSelectedIncidentId(incident.id);
    setActivePage("incidents");
  };

  const handleVoiceIncidentCreated = (response: VoiceIntakeResponse) => {
    setSelectedIncidentId(response.incident_id);
    void refreshDashboard();
  };

  const handleViewIncidentInControlRoom = (incidentId: string) => {
    setSelectedIncidentId(incidentId);
    setActivePage("incidents");
    void refreshDashboard();
  };

  const pendingCount = incidents.filter((i) => i.status === "pending_approval").length;
  const warningSheltersCount = shelters.filter((s) => s.forecast?.needs_resupply).length;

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

      <nav className="page-nav" aria-label="Dashboard Pages">
        <button
          type="button"
          className={`nav-tab ${activePage === "home" ? "active" : ""}`}
          aria-current={activePage === "home" ? "page" : undefined}
          onClick={() => setActivePage("home")}
        >
          Home
          {pendingCount > 0 && <span className="nav-badge nav-badge-amber">{pendingCount}</span>}
        </button>

        <button
          type="button"
          className={`nav-tab ${activePage === "incidents" ? "active" : ""}`}
          aria-current={activePage === "incidents" ? "page" : undefined}
          onClick={() => setActivePage("incidents")}
        >
          Incidents & Protocols
          <span className="nav-badge">{incidents.length}</span>
        </button>

        <button
          type="button"
          className={`nav-tab ${activePage === "resources" ? "active" : ""}`}
          aria-current={activePage === "resources" ? "page" : undefined}
          onClick={() => setActivePage("resources")}
        >
          Shelters & Resources
          {warningSheltersCount > 0 && (
            <span className="nav-badge nav-badge-danger">{warningSheltersCount} warn</span>
          )}
        </button>

        <button
          type="button"
          className={`nav-tab nav-tab-call ${activePage === "call" ? "active" : ""}`}
          aria-current={activePage === "call" ? "page" : undefined}
          onClick={() => setActivePage("call")}
        >
          CALL FOR HELP
        </button>
      </nav>

      {errorBanner && (
        <div className="error-banner" role="alert">
          <strong>API Connection Notice:</strong> {errorBanner}
        </div>
      )}

      <main>
        {activePage === "home" && (
          <HomePage
            incidents={incidents}
            resources={resources}
            auditEntries={auditEntries}
            graph={graph}
            shelters={shelters}
            selectedVillageId={selectedVillageId}
            busyAssignmentId={busyAssignmentId}
            lastDecision={lastDecision}
            surgeSummary={surgeSummary}
            isLoading={isInitialLoading}
            onSelectVillage={(vid) =>
              setSelectedVillageId((prev) => (prev === vid ? null : vid))
            }
            onDecision={(aid, ok) => void handleApprovalDecision(aid, ok)}
            onInspectIncident={handleInspectIncident}
          />
        )}

        {activePage === "incidents" && (
          <IncidentsPage
            incidents={incidents}
            auditEntries={auditEntries}
            selectedIncident={selectedIncident}
            selectedProtocol={selectedProtocol}
            selectedVillageId={null}
            isLoading={isInitialLoading}
            onClearVillageFilter={() => setSelectedVillageId(null)}
            onSelectIncident={(inc) => setSelectedIncidentId(inc.id)}
          />
        )}

        {activePage === "resources" && (
          <SheltersResourcesPage
            shelters={shelters}
            resources={resources}
            incidents={incidents}
            auditEntries={auditEntries}
            graph={graph}
            isLoading={isInitialLoading}
            onInspectIncident={handleInspectIncident}
          />
        )}

        {activePage === "call" && (
          <CallForHelpPage
            villages={graph?.villages ?? []}
            onVoiceIncidentCreated={handleVoiceIncidentCreated}
            onViewIncidentInControlRoom={handleViewIncidentInControlRoom}
          />
        )}
      </main>
    </div>
  );
};

export default App;
