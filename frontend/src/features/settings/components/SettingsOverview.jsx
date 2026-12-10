import React from "react";

function statePillClassName(stateValue) {
  if (stateValue === "verified") return "state-pill state-current";
  if (stateValue === "missing") return "state-pill state-uncertain";
  return "state-pill";
}

export function SettingsReadinessList({ components = [] }) {
  return (
    <>
      {components.map((comp, index) => (
        <li key={(comp && comp.key) || `comp-${index}`} className="readiness-item">
          <div className="readiness-item-head">
            <span className="readiness-item-name">{(comp && comp.name) || ""}</span>
            <span className={statePillClassName(comp && comp.state)}>
              {(comp && comp.state_label) || ""}
            </span>
          </div>
          <div className="readiness-item-detail">{(comp && comp.detail) || ""}</div>
          {comp && comp.action_hint ? (
            <div className="readiness-item-hint">{comp.action_hint}</div>
          ) : null}
        </li>
      ))}
    </>
  );
}

export function SettingsUsageRows({ rows = [] }) {
  return (
    <>
      {rows.map((row, index) => (
        <tr key={(row && row.key) || `${(row && row.kind) || "row"}-${index}`}>
          <td>{(row && row.kind) || ""}</td>
          <td>{(row && row.requestsText) || ""}</td>
          <td>{(row && row.incomingText) || ""}</td>
          <td>{(row && row.outgoingText) || ""}</td>
          <td>{(row && row.totalText) || ""}</td>
        </tr>
      ))}
    </>
  );
}
