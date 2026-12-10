import React from "react";
import { BackChevronIcon } from "../../../shared/components/Icons.jsx";
import { SettingsAiPanel } from "./SettingsAiPanel.jsx";
import { SettingsTtsPanel } from "./SettingsTtsPanel.jsx";
import { SettingsOverviewPanel } from "./SettingsOverviewPanel.jsx";
import { bindStudioControlProps, useSettingsEvents } from "../../studio/StudioEvents.jsx";
import {
  composeRefs,
  footerStatusClassName,
  useFeedbackText,
  useSettingsPresentation,
  useSettingsSession,
  useSyncedTabsValue,
} from "../presentation/index.js";
import {
  LocaleSelect,
  useI18n,
  useLocalizedRootRef,
  useLocalizedSakugaStudioTabsRef,
} from "../../../i18n/index.jsx";

export function SettingsPage() {
  const { t } = useI18n();
  const settingsEvents = useSettingsEvents();
  const session = useSettingsSession();
  const page = useSettingsPresentation((snap) => snap.page);
  const footerStatusText = useFeedbackText(page.footerStatus);

  const hasSession = Boolean(session);
  const activeTab = hasSession ? page.tab || "ai" : "ai";
  const pageRootRef = useLocalizedRootRef();
  const settingsTabsProps = bindStudioControlProps(settingsEvents, "settingsTabs");
  const tabsSyncRef = useSyncedTabsValue(activeTab, hasSession ? page.tabSyncSeq : 0);
  const localizedTabsRef = useLocalizedSakugaStudioTabsRef(
    composeRefs(settingsTabsProps.ref, tabsSyncRef),
  );

  const refreshDisabled = Boolean(hasSession && page.busy);
  const saveDisabled = Boolean(hasSession && page.saveDisabled);
  const announceFooter = hasSession ? page.footerStatus.announce !== false : true;

  return (
    <main
      id="settings-page"
      ref={pageRootRef}
      className="settings-page"
      aria-labelledby="setup-title"
      tabIndex={-1}
      hidden={!hasSession || !page.visible}
    >
      <header
        className="settings-page-topbar"
        aria-label={t("Điều hướng Cài đặt")}
        data-i18n-attrs="aria-label"
      >
        <div className="settings-page-topbar-inner flex w-full flex-wrap items-center justify-between">
          <div className="settings-page-nav-group flex min-w-0 flex-wrap items-center">
            <button
              id="setup-close-btn"
              className="settings-back-btn"
              type="button"
              {...bindStudioControlProps(settingsEvents, "setupCloseBtn")}
            >
              <BackChevronIcon />
              <span data-i18n="">{t("Quay lại Studio")}</span>
            </button>
            <div className="settings-page-title-group inline-flex min-w-0 flex-wrap items-center gap-2">
              <h1 id="setup-title" className="settings-page-title" tabIndex={-1} data-i18n="">
                {t("Cài đặt & Thống kê token")}
              </h1>
              <span
                id="settings-legacy-badge"
                className="meta-chip"
                data-i18n=""
                hidden={!hasSession || !page.legacyMigrated}
              >
                {t("Đã nhập từ bản cũ")}
              </span>
            </div>
          </div>
          <div className="ui-locale-control settings-page-locale">
            <label className="ui-locale-label" htmlFor="ui-language-select" data-i18n="">
              {t("Ngôn ngữ giao diện")}
            </label>
            <LocaleSelect />
          </div>
        </div>
      </header>

      <form
        id="settings-form"
        className="settings-page-form flex min-h-0 flex-1 flex-col"
        noValidate
        {...bindStudioControlProps(settingsEvents, "settingsForm")}
      >
        <div id="settings-content" className="settings-page-scroll min-h-0 flex-1 overflow-y-auto" tabIndex={-1}>
          <div className="settings-page-content">
            <div className="settings-page-card">
              <sakuga-studio-tabs
                id="settings-tabs"
                value={activeTab}
                {...settingsTabsProps}
                ref={localizedTabsRef}
              >
                <button
                  slot="tab"
                  id="settings-tab-ai"
                  type="button"
                  role="tab"
                  data-tab="ai"
                  aria-controls="settings-panel-ai"
                  aria-selected={activeTab === "ai" ? "true" : "false"}
                  data-i18n=""
                >
                  {t("Kết nối AI")}
                </button>
                <button
                  slot="tab"
                  id="settings-tab-tts"
                  type="button"
                  role="tab"
                  data-tab="tts"
                  aria-controls="settings-panel-tts"
                  aria-selected={activeTab === "tts" ? "true" : "false"}
                  data-i18n=""
                >
                  {t("Giọng đọc & FFmpeg")}
                </button>
                <button
                  slot="tab"
                  id="settings-tab-overview"
                  type="button"
                  role="tab"
                  data-tab="overview"
                  aria-controls="settings-panel-overview"
                  aria-selected={activeTab === "overview" ? "true" : "false"}
                  data-i18n=""
                >
                  {t("Trạng thái & Token")}
                </button>

                <SettingsAiPanel />
                <SettingsTtsPanel />
                <SettingsOverviewPanel />
              </sakuga-studio-tabs>
            </div>
          </div>
        </div>

        <footer className="settings-page-footer shrink-0">
          <div className="settings-page-footer-inner flex w-full flex-wrap items-center justify-between">
            <div
              id="settings-save-status"
              className={hasSession ? footerStatusClassName(page.footerStatus) : "footer-status"}
              role={announceFooter ? "status" : undefined}
              aria-live={announceFooter ? "polite" : "off"}
            >
              {hasSession ? footerStatusText : ""}
            </div>
            <div className="footer-actions inline-flex flex-wrap items-center gap-2">
              <sakuga-studio-button
                variant="secondary"
                sfx="none"
                disabled={refreshDisabled || undefined}
              >
                <button
                  id="setup-refresh-btn"
                  type="button"
                  disabled={refreshDisabled}
                  data-i18n=""
                  {...bindStudioControlProps(settingsEvents, "setupRefreshBtn")}
                >
                  {t("Làm mới")}
                </button>
              </sakuga-studio-button>
              <sakuga-studio-button
                variant="primary"
                sfx="none"
                disabled={saveDisabled || undefined}
              >
                <button
                  id="settings-save-btn"
                  type="submit"
                  disabled={saveDisabled}
                  data-i18n=""
                >
                  {t("Lưu cài đặt")}
                </button>
              </sakuga-studio-button>
            </div>
          </div>
        </footer>
      </form>
    </main>
  );
}
