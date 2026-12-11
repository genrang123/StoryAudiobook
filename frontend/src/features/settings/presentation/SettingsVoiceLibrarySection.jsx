import React from "react";
import {
  bindStudioControlProps,
  useSettingsEvents,
  useVoiceAndOmniEvents,
} from "../../studio/StudioEvents.jsx";
import {
  SettingsOmniDetailState,
  SettingsOmniSampleChips,
  SettingsVoiceCatalogList,
  SettingsVoiceLibraryState,
  SettingsVoicePreviewAudio,
} from "../components/SettingsVoiceLibrary.jsx";
import {
  useFeedbackText,
  useSettingsPresentation,
  useSettingsSession,
} from "./hooks.js";
import { inlineFeedbackClassName } from "./feedback.js";
import { useI18n } from "../../../i18n/index.jsx";

/**
 * Declarative React presentation for the Settings TTS Voice Library,
 * OmniVoice selected preset detail panel, and inline Voice Preview player.
 *
 * Preserves exact SSR markup when `session` is absent and preserves all
 * sibling `on*` event bindings from `useSettingsEvents()` / `useVoiceAndOmniEvents()`.
 */
export function SettingsVoiceLibrarySection({ sessionOverride = null }) {
  const { t } = useI18n();
  const session = useSettingsSession(sessionOverride);
  const settingsEvents = useSettingsEvents();
  const voiceOmniEvents = useVoiceAndOmniEvents();

  const voiceLibrary = useSettingsPresentation((snap) => snap.voiceLibrary, sessionOverride);
  const omniDetail = useSettingsPresentation((snap) => snap.omniDetail, sessionOverride);
  const voicePreview = useSettingsPresentation((snap) => snap.voicePreview, sessionOverride);
  const omniVoicesFeedback = useSettingsPresentation(
    (snap) => snap.tts.omniVoicesFeedback,
    sessionOverride,
  );

  const omniVoicesFeedbackText = useFeedbackText(omniVoicesFeedback, sessionOverride);
  const previewFeedbackText = useFeedbackText(voicePreview.feedback, sessionOverride);

  const hasSession = Boolean(session);

  const handleSelectVoice = (targetEngine, voiceId) => {
    if (session && session.actions && typeof session.actions.selectSettingsVoice === "function") {
      session.actions.selectSettingsVoice(targetEngine, voiceId);
    }
  };

  const handleRetryCatalog = () => {
    if (session && session.actions && typeof session.actions.ensureVoiceCatalogLoaded === "function") {
      const p = session.actions.ensureVoiceCatalogLoaded(voiceLibrary.engine, { force: true });
      if (p && typeof p.catch === "function") p.catch(() => {});
    }
  };

  const handleRetryOmniDetail = () => {
    if (
      omniDetail.voiceId &&
      session &&
      session.actions &&
      typeof session.actions.ensureOmniVoiceDetailLoaded === "function"
    ) {
      const p = session.actions.ensureOmniVoiceDetailLoaded(omniDetail.voiceId, { force: true });
      if (p && typeof p.catch === "function") p.catch(() => {});
    }
  };

  const previewBtnDisabled = hasSession ? Boolean(voicePreview.buttonDisabled) : true;
  const omniAddDisabled = hasSession ? Boolean(voiceLibrary.omniActionsDisabled) : false;
  const omniEditDisabled = hasSession ? !omniDetail.canEdit : true;
  const omniDeleteDisabled = hasSession ? !omniDetail.canDelete : true;

  return (
    <div
      id="settings-voice-library-block"
      className="ffmpeg-block settings-voice-library-block"
      role="region"
      aria-labelledby="settings-voice-library-heading"
    >
      <div className="ffmpeg-head settings-voice-library-head flex flex-wrap items-start justify-between">
        <div className="omni-voices-block-copy">
          <h3 id="settings-voice-library-heading" className="sub-heading" data-i18n={hasSession ? undefined : ""}>
            {hasSession ? t(voiceLibrary.heading) : t("Thư viện giọng đọc")}
          </h3>
          <p id="settings-voice-library-summary" className="modal-note" data-i18n={hasSession ? undefined : ""}>
            {hasSession ? t(voiceLibrary.summary) : t("Chọn giọng đọc trong danh sách rồi bấm Nghe thử.")}
          </p>
        </div>
        <div className="ffmpeg-actions settings-voice-library-actions inline-flex items-center gap-2">
          <span
            id="settings-voice-library-count"
            className="field-badge"
            hidden={!hasSession || voiceLibrary.countHidden}
          >
            {hasSession && !voiceLibrary.countHidden ? voiceLibrary.countText : ""}
          </span>
          <div
            id="settings-omni-voices-block"
            className="omni-voices-inline-actions"
            hidden={!hasSession || !voiceLibrary.isOmni}
          >
            <sakuga-studio-button
              variant="secondary"
              size="sm"
              sfx="none"
              disabled={omniAddDisabled || undefined}
            >
              <button
                id="settings-omni-add-voice-btn"
                type="button"
                disabled={omniAddDisabled}
                data-i18n=""
                {...bindStudioControlProps(voiceOmniEvents, "settingsOmniAddVoiceBtn")}
              >
                {t("Thêm giọng")}
              </button>
            </sakuga-studio-button>
            <sakuga-studio-button
              variant="secondary"
              size="sm"
              sfx="none"
              disabled={omniAddDisabled || undefined}
            >
              <button
                id="settings-omni-batch-voice-btn"
                type="button"
                disabled={omniAddDisabled}
                data-i18n=""
                {...bindStudioControlProps(voiceOmniEvents, "settingsOmniBatchVoiceBtn")}
              >
                {t("Thêm nhiều giọng")}
              </button>
            </sakuga-studio-button>
          </div>
          <sakuga-studio-button
            variant="secondary"
            size="sm"
            sfx="none"
            disabled={previewBtnDisabled || undefined}
          >
            <button
              id="settings-voice-preview-btn"
              type="button"
              disabled={previewBtnDisabled}
              aria-busy={hasSession ? (voicePreview.buttonBusy ? "true" : "false") : undefined}
              aria-label={hasSession && voicePreview.buttonAriaLabel ? voicePreview.buttonAriaLabel : undefined}
              data-i18n={hasSession ? undefined : ""}
              {...bindStudioControlProps(settingsEvents, "settingsVoicePreviewBtn")}
            >
              {hasSession ? t(voicePreview.buttonText) : t("Nghe thử")}
            </button>
          </sakuga-studio-button>
        </div>
      </div>

      <div
        id="settings-omni-voices-feedback"
        className={hasSession && omniVoicesFeedbackText ? inlineFeedbackClassName(omniVoicesFeedback) : "inline-feedback"}
        role="status"
        aria-live="polite"
        hidden={!hasSession || !omniVoicesFeedbackText}
      >
        {hasSession ? omniVoicesFeedbackText : ""}
      </div>

      <div
        id="settings-voice-library-state"
        className={hasSession ? voiceLibrary.stateClassName : "settings-voice-library-state"}
        role="status"
        aria-live="polite"
        hidden={!hasSession || !voiceLibrary.stateVisible}
      >
        {hasSession && voiceLibrary.stateVisible ? (
          <SettingsVoiceLibraryState
            message={voiceLibrary.stateMessage}
            showRetry={Boolean(voiceLibrary.showRetry)}
            retryLabel={voiceLibrary.retryLabel}
            onRetry={handleRetryCatalog}
          />
        ) : null}
      </div>

      <div
        id="settings-voice-library-list"
        className="settings-voice-list"
        role="listbox"
        aria-labelledby="settings-voice-library-heading"
        aria-label={hasSession && voiceLibrary.listAriaLabel ? voiceLibrary.listAriaLabel : undefined}
        hidden={!hasSession || !voiceLibrary.listVisible}
        {...bindStudioControlProps(settingsEvents, "settingsVoiceLibraryList")}
      >
        {hasSession && voiceLibrary.listVisible ? (
          <SettingsVoiceCatalogList
            engine={voiceLibrary.engine}
            voices={voiceLibrary.voices}
            selectedVoiceId={voiceLibrary.selectedVoiceId}
            onSelectVoice={handleSelectVoice}
          />
        ) : null}
      </div>

      <div
        id="settings-omni-voice-detail"
        className="settings-omni-voice-detail"
        role="region"
        aria-labelledby="settings-omni-detail-heading"
        hidden={!hasSession || !omniDetail.visible}
      >
        <div className="settings-omni-detail-head">
          <div className="settings-omni-detail-title-group">
            <h4 id="settings-omni-detail-heading" className="settings-omni-detail-title">
              {hasSession && omniDetail.visible ? omniDetail.heading : ""}
            </h4>
            <span
              id="settings-omni-detail-lang"
              className="settings-omni-detail-langs"
              title={hasSession && !omniDetail.langHidden && omniDetail.langTitle ? omniDetail.langTitle : undefined}
              hidden={!hasSession || omniDetail.langHidden}
            >
              {hasSession && !omniDetail.langHidden
                ? (Array.isArray(omniDetail.langTags) && omniDetail.langTags.length > 0
                  ? omniDetail.langTags.map((tag) => (
                      <span
                        key={tag.code}
                        className="settings-omni-detail-lang-chip"
                        data-lang={tag.code}
                        title={tag.code}
                      >
                        {tag.label}
                      </span>
                    ))
                  : omniDetail.lang)
                : null}
            </span>
          </div>
          <div className="settings-omni-detail-actions">
            <sakuga-studio-button
              variant="secondary"
              size="sm"
              sfx="none"
              disabled={omniEditDisabled || undefined}
            >
              <button
                id="settings-omni-edit-voice-btn"
                type="button"
                disabled={omniEditDisabled}
                aria-label={hasSession && omniDetail.editAriaLabel ? omniDetail.editAriaLabel : undefined}
                data-i18n={hasSession ? undefined : ""}
                {...bindStudioControlProps(voiceOmniEvents, "settingsOmniEditVoiceBtn")}
              >
                {hasSession ? t(omniDetail.editLabel) : t("Sửa giọng")}
              </button>
            </sakuga-studio-button>
            <sakuga-studio-button
              variant="secondary"
              size="sm"
              sfx="none"
              className="danger-action"
              disabled={omniDeleteDisabled || undefined}
            >
              <button
                id="settings-omni-delete-voice-btn"
                className="danger-confirm-btn"
                type="button"
                disabled={omniDeleteDisabled}
                aria-label={hasSession && omniDetail.deleteAriaLabel ? omniDetail.deleteAriaLabel : undefined}
                data-i18n={hasSession ? undefined : ""}
                {...bindStudioControlProps(voiceOmniEvents, "settingsOmniDeleteVoiceBtn")}
              >
                {hasSession ? t(omniDetail.deleteLabel) : t("Xóa giọng")}
              </button>
            </sakuga-studio-button>
          </div>
        </div>
        <div
          id="settings-omni-detail-state"
          className={hasSession ? omniDetail.stateClassName : "settings-omni-detail-state"}
          role="status"
          aria-live="polite"
          hidden={!hasSession || !omniDetail.stateVisible}
        >
          {hasSession && omniDetail.stateVisible ? (
            <SettingsOmniDetailState
              mode={omniDetail.stateMode}
              message={omniDetail.stateMessage}
              retryLabel={omniDetail.retryLabel}
              onRetry={handleRetryOmniDetail}
            />
          ) : null}
        </div>
        <div
          id="settings-omni-detail-samples"
          className="settings-omni-detail-samples"
          hidden={!hasSession || !omniDetail.samplesVisible}
        >
          {hasSession && omniDetail.samplesVisible ? (
            <SettingsOmniSampleChips chips={omniDetail.chips} />
          ) : null}
        </div>
        <p
          id="settings-omni-detail-note"
          className="field-hint settings-omni-detail-note"
          hidden={!hasSession || !omniDetail.noteVisible}
        >
          {hasSession && omniDetail.noteVisible ? omniDetail.noteText : ""}
        </p>
      </div>

      <div
        id="settings-voice-preview-player"
        className="settings-voice-preview-player"
        hidden={!hasSession || !voicePreview.playerVisible}
      >
        <div className="settings-voice-preview-head">
          <span id="settings-voice-preview-now" className="settings-voice-preview-now">
            {hasSession && voicePreview.playerVisible ? voicePreview.nowText : ""}
          </span>
          <button
            id="settings-voice-preview-stop-btn"
            className="settings-voice-stop-btn"
            type="button"
            data-i18n={hasSession ? undefined : ""}
            {...bindStudioControlProps(settingsEvents, "settingsVoicePreviewStopBtn")}
          >
            {hasSession ? t(voicePreview.stopText) : t("Dừng")}
          </button>
        </div>
        <div id="settings-voice-preview-audio-slot" className="settings-voice-preview-audio-slot">
          {hasSession && voicePreview.audioUrl && voicePreview.audioHandlers ? (
            <SettingsVoicePreviewAudio
              audioUrl={voicePreview.audioUrl}
              ariaLabel={voicePreview.audioAriaLabel}
              audioRef={voicePreview.audioHandlers.audioRef}
              onEnded={voicePreview.audioHandlers.onEnded}
              onError={voicePreview.audioHandlers.onError}
              onPlay={voicePreview.audioHandlers.onPlay}
              onPause={voicePreview.audioHandlers.onPause}
            />
          ) : null}
        </div>
      </div>

      <div
        id="settings-voice-preview-feedback"
        className={hasSession && previewFeedbackText ? inlineFeedbackClassName(voicePreview.feedback) : "inline-feedback"}
        role={hasSession ? (voicePreview.feedbackRole || "status") : "status"}
        aria-live="polite"
        hidden={!hasSession || !previewFeedbackText}
      >
        {hasSession ? previewFeedbackText : ""}
      </div>
    </div>
  );
}
