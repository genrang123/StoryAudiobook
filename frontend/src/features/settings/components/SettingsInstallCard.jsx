import React from "react";

export function SettingsTtsInstallCard({
  view,
  compact = false,
  engine = "",
  defaultTitle = "",
  defaultProgressAriaLabel = "",
  defaultCtaAriaLabel = "",
  showSettingsLink = false,
  settingsLinkLabel = "",
  onOpenSettings,
  onInstall,
}) {
  if (!view || !view.visible) return null;

  const resolvedEngine = view.engine || engine || "";
  const cardClass = "tts-install-card" +
    (compact ? " is-compact" : "") +
    (view.tone ? ` tone-${view.tone}` : "");
  const isError = view.mode === "error";
  const isInstalling = view.mode === "installing";
  const hasDeterminateProgress = view.progressKind === "determinate";
  const hasIndeterminateProgress = view.progressKind === "indeterminate";
  const hasProgress = hasDeterminateProgress || hasIndeterminateProgress;
  const progressAriaLabel = view.progressAriaLabel || defaultProgressAriaLabel;

  const handleOpenSettings = (event) => {
    if (event && typeof event.preventDefault === "function") {
      event.preventDefault();
    }
    if (typeof onOpenSettings === "function") {
      onOpenSettings(event);
    }
  };

  const handleInstall = (event) => {
    if (event && typeof event.preventDefault === "function") {
      event.preventDefault();
    }
    if (view.ctaDisabled || !resolvedEngine) return;
    if (typeof onInstall === "function") {
      onInstall(event);
    }
  };

  return (
    <div
      className={cardClass}
      tabIndex={-1}
      data-install-state={view.mode}
      data-engine={resolvedEngine}
      aria-busy={isInstalling ? "true" : "false"}
    >
      <div className="tts-install-head">
        <span className="tts-install-title">{view.title || defaultTitle}</span>
        <div className="tts-install-chips">
          <span className="tts-install-chip is-engine" hidden={!view.engineLabel}>
            {view.engineLabel || ""}
          </span>
          <span className="tts-install-chip is-size" hidden={!view.sizeText}>
            {view.sizeText || ""}
          </span>
        </div>
      </div>

      <p
        className="tts-install-msg"
        hidden={!view.message}
        role={isError ? "alert" : "status"}
        aria-live={isError ? "assertive" : "polite"}
      >
        {view.message || ""}
      </p>

      <a
        className="tts-install-settings-link"
        href="#settings/tts"
        hidden={!showSettingsLink}
        onClick={handleOpenSettings}
      >
        {showSettingsLink ? settingsLinkLabel : ""}
      </a>

      <div className="tts-install-progress-wrap" hidden={!hasProgress}>
        {hasDeterminateProgress ? (
          <progress
            key="determinate"
            className="tts-install-progress"
            max={100}
            value={view.progressPct}
            aria-label={progressAriaLabel}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={view.progressPct}
            aria-valuetext={view.progressValueText || ""}
          />
        ) : hasIndeterminateProgress ? (
          <progress
            key="indeterminate"
            className="tts-install-progress is-indeterminate"
            aria-label={progressAriaLabel}
            aria-valuetext={view.progressValueText || ""}
          />
        ) : (
          <progress key="idle" className="tts-install-progress" />
        )}
        <div className="tts-install-progress-meta">
          {hasProgress ? (view.progressText || "") : ""}
        </div>
      </div>

      <div className="tts-install-actions" hidden={!view.showCta}>
        <sakuga-action
          className="tts-install-action"
          variant="primary"
          size="sm"
        >
          <button
            type="button"
            className="tts-install-btn"
            data-tts-install-action="install"
            data-engine={resolvedEngine}
            disabled={Boolean(view.ctaDisabled)}
            aria-label={view.ctaLabel || defaultCtaAriaLabel}
            onClick={handleInstall}
          >
            {view.ctaLabel || ""}
          </button>
        </sakuga-action>
      </div>
    </div>
  );
}
