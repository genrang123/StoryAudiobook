import React from "react";
import { bindStudioControlProps, useSettingsEvents } from "../../studio/StudioEvents.jsx";
import {
  composeRefs,
  inlineFeedbackClassName,
  statePillClassName,
  useFeedbackText,
  useSettingsPresentation,
  useSettingsSession,
  useSyncedChoiceRow,
  useSyncedControlChecked,
  useSyncedControlValue,
} from "../presentation/index.js";
import { useI18n, useLocalizedSakugaSelectRef } from "../../../i18n/index.jsx";

const RESPONSE_MODE_OPTIONS = [
  { value: "prompt", label: "prompt (tương thích rộng)" },
  { value: "json_schema", label: "json_schema (lược đồ chặt)" },
];

const REASONING_LEVEL_OPTIONS = [
  { value: "low", label: "low (nhanh, ít token)" },
  { value: "medium", label: "medium (cân bằng)" },
  { value: "high", label: "high (sâu hơn)" },
];

export function SettingsAiPanel() {
  const { t } = useI18n();
  const settingsEvents = useSettingsEvents();
  const session = useSettingsSession();
  const page = useSettingsPresentation((snap) => snap.page);
  const ai = useSettingsPresentation((snap) => snap.ai);
  const probeFeedbackText = useFeedbackText(ai.probeFeedback);

  const hasSession = Boolean(session);
  const panelHidden = hasSession ? page.tab !== "ai" : false;
  const probeBusy = Boolean(hasSession && page.busy);

  const scopeProjectProps = bindStudioControlProps(settingsEvents, "settingsScopeProject");
  const scopeGlobalProps = bindStudioControlProps(settingsEvents, "settingsScopeGlobal");
  const alsoGlobalProps = bindStudioControlProps(settingsEvents, "settingsAlsoGlobal");
  const baseUrlProps = bindStudioControlProps(settingsEvents, "settingsBaseUrl");
  const modelProps = bindStudioControlProps(settingsEvents, "settingsModel");
  const apiKeyProps = bindStudioControlProps(settingsEvents, "settingsApiKey");
  const clearApiKeyProps = bindStudioControlProps(settingsEvents, "settingsClearApiKey");
  const modeProps = bindStudioControlProps(settingsEvents, "settingsMode");
  const reasoningProps = bindStudioControlProps(settingsEvents, "settingsReasoning");
  const concurrencyProps = bindStudioControlProps(settingsEvents, "settingsConcurrency");
  const streamingProps = bindStudioControlProps(settingsEvents, "settingsStreaming");
  const inputRateProps = bindStudioControlProps(settingsEvents, "settingsInputRate");
  const outputRateProps = bindStudioControlProps(settingsEvents, "settingsOutputRate");

  const scopeProjectChecked = hasSession && ai.scope === "project";
  const scopeGlobalChecked = hasSession && ai.scope === "global";

  const scopeProjectCheckRef = useSyncedControlChecked(
    scopeProjectChecked,
    hasSession ? ai.formSyncSeq : 0,
  );
  const scopeProjectChoiceRef = useSyncedChoiceRow(scopeProjectChecked);
  const scopeGlobalCheckRef = useSyncedControlChecked(
    scopeGlobalChecked,
    hasSession ? ai.formSyncSeq : 0,
  );
  const scopeGlobalChoiceRef = useSyncedChoiceRow(scopeGlobalChecked);

  const alsoGlobalRef = useSyncedControlChecked(
    ai.alsoGlobalChecked,
    hasSession ? ai.alsoGlobalSyncSeq : 0,
  );
  const baseUrlRef = useSyncedControlValue(ai.values.baseUrl, hasSession ? ai.formSyncSeq : 0);
  const modelRef = useSyncedControlValue(ai.values.model, hasSession ? ai.formSyncSeq : 0);
  const apiKeyRef = useSyncedControlValue(
    ai.values.apiKey,
    hasSession ? ai.secretSyncSeq : 0,
    { disabled: hasSession ? ai.values.apiKeyDisabled : undefined },
  );
  const clearApiKeyRef = useSyncedControlChecked(
    ai.values.clearApiKey,
    hasSession ? ai.secretSyncSeq : 0,
  );
  const modeRef = useSyncedControlValue(ai.values.mode, hasSession ? ai.formSyncSeq : 0);
  const reasoningRef = useSyncedControlValue(ai.values.reasoning, hasSession ? ai.formSyncSeq : 0);
  const localizedModeRef = useLocalizedSakugaSelectRef(composeRefs(modeProps.ref, modeRef));
  const localizedReasoningRef = useLocalizedSakugaSelectRef(
    composeRefs(reasoningProps.ref, reasoningRef),
  );
  const concurrencyRef = useSyncedControlValue(
    ai.values.concurrency,
    hasSession ? ai.formSyncSeq : 0,
  );
  const streamingRef = useSyncedControlChecked(
    ai.values.streaming,
    hasSession ? ai.formSyncSeq : 0,
  );
  const inputRateRef = useSyncedControlValue(ai.values.inputRate, hasSession ? ai.formSyncSeq : 0);
  const outputRateRef = useSyncedControlValue(
    ai.values.outputRate,
    hasSession ? ai.formSyncSeq : 0,
  );

  return (
    <section
      id="settings-panel-ai"
      className="settings-panel"
      role="tabpanel"
      data-panel="ai"
      aria-labelledby="settings-tab-ai"
      hidden={panelHidden}
    >
      <div id="settings-ai-status-row" className="inline-status-bar">
        <span
          id="settings-ai-pill"
          className={hasSession ? statePillClassName(ai.pillState) : "state-pill"}
          data-i18n={hasSession ? undefined : ""}
        >
          {hasSession ? t(ai.pillLabel) : t("Chưa kiểm tra")}
        </span>
        <span id="settings-ai-detail" className="inline-status-text">
          {hasSession ? ai.detail : ""}
        </span>
      </div>

      <div id="settings-scope-box" className="scope-box" hidden={!hasSession || ai.scopeBoxHidden}>
        <div className="scope-header">
          <span className="field-label" data-i18n="">
            {t("Phạm vi cấu hình AI")}
          </span>
          <span id="settings-scope-hint" className="field-hint">
            {hasSession ? ai.scopeHint : ""}
          </span>
        </div>
        <div
          className="scope-segmented"
          role="radiogroup"
          aria-label={t("Phạm vi lưu cấu hình AI")}
          data-i18n-attrs="aria-label"
        >
          <sakuga-choice-row className="scope-choice-row">
            <label className="scope-option">
              <input
                id="settings-scope-project"
                type="radio"
                name="settings-ai-scope"
                value="project"
                {...scopeProjectProps}
                ref={composeRefs(scopeProjectProps.ref, scopeProjectCheckRef, scopeProjectChoiceRef)}
              />
              <span id="settings-scope-project-label" data-i18n={hasSession ? undefined : ""}>
                {hasSession ? t(ai.scopeProjectLabel) : t("Dự án hiện tại")}
              </span>
            </label>
          </sakuga-choice-row>
          <sakuga-choice-row className="scope-choice-row">
            <label className="scope-option">
              <input
                id="settings-scope-global"
                type="radio"
                name="settings-ai-scope"
                value="global"
                {...scopeGlobalProps}
                ref={composeRefs(scopeGlobalProps.ref, scopeGlobalCheckRef, scopeGlobalChoiceRef)}
              />
              <span data-i18n="">{t("Mặc định toàn máy")}</span>
            </label>
          </sakuga-choice-row>
        </div>
        <p
          id="settings-project-busy-note"
          className="inline-feedback tone-warning"
          hidden={!hasSession || ai.projectBusyNoteHidden}
        >
          {hasSession && !ai.projectBusyNoteHidden ? ai.projectBusyNote : ""}
        </p>
        <div id="settings-also-global-wrap" hidden={!hasSession || ai.alsoGlobalHidden}>
          <sakuga-checkbox
            id="settings-also-global"
            label={t("Lưu làm mặc định cho dự án mới")}
            data-i18n-attrs="label"
            {...alsoGlobalProps}
            ref={composeRefs(alsoGlobalProps.ref, alsoGlobalRef)}
          ></sakuga-checkbox>
        </div>
      </div>

      <div className="form-grid flex flex-col gap-3">
        <div className="form-field flex min-w-0 flex-col">
          <sakuga-input
            id="settings-base-url"
            type="url"
            label={t("Địa chỉ máy chủ AI")}
            placeholder={t("https://api.example.com/v1 hoặc http://127.0.0.1:8080/v1")}
            data-i18n-attrs="label,placeholder"
            autocomplete="off"
            {...baseUrlProps}
            ref={composeRefs(baseUrlProps.ref, baseUrlRef)}
          ></sakuga-input>
          <span className="field-hint" data-i18n="">
            {t("Dùng https:// cho máy chủ từ xa hoặc http:// cho máy cục bộ.")}
          </span>
        </div>

        <div className="form-field flex min-w-0 flex-col">
          <sakuga-input
            id="settings-model"
            type="text"
            label={t("Tên mô hình")}
            placeholder={t("Ví dụ: gpt-4o-mini")}
            data-i18n-attrs="label,placeholder"
            autocomplete="off"
            {...modelProps}
            ref={composeRefs(modelProps.ref, modelRef)}
          ></sakuga-input>
        </div>

        <div className="form-field flex min-w-0 flex-col">
          <div className="field-label-row flex flex-wrap items-center justify-between gap-2">
            <label className="field-label" htmlFor="settings-api-key" data-i18n="">
              {t("Khóa API")}
            </label>
            <span
              id="settings-api-key-state"
              className={hasSession ? ai.apiKeyBadgeClass : "field-badge"}
            >
              {hasSession ? ai.apiKeyBadgeText : ""}
            </span>
          </div>
          <sakuga-input
            id="settings-api-key"
            type="password"
            aria-label={t("Khóa API")}
            placeholder={hasSession ? t(ai.apiKeyPlaceholder) : t("Nhập khóa mới; để trống để giữ khóa đã lưu")}
            data-i18n-attrs={hasSession ? "aria-label" : "aria-label,placeholder"}
            autocomplete="new-password"
            disabled={(hasSession && ai.values.apiKeyDisabled) || undefined}
            {...apiKeyProps}
            ref={composeRefs(apiKeyProps.ref, apiKeyRef)}
          ></sakuga-input>
          <sakuga-checkbox
            id="settings-clear-api-key"
            label={t("Xóa khóa API đã lưu cho máy chủ này")}
            data-i18n-attrs="label"
            {...clearApiKeyProps}
            ref={composeRefs(clearApiKeyProps.ref, clearApiKeyRef)}
          ></sakuga-checkbox>
          <span className="field-hint" data-i18n="">
            {t("Lưu trong Windows Credential Manager theo địa chỉ máy chủ.")}
          </span>
        </div>

        <div className="probe-row">
          <div className="probe-controls flex flex-wrap items-center">
            <sakuga-studio-button
              variant="secondary"
              sfx="none"
              disabled={probeBusy || undefined}
            >
              <button
                id="settings-probe-ai-btn"
                type="button"
                disabled={probeBusy}
                data-i18n=""
                {...bindStudioControlProps(settingsEvents, "settingsProbeAiBtn")}
              >
                {t("Thử kết nối AI")}
              </button>
            </sakuga-studio-button>
            <span className="field-hint" data-i18n="">
              {t("Chỉ gửi một kiểm tra ngắn khi bấm nút.")}
            </span>
          </div>
          <div
            id="settings-probe-ai-result"
            className={hasSession && probeFeedbackText ? inlineFeedbackClassName(ai.probeFeedback) : "inline-feedback"}
            role="status"
            aria-live="polite"
            hidden={!hasSession || !probeFeedbackText}
          >
            {hasSession ? probeFeedbackText : ""}
          </div>
        </div>
      </div>

      <details id="settings-ai-advanced" className="advanced-group">
        <summary className="advanced-summary" data-i18n="">
          {t("Nâng cao: định dạng phản hồi, xử lý song song và đơn giá")}
        </summary>
        <div className="advanced-body form-grid-2 grid gap-3">
          <div className="form-field flex min-w-0 flex-col">
            <label className="field-label" htmlFor="settings-mode" data-i18n="">
              {t("Định dạng phản hồi")}
            </label>
            <sakuga-select
              id="settings-mode"
              label={t("Định dạng phản hồi")}
              data-i18n-attrs="label"
              value="prompt"
              {...modeProps}
              ref={localizedModeRef}
            >
              {RESPONSE_MODE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value} data-i18n="">
                  {t(opt.label)}
                </option>
              ))}
            </sakuga-select>
          </div>

          <div className="form-field flex min-w-0 flex-col">
            <label className="field-label" htmlFor="settings-reasoning" data-i18n="">
              {t("Mức suy luận")}
            </label>
            <sakuga-select
              id="settings-reasoning"
              label={t("Mức suy luận")}
              data-i18n-attrs="label"
              value="medium"
              {...reasoningProps}
              ref={localizedReasoningRef}
            >
              {REASONING_LEVEL_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value} data-i18n="">
                  {t(opt.label)}
                </option>
              ))}
            </sakuga-select>
          </div>

          <div className="form-field flex min-w-0 flex-col">
            <sakuga-input
              id="settings-concurrency"
              type="number"
              label={t("Số chương dịch đồng thời")}
              data-i18n-attrs="label"
              min="1"
              max="8"
              step="1"
              value="3"
              {...concurrencyProps}
              ref={composeRefs(concurrencyProps.ref, concurrencyRef)}
            ></sakuga-input>
          </div>

          <div className="form-field form-field-align-end flex min-w-0 flex-col justify-end">
            <sakuga-checkbox
              id="settings-streaming"
              label={t("Nhận phản hồi từng phần (SSE)")}
              data-i18n-attrs="label"
              {...streamingProps}
              ref={composeRefs(streamingProps.ref, streamingRef)}
            ></sakuga-checkbox>
          </div>

          <div className="form-field flex min-w-0 flex-col">
            <sakuga-input
              id="settings-input-rate"
              type="number"
              label={t("Đơn giá vào / 1K token")}
              data-i18n-attrs="label"
              min="0"
              max="1000"
              step="0.0001"
              value="0"
              {...inputRateProps}
              ref={composeRefs(inputRateProps.ref, inputRateRef)}
            ></sakuga-input>
          </div>

          <div className="form-field flex min-w-0 flex-col">
            <sakuga-input
              id="settings-output-rate"
              type="number"
              label={t("Đơn giá ra / 1K token")}
              data-i18n-attrs="label"
              min="0"
              max="1000"
              step="0.0001"
              value="0"
              {...outputRateProps}
              ref={composeRefs(outputRateProps.ref, outputRateRef)}
            ></sakuga-input>
          </div>
        </div>
      </details>
    </section>
  );
}
