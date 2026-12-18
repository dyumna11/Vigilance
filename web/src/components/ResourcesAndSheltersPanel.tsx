import React, { useState } from "react";
import type { Resource, Shelter } from "../types";
import { forecast_supply } from "../utils/supplyForecast";

interface ResourcesAndSheltersPanelProps {
  resources: Resource[];
  shelters: Shelter[];
}

export const ResourcesAndSheltersPanel: React.FC<ResourcesAndSheltersPanelProps> = ({
  resources,
  shelters,
}) => {
  const [tab, setTab] = useState<"shelters" | "resources">("shelters");

  const warningCount = shelters.filter(
    (s) => (s.forecast ?? forecast_supply(s)).needs_resupply
  ).length;
  const assignedResourcesCount = resources.filter((r) => r.status === "assigned").length;

  return (
    <section className="panel" aria-label="Resources and Shelters">
      <div className="panel-header">
        <div>
          <h2>Shelters & Dispatchable Resources</h2>
          <p className="panel-subtitle">
            {warningCount} shelter reserve warning(s) • {assignedResourcesCount}/{resources.length}{" "}
            resources assigned
          </p>
        </div>
        <div className="tab-group" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "shelters"}
            className={`tab-btn ${tab === "shelters" ? "active" : ""}`}
            onClick={() => setTab("shelters")}
          >
            Shelters & Supply Forecast ({shelters.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "resources"}
            className={`tab-btn ${tab === "resources" ? "active" : ""}`}
            onClick={() => setTab("resources")}
          >
            Resources ({resources.length})
          </button>
        </div>
      </div>

      {tab === "shelters" ? (
        <div className="shelter-grid">
          {shelters.map((shelter) => {
            const forecast = shelter.forecast ?? forecast_supply(shelter);
            return (
              <div
                key={shelter.id}
                className={`shelter-card alert-${forecast.alert_level}`}
                data-testid={`shelter-card-${shelter.id}`}
              >
                <div className="shelter-top">
                  <div>
                    <strong>{shelter.name}</strong>{" "}
                    <span className="mono muted">({shelter.id})</span>
                    <div className="muted-sm">{shelter.village}</div>
                  </div>
                  <span className={`badge alert-badge-${forecast.alert_level}`}>
                    {forecast.alert_level.toUpperCase()} • {forecast.min_hours_to_reserve}h to
                    reserve
                  </span>
                </div>

                {forecast.needs_resupply && (
                  <div className="shelter-warning-banner" role="alert">
                    Low supply warning: <strong>{forecast.limiting_category}</strong> reaches
                    minimum reserve in <strong>{forecast.min_hours_to_reserve}h</strong> at default
                    usage rate.
                  </div>
                )}

                <div className="supply-metrics">
                  {Object.entries(forecast.categories).map(([cat, stats]) => (
                    <div key={cat} className={`metric-box metric-${stats.status}`}>
                      <span className="metric-name">{cat.replace("_", " ")}</span>
                      <span className="metric-val">
                        {stats.current} <small>/ min {stats.minimum_reserve}</small>
                      </span>
                      <span className="metric-hours">{stats.hours_to_reserve}h margin</span>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="resource-table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>ID</th>
                <th>Asset</th>
                <th>Location</th>
                <th>Status</th>
                <th>Notes</th>
              </tr>
            </thead>
            <tbody>
              {resources.map((res) => (
                <tr key={res.id}>
                  <td className="mono">{res.id}</td>
                  <td>
                    <div>{res.name}</div>
                    <small className="muted">{res.kind}</small>
                  </td>
                  <td>{res.location}</td>
                  <td>
                    <span className={`status-tag status-${res.status}`}>{res.status}</span>
                  </td>
                  <td className="mono-sm">
                    {res.current_assignment
                      ? `Assigned → ${res.current_assignment}`
                      : res.weather_window_min
                        ? `Weather window: ${res.weather_window_min}m (Supervisor req.)`
                        : `Cap: ${res.capacity}`}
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
