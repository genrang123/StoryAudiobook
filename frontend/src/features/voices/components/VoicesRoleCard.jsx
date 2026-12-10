import React from 'react';
import { AvatarSvg } from '../../reader/avatars.js';

const { useLayoutEffect, useRef } = React;

function SpeakerIcon() {
  return (
    <svg
      viewBox="0 0 20 20"
      width="14"
      height="14"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <polygon points="3.5,7.5 7,7.5 11,4 11,16 7,12.5 3.5,12.5" />
      <path d="M14 7.5a3.6 3.6 0 0 1 0 5" />
    </svg>
  );
}

function StopIcon() {
  return (
    <svg
      viewBox="0 0 20 20"
      width="14"
      height="14"
      aria-hidden="true"
      fill="currentColor"
    >
      <rect x="5" y="5" width="10" height="10" rx="2" />
    </svg>
  );
}

function EditIcon() {
  return (
    <svg
      viewBox="0 0 20 20"
      width="14"
      height="14"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M13.5 3.5a2.1 2.1 0 0 1 3 3L7 16l-3.8.8L4 13l9.5-9.5z" />
    </svg>
  );
}

const VoicesAvatar = React.memo(function VoicesAvatar({ rawRoleLabel, avatarGender, roleKey }) {
  return (
    <span className="pv-avatar-host">
      <AvatarSvg name={rawRoleLabel} gender={avatarGender} size={42} role={roleKey} />
    </span>
  );
});

export function VoicesRoleCard({
  roleKey,
  rawRoleLabel,
  roleLabel,
  avatarGender,
  drawerId,
  isExpanded,
  isLoading,
  isPlaying,
  avatarAriaLabel,
  avatarTitle,
  narratorBadge,
  lockedBadge,
  lockedBadgeTitle,
  rightsBadge,
  voiceText,
  voiceTone,
  traitsText,
  previewDisabled,
  previewBtnLabel,
  previewAriaLabel,
  editDisabled,
  editBtnLabel,
  editAriaLabel,
  noteText,
  noteTone,
  noteRole,
  onToggleExpand,
  onCollapseRole,
  onPreviewClick,
  onEditClick,
  onRegisterCardRefs,
}) {
  const avatarBtnRef = useRef(null);
  const editBtnRef = useRef(null);
  const drawerRef = useRef(null);

  useLayoutEffect(() => {
    if (typeof onRegisterCardRefs !== 'function') return undefined;
    onRegisterCardRefs(roleKey, {
      avatarBtn: avatarBtnRef.current,
      editBtn: editBtnRef.current,
      drawerEl: drawerRef.current,
    });
    return () => {
      onRegisterCardRefs(roleKey, null);
    };
  }, [roleKey, onRegisterCardRefs]);

  const cardClass = [
    'pv-card',
    isExpanded ? 'is-expanded' : '',
    isPlaying ? 'is-playing' : '',
    isLoading ? 'is-loading' : '',
  ]
    .filter(Boolean)
    .join(' ');

  const previewBtnClass = [
    'pv-btn',
    'pv-preview-btn',
    isLoading ? 'is-loading' : '',
    isPlaying ? 'is-playing' : '',
  ]
    .filter(Boolean)
    .join(' ');

  const noteClass = noteTone ? `pv-role-note is-${noteTone}` : 'pv-role-note';

  const handleDrawerKeyDown = (event) => {
    if (event && event.key === 'Escape') {
      event.preventDefault();
      if (typeof onCollapseRole === 'function') {
        onCollapseRole(roleKey, avatarBtnRef.current);
      }
    }
  };

  return (
    <li className={cardClass} data-role={roleKey}>
      <div className="pv-card-main">
        <sakuga-action class="pv-avatar-action" variant="avatar">
          <button
            ref={avatarBtnRef}
            type="button"
            className="pv-avatar-btn"
            data-role={roleKey}
            aria-expanded={isExpanded ? 'true' : 'false'}
            aria-controls={drawerId}
            aria-label={avatarAriaLabel}
            title={avatarTitle}
            onClick={() => onToggleExpand(roleKey)}
          >
            <VoicesAvatar rawRoleLabel={rawRoleLabel} avatarGender={avatarGender} roleKey={roleKey} />
          </button>
        </sakuga-action>

        <div className="pv-role-info">
          <div className="pv-role-head">
            <span className="pv-role-name" title={roleLabel}>
              {roleLabel}
            </span>
            <span className="pv-role-badges">
              {narratorBadge ? (
                <span className="pv-chip pv-chip-narrator">{narratorBadge}</span>
              ) : null}
              {lockedBadge ? (
                <span className="pv-chip pv-chip-locked" title={lockedBadgeTitle}>
                  {lockedBadge}
                </span>
              ) : null}
              {rightsBadge ? (
                <span
                  className={
                    rightsBadge.eligible
                      ? 'pv-chip pv-chip-rights-ok'
                      : 'pv-chip pv-chip-rights-warn'
                  }
                >
                  {rightsBadge.label}
                </span>
              ) : null}
            </span>
          </div>

          <div className="pv-voice-row">
            <span className={`pv-voice-pill is-${voiceTone}`} title={voiceText}>
              {voiceText}
            </span>
          </div>

          <div className="pv-role-traits" hidden={!traitsText}>
            {traitsText}
          </div>
        </div>
      </div>

      <div
        ref={drawerRef}
        id={drawerId}
        className="pv-actions-tray"
        hidden={!isExpanded}
        onKeyDown={handleDrawerKeyDown}
      >
        <div className="pv-actions-bar">
          <sakuga-action variant="primary" size="sm">
            <button
              type="button"
              className={previewBtnClass}
              data-role={roleKey}
              disabled={previewDisabled}
              aria-label={previewAriaLabel}
              onClick={() => onPreviewClick(roleKey)}
            >
              {isLoading || isPlaying ? <StopIcon /> : <SpeakerIcon />}
              <span>{previewBtnLabel}</span>
            </button>
          </sakuga-action>

          <sakuga-action variant="secondary" size="sm">
            <button
              ref={editBtnRef}
              type="button"
              className="pv-btn pv-edit-btn"
              data-role={roleKey}
              disabled={editDisabled}
              aria-label={editAriaLabel}
              onClick={() => onEditClick(roleKey, editBtnRef.current)}
            >
              <EditIcon />
              <span>{editBtnLabel}</span>
            </button>
          </sakuga-action>
        </div>

        <div
          className={noteClass}
          role={noteRole || undefined}
          hidden={!noteText}
        >
          {noteText}
        </div>
      </div>
    </li>
  );
}
