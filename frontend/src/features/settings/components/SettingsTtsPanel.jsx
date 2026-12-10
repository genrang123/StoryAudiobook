import React from "react";
import { bindStudioControlProps, useSettingsEvents } from "../../studio/StudioEvents.jsx";
import {
  SettingsInstallSlot,
  SettingsVoiceLibrarySection,
  composeRefs,
  inlineFeedbackClassName,
  statePillClassName,
  useFeedbackText,
  useSettingsPresentation,
  useSettingsSession,
  useSyncedControlValue,
  useSyncedDetailsOpen,
} from "../presentation/index.js";
import { useI18n, useLocalizedSakugaSelectRef } from "../../../i18n/index.jsx";

const TTS_ENGINE_OPTIONS = [
  { value: "vieneu", label: "VieNeu (tiếng Việt v3 Turbo)", i18n: true },
  { value: "omnivoice", label: "OmniVoice", i18n: false },
  { value: "kokoro", label: "Kokoro ONNX", i18n: false },
  { value: "espeak", label: "eSpeak NG (CPU · tiếng Anh Mỹ / Quan thoại)", i18n: true },
  { value: "supertonic", label: "Supertonic 3 (CPU · tiếng Anh)", i18n: true },
];

const TTS_DEVICE_OPTIONS = [
  { value: "cpu", label: "CPU (ổn định)" },
  { value: "cuda", label: "CUDA (GPU NVIDIA)" },
];

