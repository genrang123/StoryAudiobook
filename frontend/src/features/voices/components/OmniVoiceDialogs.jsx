import React from "react";
import { bindStudioControlProps, useVoiceAndOmniEvents } from "../../studio/StudioEvents.jsx";
import { DialogPrimaryNeutralOptions } from "./DialogVoice.jsx";
import { OmniLanguageTagPicker } from "./OmniLanguageTagPicker.jsx";
import {
  composeRefs,
  useFeedbackText,
  useSettingsPresentation,
  useSettingsSession,
  useSyncedControlChecked,
  useSyncedControlValue,
} from "../../settings/presentation/index.js";
import { useI18n, useLocalizedRootRef } from "../../../i18n/index.jsx";

const OMNI_AUDIO_ACCEPT = ".wav,.mp3,.m4a,.flac,.ogg,audio/wav,audio/mpeg,audio/mp4,audio/flac,audio/ogg";

const OPTIONAL_EMOTION_FIELDS = [
  { emotion: "happy", label: "Vui" },
  { emotion: "sad", label: "Buồn" },
  { emotion: "angry", label: "Giận" },
];

function OmniOptionalEmotionField({ emotion, label }) {
  const { t } = useI18n();
  const voiceEvents = useVoiceAndOmniEvents();
  const session = useSettingsSession();
  const omni = useSettingsPresentation((snap) => snap.omniAddVoiceDialog);

  const hasSession = Boolean(session);
  const busy = Boolean(hasSession && omni.busy);
  const row = omni.optionalRows[emotion];
  const fileStatus = omni.fileStatuses[emotion];
  const removeProps = bindStudioControlProps(voiceEvents.omniVoiceRemoveChecks, emotion);
  const removeSyncRef = useSyncedControlChecked(
    row.removeChecked,
    hasSession ? row.removeSyncSeq : 0,
    { disabled: hasSession ? Boolean(busy || row.removeDisabled) : undefined },
  );

  const inputId = `omni-voice-file-${emotion}`;
  const statusId = `omni-voice-file-status-${emotion}`;

  return (
    <div className="omni-file-field" data-emotion={emotion}>
      <div className="omni-file-head flex min-w-0 flex-wrap items-center justify-between">
        <div className="omni-file-label-group inline-flex min-w-0 flex-wrap items-center">
          <label className="field-label omni-file-label" htmlFor={inputId} data-i18n="">
            {t(label)}
          </label>
          <span
            id={`omni-voice-badge-${emotion}`}
            className="omni-field-badge"
            data-i18n={hasSession ? undefined : ""}
          >
            {hasSession ? t(omni.optionalBadgeText) : t("Tùy chọn")}
          </span>
        </div>
        <div className="omni-file-head-right inline-flex max-w-full min-w-0 flex-wrap items-center">
          <span
            id={statusId}
            className={hasSession ? fileStatus.className : "omni-file-status"}
            data-i18n={hasSession ? undefined : ""}
          >
            {hasSession ? t(fileStatus.text) : t("Chưa chọn tệp âm thanh")}
          </span>
          <button
            id={`omni-voice-clear-${emotion}`}
            className="omni-file-clear-btn"
            type="button"
            hidden={!hasSession || fileStatus.clearHidden}
            disabled={Boolean(hasSession && (busy || fileStatus.clearDisabled))}
            aria-label={hasSession && fileStatus.clearAriaLabel ? fileStatus.clearAriaLabel : undefined}
            data-i18n={hasSession ? undefined : ""}
            {...bindStudioControlProps(voiceEvents.omniVoiceClearBtns, emotion)}
          >
            {hasSession ? t(fileStatus.clearLabel) : t("Bỏ chọn")}
          </button>
        </div>
      </div>
      <div
        id={`omni-voice-existing-row-${emotion}`}
        className="omni-existing-row"
        hidden={!hasSession || row.existingRowHidden}
      >
        <span id={`omni-voice-existing-${emotion}`} className="omni-existing-info">
          {hasSession ? row.existingText : ""}
        </span>
        <label
          id={`omni-voice-remove-wrap-${emotion}`}
          className="omni-remove-toggle"
          hidden={!hasSession || row.removeWrapHidden}
        >
          <input
            id={`omni-voice-remove-${emotion}`}
            type="checkbox"
            name={`remove_${emotion}`}
            disabled={Boolean(hasSession && (busy || row.removeDisabled))}
            {...removeProps}
            ref={composeRefs(removeProps.ref, removeSyncRef)}
          />
          <span data-i18n="">{t("Gỡ mẫu hiện có")}</span>
        </label>
      </div>
      <input
        id={inputId}
        className="omni-file-input"
        type="file"
        name={emotion}
        accept={OMNI_AUDIO_ACCEPT}
        aria-describedby={`${statusId} omni-add-voice-help`}
        disabled={busy}
        {...bindStudioControlProps(voiceEvents.omniVoiceFiles, emotion)}
      />
    </div>
  );
}

