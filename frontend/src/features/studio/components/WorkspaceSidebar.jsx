import React from "react";
import { AvatarSvg } from "../../reader/avatars.js";

export function WorkspaceJobStatusActions({ actions = [] }) {
  return (
    <>
      {actions.map((act, idx) => (
        <sakuga-studio-button
          key={act.key || `${act.label}-${idx}`}
          variant="secondary"
          size="sm"
          sfx="none"
        >
          <button type="button" onClick={act.onClick}>
            {act.label}
          </button>
        </sakuga-studio-button>
      ))}
    </>
  );
}

export function WorkspaceJobLogsList({ logs = [] }) {
  return (
    <>
      {logs.map((entry) => (
        <li key={entry.key}>
          <span className="job-log-time">{entry.timeText}</span>
          <span>{entry.message}</span>
        </li>
      ))}
    </>
  );
}

function SidebarVoiceRow({ row, onOpenVoiceDialog }) {
  const btnRef = React.useRef(null);

  const handleButtonClick = () => {
    if (typeof onOpenVoiceDialog === "function") {
      onOpenVoiceDialog(row.rawItem, btnRef.current);
    }
  };

  const handleActionWrapClick = (event) => {
    if (event && event.target === event.currentTarget && btnRef.current) {
      handleButtonClick();
    }
  };

  return (
    <li className="voice-row" data-role={row.role}>
      <AvatarSvg
        name={row.roleLabel}
        gender={row.avatarGender}
        size={32}
        role={row.role}
      />
      <div className="voice-info">
        <div className="voice-name" title={row.roleLabel}>
          {row.roleLabel}
        </div>
        <div className={`voice-assigned is-${row.voiceTone}`} title={row.voiceText}>
          {row.voiceText}
        </div>
        {row.traitsText ? (
          <div className="voice-desc" title={row.traitsText}>
            {row.traitsText}
          </div>
        ) : null}
      </div>
      <sakuga-action
        className="voice-row-action"
        size="xs"
        variant={row.assignedValid ? "secondary" : "primary"}
        onClick={handleActionWrapClick}
      >
        <button
          ref={btnRef}
          type="button"
          data-voice-opener="sidebar"
          className={
            row.assignedValid ? "voice-action-btn" : "voice-action-btn is-assign"
          }
          aria-label={row.actionAria}
          title={row.actionAria}
          onClick={handleButtonClick}
        >
          {row.actionLabel}
        </button>
      </sakuga-action>
    </li>
  );
}

export function WorkspaceSidebarVoicesList({
  rows = [],
  onOpenVoiceDialog,
}) {
  return (
    <>
      {rows.map((row) => (
        <SidebarVoiceRow
          key={row.role}
          row={row}
          onOpenVoiceDialog={onOpenVoiceDialog}
        />
      ))}
    </>
  );
}