export function SettingsTtsPanel() {
  const { t } = useI18n();
  const settingsEvents = useSettingsEvents();
  const session = useSettingsSession();
  const page = useSettingsPresentation((snap) => snap.page);
  const tts = useSettingsPresentation((snap) => snap.tts);

  const detectBundleText = useFeedbackText(tts.detectBundleFeedback);
  const probeTtsText = useFeedbackText(tts.probeTtsFeedback);
  const probeFfmpegText = useFeedbackText(tts.probeFfmpegFeedback);

  const hasSession = Boolean(session);
  const panelHidden = hasSession ? page.tab !== "tts" : true;
  const busy = Boolean(hasSession && page.busy);

  const ttsEngineProps = bindStudioControlProps(settingsEvents, "settingsTtsEngine");
  const ttsPythonProps = bindStudioControlProps(settingsEvents, "settingsTtsPython");
  const ttsModelProps = bindStudioControlProps(settingsEvents, "settingsTtsModel");
  const ttsHfCacheProps = bindStudioControlProps(settingsEvents, "settingsTtsHfCache");
  const ttsDeviceProps = bindStudioControlProps(settingsEvents, "settingsTtsDevice");

  const engineSyncRef = useSyncedControlValue(tts.engine, hasSession ? tts.engineSyncSeq : 0);
  const pythonSyncRef = useSyncedControlValue(tts.values.python, hasSession ? tts.fieldsSyncSeq : 0);
  const modelSyncRef = useSyncedControlValue(tts.values.model, hasSession ? tts.fieldsSyncSeq : 0);
  const hfCacheSyncRef = useSyncedControlValue(
    tts.values.hfCache,
    hasSession ? tts.fieldsSyncSeq : 0,
    { disabled: hasSession ? tts.hfCacheDisabled : undefined },
  );
  const deviceSyncRef = useSyncedControlValue(
    tts.values.device,
    hasSession ? tts.fieldsSyncSeq : 0,
    { disabled: hasSession ? tts.deviceDisabled : undefined },
  );
  const localizedTtsEngineRef = useLocalizedSakugaSelectRef(
    composeRefs(ttsEngineProps.ref, engineSyncRef),
  );
  const localizedTtsDeviceRef = useLocalizedSakugaSelectRef(
    composeRefs(ttsDeviceProps.ref, deviceSyncRef),
  );
  const advancedDetailsRef = useSyncedDetailsOpen(
    tts.advancedOpen,
    hasSession ? tts.advancedOpenSeq : 0,
  );

  return (
    <section
      id="settings-panel-tts"
      className="settings-panel"
      role="tabpanel"
      data-panel="tts"
      aria-labelledby="settings-tab-tts"
      hidden={panelHidden}
    >
      <div id="settings-tts-status-row" className="inline-status-bar">
        <span
          id="settings-tts-pill"
          className={hasSession ? statePillClassName(tts.pillState) : "state-pill"}
          data-i18n={hasSession ? undefined : ""}
        >
          {hasSession ? t(tts.pillLabel) : t("Chưa kiểm tra")}
        </span>
        <span id="settings-tts-detail" className="inline-status-text">
          {hasSession ? tts.detail : ""}
        </span>
      </div>

      <div className="form-grid flex flex-col gap-3">
        <div className="form-field flex min-w-0 flex-col">
          <label className="field-label" htmlFor="settings-bundle-folder" data-i18n="">
            {t("Thư mục bộ giọng (tự nhận diện)")}
          </label>
          <div className="input-action-row grid items-center gap-2">
            <sakuga-input
              id="settings-bundle-folder"
              type="text"
              aria-label={t("Thư mục bộ giọng (tự nhận diện)")}
              placeholder={t("Ví dụ: D:\\StoryAudiobook\\runtime")}
              data-i18n-attrs="aria-label,placeholder"
              autocomplete="off"
            ></sakuga-input>
            <sakuga-studio-button variant="secondary" sfx="none" disabled={busy || undefined}>
              <button
                id="settings-detect-bundle-btn"
                type="button"
                disabled={busy}
                data-i18n=""
                {...bindStudioControlProps(settingsEvents, "settingsDetectBundleBtn")}
              >
                {t("Tự nhận diện")}
              </button>
            </sakuga-studio-button>
          </div>
          <div
            id="settings-detect-bundle-result"
            className={hasSession && detectBundleText ? inlineFeedbackClassName(tts.detectBundleFeedback) : "inline-feedback"}
            role="status"
            aria-live="polite"
            hidden={!hasSession || !detectBundleText}
          >
            {hasSession ? detectBundleText : ""}
          </div>
        </div>

        <div className="form-field flex min-w-0 flex-col">
          <label className="field-label" htmlFor="settings-tts-engine" data-i18n="">
            {t("Bộ đọc offline")}
          </label>
          <div className="input-action-row grid items-center gap-2">
            <sakuga-select
              id="settings-tts-engine"
              label={t("Bộ đọc offline")}
              data-i18n-attrs="label"
              value="vieneu"
              {...ttsEngineProps}
              ref={localizedTtsEngineRef}
            >
              {TTS_ENGINE_OPTIONS.map((opt) =>
                opt.i18n ? (
                  <option key={opt.value} value={opt.value} data-i18n="">
                    {t(opt.label)}
                  </option>
                ) : (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ),
              )}
            </sakuga-select>
            <sakuga-studio-button variant="secondary" sfx="none" disabled={busy || undefined}>
              <button
                id="settings-probe-tts-btn"
                type="button"
                disabled={busy}
                data-i18n=""
                {...bindStudioControlProps(settingsEvents, "settingsProbeTtsBtn")}
              >
                {t("Kiểm tra bộ đọc")}
              </button>
            </sakuga-studio-button>
          </div>
          <span id="settings-tts-guidance" className="field-hint">
            {hasSession ? tts.guidance : ""}
          </span>
          <span
            id="settings-tts-license-note"
            className="field-hint settings-tts-license-note"
            hidden={!hasSession || tts.licenseNoteHidden}
          >
            <span data-i18n="">
              {t("Xuất bản thương mại với Supertonic 3 (chỉ tiếng Anh, áp dụng cho giọng mẫu đăng ký, không gồm mọi tệp thủ công hay Quan thoại) phải công bố rõ bản đọc do máy tạo (OpenRAIL mục (e)).")}
            </span>{" "}
            <a
              id="settings-tts-license-link"
              className="inline-license-link"
              href="https://huggingface.co/Supertone/supertonic-3/blob/3cadd1ee6394adea1bd021217a0e650ede09a323/LICENSE"
              target="_blank"
              rel="noopener noreferrer"
              data-i18n=""
            >
              {t("Giấy phép OpenRAIL")}
            </a>
          </span>
          <div
            id="settings-probe-tts-result"
            className={hasSession && probeTtsText ? inlineFeedbackClassName(tts.probeTtsFeedback) : "inline-feedback"}
            role="status"
            aria-live="polite"
            hidden={!hasSession || !probeTtsText}
          >
            {hasSession ? probeTtsText : ""}
          </div>
        </div>

        <SettingsInstallSlot slotKey="settings" id="settings-tts-install" />
      </div>

      <SettingsVoiceLibrarySection />

      <div className="ffmpeg-block">
        <div className="ffmpeg-head flex flex-wrap items-start justify-between">
          <div>
            <h3 className="sub-heading" data-i18n="">
              {t("FFmpeg (xuất MP3 từ PATH)")}
            </h3>
            <p id="settings-ffmpeg-detail" className="modal-note">
              {hasSession ? tts.ffmpeg.detail : ""}
            </p>
          </div>
          <div className="ffmpeg-actions inline-flex items-center gap-2">
            <span
              id="settings-ffmpeg-pill"
              className={hasSession ? statePillClassName(tts.ffmpeg.pillState) : "state-pill"}
              data-i18n={hasSession ? undefined : ""}
            >
              {hasSession ? t(tts.ffmpeg.pillLabel) : t("Chưa kiểm tra")}
            </span>
            <sakuga-studio-button
              variant="secondary"
              size="sm"
              sfx="none"
              disabled={busy || undefined}
            >
              <button
                id="settings-probe-ffmpeg-btn"
                type="button"
                disabled={busy}
                data-i18n=""
                {...bindStudioControlProps(settingsEvents, "settingsProbeFfmpegBtn")}
              >
                {t("Kiểm tra FFmpeg")}
              </button>
            </sakuga-studio-button>
          </div>
        </div>
        <div
          id="settings-probe-ffmpeg-result"
          className={hasSession && probeFfmpegText ? inlineFeedbackClassName(tts.probeFfmpegFeedback) : "inline-feedback"}
          role="status"
          aria-live="polite"
          hidden={!hasSession || !probeFfmpegText}
        >
          {hasSession ? probeFfmpegText : ""}
        </div>
        <div
          id="settings-ffmpeg-install"
          className="install-guide"
          hidden={!hasSession || tts.ffmpeg.installHidden}
        >
          <p className="install-guide-title" data-i18n="">
            {t("Cài FFmpeg trên Windows:")}
          </p>
          <p className="install-guide-copy">
            <span data-i18n="">{t("Chạy")}</span>{" "}
            <code id="settings-ffmpeg-cmd" className="mono-code">
              {hasSession ? tts.ffmpeg.installCommand : "winget install Gyan.FFmpeg"}
            </code>{" "}
            <span data-i18n="">{t("rồi khởi động lại máy chủ web.")}</span>
          </p>
        </div>
      </div>

      <details id="settings-tts-advanced" className="advanced-group" ref={advancedDetailsRef}>
        <summary className="advanced-summary" data-i18n="">
          {t("Nâng cao: Python, thư mục mô hình và thiết bị")}
        </summary>
        <div className="advanced-body form-grid flex flex-col gap-3">
          <sakuga-input
            id="settings-tts-python"
            type="text"
            label={t("Tệp Python của bộ đọc")}
            placeholder={t("Ví dụ: D:\\StoryAudiobook\\runtime\\venv\\Scripts\\python.exe")}
            data-i18n-attrs="label,placeholder"
            autocomplete="off"
            {...ttsPythonProps}
            ref={composeRefs(ttsPythonProps.ref, pythonSyncRef)}
          ></sakuga-input>
          <sakuga-input
            id="settings-tts-model"
            type="text"
            label={t("Thư mục mô hình")}
            placeholder={t("Đường dẫn thư mục trọng số mô hình")}
            data-i18n-attrs="label,placeholder"
            autocomplete="off"
            {...ttsModelProps}
            ref={composeRefs(ttsModelProps.ref, modelSyncRef)}
          ></sakuga-input>
          <div id="settings-tts-hf-cache-row" hidden={Boolean(hasSession && tts.hfCacheHidden)}>
            <sakuga-input
              id="settings-tts-hf-cache"
              type="text"
              label={t("Thư mục đệm VieNeu (HF cache)")}
              placeholder={t("Ví dụ: D:\\StoryAudiobook\\runtime\\models")}
              data-i18n-attrs="label,placeholder"
              autocomplete="off"
              disabled={(hasSession && tts.hfCacheDisabled) || undefined}
              {...ttsHfCacheProps}
              ref={composeRefs(ttsHfCacheProps.ref, hfCacheSyncRef)}
            ></sakuga-input>
          </div>

          <div className="form-grid-2 grid gap-3">
            <div className="form-field flex min-w-0 flex-col">
              <label className="field-label" htmlFor="settings-tts-device" data-i18n="">
                {t("Thiết bị xử lý")}
              </label>
              <sakuga-select
                id="settings-tts-device"
                label={t("Thiết bị xử lý")}
                data-i18n-attrs="label"
                value="cpu"
                disabled={(hasSession && tts.deviceDisabled) || undefined}
                {...ttsDeviceProps}
                ref={localizedTtsDeviceRef}
              >
                {TTS_DEVICE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value} data-i18n="">
                    {t(opt.label)}
                  </option>
                ))}
              </sakuga-select>
            </div>

            <div className="form-field form-field-align-end flex min-w-0 flex-col justify-end">
              <sakuga-studio-button variant="secondary" sfx="none">
                <button
                  id="settings-tts-autodetect-btn"
                  type="button"
                  data-i18n=""
                  {...bindStudioControlProps(settingsEvents, "settingsTtsAutodetectBtn")}
                >
                  {t("Điền theo runtime mặc định")}
                </button>
              </sakuga-studio-button>
            </div>
          </div>
        </div>
      </details>
    </section>
  );
}