export function OmniAddVoiceDialog() {
  const { t, locale } = useI18n();
  const voiceEvents = useVoiceAndOmniEvents();
  const session = useSettingsSession();
  const omni = useSettingsPresentation((snap) => snap.omniAddVoiceDialog);
  const errorText = useFeedbackText(omni.error);

  const hasSession = Boolean(session);
  const busy = Boolean(hasSession && omni.busy);
  const neutralStatus = omni.fileStatuses.neutral;

  const dialogProps = bindStudioControlProps(voiceEvents, "omniAddVoiceDialog");
  const dialogRef = useLocalizedRootRef(dialogProps.ref);

  const nameProps = bindStudioControlProps(voiceEvents, "omniVoiceName");
  const nameSyncRef = useSyncedControlValue(omni.nameInitial, hasSession ? omni.nameSyncSeq : 0, {
    disabled: hasSession ? omni.busy : undefined,
  });

  const primaryNeutralProps = bindStudioControlProps(voiceEvents, "omniVoicePrimaryNeutral");
  const primaryNeutralSyncRef = useSyncedControlValue(
    omni.primaryNeutralValue,
    hasSession ? omni.primaryNeutralSyncSeq : 0,
    { disabled: hasSession ? omni.primaryNeutralDisabled : undefined },
  );

  const switchBatchDisabled = Boolean(hasSession && omni.switchBatchDisabled);
  const cancelDisabled = Boolean(hasSession && omni.cancelDisabled);
  const submitDisabled = Boolean(hasSession && omni.submitDisabled);

  return (
    <dialog
      id="omni-add-voice-dialog"
      className="modal-dialog modal-omni-voice"
      data-mode={hasSession ? omni.mode : "create"}
      aria-labelledby="omni-add-voice-title"
      aria-describedby="omni-add-voice-desc"
      {...dialogProps}
      ref={dialogRef}
    >
      <form
        id="omni-add-voice-form"
        className="modal-form flex flex-col"
        noValidate
        aria-busy={hasSession ? (busy ? "true" : "false") : undefined}
        {...bindStudioControlProps(voiceEvents, "omniAddVoiceForm")}
      >
        <header className="modal-header shrink-0">
          <h2
            id="omni-add-voice-title"
            className="modal-title"
            data-i18n={hasSession ? undefined : ""}
          >
            {hasSession ? t(omni.title) : t("Thêm giọng OmniVoice")}
          </h2>
          <p
            id="omni-add-voice-desc"
            className="modal-subtitle"
            data-i18n={hasSession ? undefined : ""}
          >
            {hasSession
              ? t(omni.desc)
              : t("Đặt tên và chọn 1–8 tệp Trung tính (tệp đầu làm giọng chính). Vui, Buồn, Giận là tùy chọn và sẽ dùng Trung tính nếu để trống.")}
          </p>
        </header>
        <div className="modal-body flex min-h-0 flex-1 flex-col overflow-y-auto">
          <div className="form-field flex min-w-0 flex-col">
            <label className="field-label" htmlFor="omni-voice-name" data-i18n="">
              {t("Tên giọng đọc")}
            </label>
            <input
              id="omni-voice-name"
              className="studio-text-input"
              type="text"
              name="name"
              placeholder={t("Ví dụ: Minh Anh")}
              data-i18n-attrs="placeholder"
              autoComplete="off"
              maxLength={80}
              required
              disabled={busy}
              {...nameProps}
              ref={composeRefs(nameProps.ref, nameSyncRef)}
            />
          </div>

          <OmniLanguageTagPicker
            id="omni-supported-languages"
            label={t("Ngôn ngữ hỗ trợ")}
            badgeText={t("Bắt buộc")}
            badgeRequired={true}
            hint={t("Chọn ít nhất 1 ngôn ngữ mà giọng này sẽ đọc.")}
            selectedLanguages={hasSession ? omni.supportedLanguages : []}
            disabled={busy}
            annotateI18n={!hasSession}
            t={t}
            locale={locale}
            onToggleLanguage={voiceEvents && voiceEvents.onToggleOmniLanguage}
          />

          <div className="omni-emotion-list" role="group" aria-labelledby="omni-add-voice-help">
            <p
              id="omni-add-voice-help"
              className="field-hint omni-add-voice-help"
              data-i18n={hasSession ? undefined : ""}
            >
              {hasSession
                ? t(omni.help)
                : t("Hỗ trợ WAV (và MP3, M4A, FLAC, OGG khi có FFmpeg), mỗi tệp 1–20 giây.")}
            </p>

            <div className="omni-file-field" data-emotion="neutral">
              <div className="omni-file-head flex min-w-0 flex-wrap items-center justify-between">
                <div className="omni-file-label-group inline-flex min-w-0 flex-wrap items-center">
                  <label className="field-label omni-file-label" htmlFor="omni-voice-file-neutral" data-i18n="">
                    {t("Trung tính")}
                  </label>
                  <span
                    id="omni-voice-badge-neutral"
                    className={
                      hasSession
                        ? `omni-field-badge${omni.neutralBadgeRequired ? " is-required" : ""}`
                        : "omni-field-badge is-required"
                    }
                    data-i18n={hasSession ? undefined : ""}
                  >
                    {hasSession ? t(omni.neutralBadgeText) : t("Bắt buộc")}
                  </span>
                </div>
                <div className="omni-file-head-right inline-flex max-w-full min-w-0 flex-wrap items-center">
                  <span
                    id="omni-voice-file-status-neutral"
                    className={hasSession ? neutralStatus.className : "omni-file-status"}
                    data-i18n={hasSession ? undefined : ""}
                  >
                    {hasSession ? t(neutralStatus.text) : t("Chưa chọn tệp âm thanh")}
                  </span>
                  <button
                    id="omni-voice-clear-neutral"
                    className="omni-file-clear-btn"
                    type="button"
                    hidden={!hasSession || neutralStatus.clearHidden}
                    disabled={Boolean(hasSession && (busy || neutralStatus.clearDisabled))}
                    aria-label={hasSession && neutralStatus.clearAriaLabel ? neutralStatus.clearAriaLabel : undefined}
                    data-i18n={hasSession ? undefined : ""}
                    {...bindStudioControlProps(voiceEvents.omniVoiceClearBtns, "neutral")}
                  >
                    {hasSession ? t(neutralStatus.clearLabel) : t("Bỏ chọn")}
                  </button>
                </div>
              </div>
              <p
                id="omni-voice-existing-neutral"
                className="omni-existing-info"
                hidden={!hasSession || omni.existingNeutralHidden}
              >
                {hasSession ? omni.existingNeutralText : ""}
              </p>
              <div
                id="omni-voice-primary-neutral-wrap"
                className="omni-primary-neutral-wrap"
                hidden={!hasSession || omni.primaryNeutralHidden}
              >
                <label className="omni-primary-neutral-label" htmlFor="omni-voice-primary-neutral" data-i18n="">
                  {t("Mẫu Trung tính chính khi đọc")}
                </label>
                <select
                  id="omni-voice-primary-neutral"
                  className="omni-primary-neutral-select"
                  name="primary_neutral"
                  disabled={Boolean(hasSession && omni.primaryNeutralDisabled)}
                  {...primaryNeutralProps}
                  ref={composeRefs(primaryNeutralProps.ref, primaryNeutralSyncRef)}
                >
                  {hasSession && omni.primaryNeutralOptions.length > 0 ? (
                    <DialogPrimaryNeutralOptions options={omni.primaryNeutralOptions} />
                  ) : null}
                </select>
                <span
                  id="omni-voice-primary-neutral-hint"
                  className="field-hint"
                  hidden={!hasSession || omni.primaryNeutralHintHidden}
                >
                  {hasSession ? omni.primaryNeutralHint : ""}
                </span>
              </div>
              <input
                id="omni-voice-file-neutral"
                className="omni-file-input"
                type="file"
                name="neutral"
                accept={OMNI_AUDIO_ACCEPT}
                aria-describedby="omni-voice-file-status-neutral omni-add-voice-help"
                multiple
                required={hasSession ? omni.neutralRequired : true}
                disabled={busy}
                {...bindStudioControlProps(voiceEvents.omniVoiceFiles, "neutral")}
              />
            </div>

            {OPTIONAL_EMOTION_FIELDS.map((field) => (
              <OmniOptionalEmotionField key={field.emotion} emotion={field.emotion} label={field.label} />
            ))}
          </div>

          <div
            id="omni-add-voice-progress"
            className="omni-add-voice-progress"
            role="status"
            aria-live="polite"
            hidden={!hasSession || omni.progressHidden}
          >
            <progress
              className="tts-install-progress is-indeterminate"
              aria-label={t("Đang lưu giọng OmniVoice trong thư viện cục bộ")}
              data-i18n-attrs="aria-label"
            ></progress>
            <span id="omni-add-voice-progress-text" className="omni-add-voice-progress-text">
              {hasSession ? omni.progressText : ""}
            </span>
          </div>

          <div
            id="omni-add-voice-feedback"
            className="inline-feedback tone-error"
            role="alert"
            hidden={!hasSession || !errorText}
          >
            {hasSession ? errorText : ""}
          </div>
        </div>
        <footer className="modal-footer modal-footer-omni-create flex shrink-0 flex-wrap items-center justify-between gap-2">
          <sakuga-studio-button
            id="omni-add-switch-batch-wrap"
            className="omni-switch-batch-wrap"
            variant="secondary"
            size="sm"
            sfx="none"
            hidden={Boolean(hasSession && omni.switchBatchHidden)}
            disabled={switchBatchDisabled || undefined}
          >
            <button
              id="omni-add-switch-batch-btn"
              type="button"
              disabled={switchBatchDisabled}
              data-i18n=""
              {...bindStudioControlProps(voiceEvents, "omniAddSwitchBatchBtn")}
            >
              {t("Thêm nhiều giọng")}
            </button>
          </sakuga-studio-button>
          <div className="omni-modal-footer-actions ml-auto inline-flex flex-wrap items-center justify-end gap-2">
            <sakuga-studio-button
              variant="secondary"
              sfx="none"
              disabled={cancelDisabled || undefined}
            >
              <button
                id="omni-add-voice-cancel-btn"
                type="button"
                disabled={cancelDisabled}
                data-i18n=""
                {...bindStudioControlProps(voiceEvents, "omniAddVoiceCancelBtn")}
              >
                {t("Hủy")}
              </button>
            </sakuga-studio-button>
            <sakuga-studio-button
              variant="primary"
              sfx="none"
              disabled={submitDisabled || undefined}
            >
              <button
                id="omni-add-voice-submit-btn"
                type="submit"
                disabled={submitDisabled}
                data-i18n={hasSession ? undefined : ""}
              >
                {hasSession ? t(omni.submitText) : t("Thêm giọng")}
              </button>
            </sakuga-studio-button>
          </div>
        </footer>
      </form>
    </dialog>
  );
}

