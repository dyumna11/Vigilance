import React from "react";
import type { ModelMode } from "../types";

interface SimulationBannerProps {
  mode: ModelMode;
  isSimulating: boolean;
  lastUpdated: string | null;
  pollingEnabled: boolean;
  onTogglePolling: () => void;
  onSimulateSurge: () => void;
  onRefresh: () => void;
}

export const SimulationBanner: React.FC<SimulationBannerProps> = ({
  mode,
  isSimulating,
  lastUpdated,
  pollingEnabled,
  onTogglePolling,
  onSimulateSurge,
  onRefresh,
}) => {
  return (
    <header className="top-chrome">
      <div className="sim-disclaimer" role="note" aria-label="Simulation Disclaimer">
        <strong>SIMULATION ONLY (SYNTHETIC DATA):</strong> Vigilance uses fictional Rudragiri Hill
        District data and demo protocol notes (not medical or operational advice). High-risk actions
        such as helicopter dispatch require explicit human supervisor approval.
      </div>

      <div className="control-bar">
        <div className="brand-group">
          <div className="brand-title">
            <span className="pulse-dot" aria-hidden="true" />
            <h1>Vigilance Control Room</h1>
          </div>
          <span className="pill pill-mode" data-testid="mode-badge">
            MODE: {mode.toUpperCase()} (No Live Bedrock)
          </span>
          <span className="pill pill-poll">
            {pollingEnabled ? "Auto-Refresh: 2s" : "Auto-Refresh: Paused"}
            {lastUpdated ? ` • ${lastUpdated}` : ""}
          </span>
        </div>

        <div className="action-group">
          <button
            type="button"
            className="btn btn-secondary"
            onClick={onTogglePolling}
          >
            {pollingEnabled ? "Pause Polling" : "Resume Polling"}
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={onRefresh}
            disabled={isSimulating}
          >
            Refresh Now
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={onSimulateSurge}
            disabled={isSimulating}
          >
            {isSimulating ? "Running Surge..." : "Simulate Surge (REPLAY)"}
          </button>
        </div>
      </div>
    </header>
  );
};
