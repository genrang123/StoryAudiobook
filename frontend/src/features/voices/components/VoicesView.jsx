import React from 'react';
import { TtsInstallSlot } from '../../settings/presentation/SettingsInstallSlot.jsx';
import { VoicesRoleCard } from './VoicesRoleCard.jsx';
import { VoicesSingleVoicePanel } from './VoicesSingleVoicePanel.jsx';

export function VoicesView({
  loading,
  title,
  subtitle,
  countText,
  engineLabel,
  editionEngine,
  installSlotAriaLabel,
  installSlot = null,
  installExternalBridge = false,
  ttsBannerText,
  singleVoice,
  emptyText,
  gridAriaLabel,
  roles,
  onToggleExpand,
  onCollapseRole,
  onPreviewClick,
  onEditClick,
  onRegisterCardRefs,
  onInstallSlotRef,
  onAudioRef,
}) {
  const showTtsBanner = Boolean(!loading && ttsBannerText);
  const hasRoles = Boolean(!loading && Array.isArray(roles) && roles.length > 0);
  const showEditionEngine = Boolean(!loading && editionEngine && editionEngine.visible);

  return (
    <div className="pv-root">
      <div className="pv-header">
        <div className="pv-heading-group">
          <h2 className="pv-title">{title}</h2>
          <p className="pv-subtitle">{subtitle}</p>
        </div>

        <div className="pv-header-meta">
          <span className="pv-meta-chip pv-count-chip">{countText}</span>
          <span className="pv-meta-chip pv-engine-chip" hidden={loading || !engineLabel}>
            {engineLabel}
          </span>

          <div className="pv-edition-engine-row" hidden={!showEditionEngine}>
            <label
              className="pv-edition-engine-label"
              htmlFor="pv-edition-tts-engine-select"
            >
              {editionEngine ? editionEngine.label : ''}
            </label>
            <select
              id="pv-edition-tts-engine-select"
              className="pv-edition-engine-select"
              data-pv-edition-engine-select="1"
              aria-label={editionEngine ? editionEngine.ariaLabel : ''}
              value={editionEngine ? editionEngine.value : 'auto'}
              disabled={Boolean(editionEngine && editionEngine.disabled)}
              onChange={(event) => {
                if (editionEngine && typeof editionEngine.onChange === 'function') {
                  editionEngine.onChange(event.target.value);
                }
              }}
            >
              <option value="auto">{editionEngine ? editionEngine.autoLabel : ''}</option>
              {editionEngine && Array.isArray(editionEngine.choices)
                ? editionEngine.choices.map((choice) => (
                    <option key={choice.id} value={choice.id}>
                      {choice.label}
                    </option>
                  ))
                : null}
            </select>
          </div>
        </div>
      </div>

      <TtsInstallSlot
        slot={installSlot}
        externalBridge={Boolean(installExternalBridge)}
        slotRef={onInstallSlotRef}
        className="tts-install-slot pv-tts-install-slot"
        ariaLabel={installSlotAriaLabel}
      />

      <div className="pv-tts-banner" role="status" hidden={!showTtsBanner}>
        {showTtsBanner ? ttsBannerText : ''}
      </div>

      <VoicesSingleVoicePanel
        {...singleVoice}
        visible={!loading && Boolean(singleVoice && singleVoice.visible)}
      />

      <div className="pv-empty" hidden={!emptyText}>
        {emptyText}
      </div>

      <ul className="pv-grid" aria-label={gridAriaLabel} hidden={!hasRoles}>
        {hasRoles
          ? roles.map((role) => (
              <VoicesRoleCard
                key={role.roleKey}
                {...role}
                onToggleExpand={onToggleExpand}
                onCollapseRole={onCollapseRole}
                onPreviewClick={onPreviewClick}
                onEditClick={onEditClick}
                onRegisterCardRefs={onRegisterCardRefs}
              />
            ))
          : null}
      </ul>

      <audio ref={onAudioRef} className="pv-audio" preload="none" hidden />
    </div>
  );
}