export function OmniDeleteVoiceDialog() {
  const { t } = useI18n();
  const voiceEvents = useVoiceAndOmniEvents();
  const session = useSettingsSession();
  const del = useSettingsPresentation((snap) => snap.omniDeleteVoiceDialog);
  const errorText = useFeedbackText(del.error);

  const hasSession = Boolean(session);
  const busy = Boolean(hasSession && del.busy);
  const cancelDisabled = Boolean(hasSession && del.cancelDisabled);
  const confirmDisabled = Boolean(hasSession && del.confirmDisabled);
  const dialogProps = bindStudioControlProps(voiceEvents, "omniDeleteVoiceDialog");
  const dialogRef = useLocalizedRootRef(dialogProps.ref);

  return (
    <dialog
      id="omni-delete-voice-dialog"
      className="modal-dialog modal-compact"
      aria-labelledby="omni-delete-voice-title"
      aria-describedby="omni-delete-voice-desc"
      {...dialogProps}
      ref={dialogRef}
    >
      <form
        id="omni-delete-voice-form"
        className="modal-form flex flex-col"
        noValidate
        aria-busy={hasSession ? (busy ? "true" : "false") : undefined}
        {...bindStudioControlProps(voiceEvents, "omniDeleteVoiceForm")}
      >
        <header className="modal-header shrink-0">
          <h2 id="omni-delete-voice-title" className="modal-title" data-i18n="">
            {t("Xóa giọng OmniVoice")}
          </h2>
        </header>
        <div className="modal-body flex min-h-0 flex-1 flex-col overflow-y-auto">
          <p id="omni-delete-voice-desc" className="modal-copy" data-i18n="">
            {t("Xóa giọng mẫu này khỏi thư viện OmniVoice? Giọng đang được dùng trong dự án sẽ không bị xóa.")}
          </p>
          <div className="delete-target-box">
            <span className="delete-target-label" data-i18n="">
              {t("Giọng sẽ bị xóa")}
            </span>
            <p id="omni-delete-voice-name" className="delete-target-name">
              {hasSession ? del.name : ""}
            </p>
            <p
              id="omni-delete-voice-meta"
              className="delete-target-meta"
              hidden={!hasSession || del.metaHidden}
            >
              {hasSession && !del.metaHidden ? del.metaText : ""}
            </p>
          </div>
          <div
            id="omni-delete-voice-feedback"
            className="inline-feedback tone-error"
            role="alert"
            hidden={!hasSession || !errorText}
          >
            {hasSession ? errorText : ""}
          </div>
        </div>
        <footer className="modal-footer flex shrink-0 items-center justify-end gap-2">
          <sakuga-studio-button
            variant="secondary"
            sfx="none"
            disabled={cancelDisabled || undefined}
          >
            <button
              id="omni-delete-voice-cancel-btn"
              type="button"
              disabled={cancelDisabled}
              data-i18n=""
              {...bindStudioControlProps(voiceEvents, "omniDeleteVoiceCancelBtn")}
            >
              {t("Hủy")}
            </button>
          </sakuga-studio-button>
          <sakuga-studio-button
            variant="secondary"
            sfx="none"
            className="danger-action"
            disabled={confirmDisabled || undefined}
          >
            <button
              id="omni-delete-voice-confirm-btn"
              className="danger-confirm-btn"
              type="submit"
              disabled={confirmDisabled}
              data-i18n={hasSession ? undefined : ""}
            >
              {hasSession ? t(del.confirmText) : t("Xóa giọng")}
            </button>
          </sakuga-studio-button>
        </footer>
      </form>
    </dialog>
  );
}
