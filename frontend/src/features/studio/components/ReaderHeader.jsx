import React, { useMemo, useRef } from "react";
import {
  bindStudioControlProps,
  useDrawerAndChromeEvents,
  useUploadAndProjectEvents,
  useWorkspaceAndOutputEvents,
} from "../StudioEvents.jsx";
import {
  WorkspaceEditionRightsNote,
  WorkspaceReaderSubtitle,
} from "./Workspace.jsx";
import { WorkspacePhasePanel } from "./WorkspacePhase.jsx";
import {
  PHASE_ORDER,
  composeRefs,
  useSakugaProgressLabelSync,
  useSakugaSelectSync,
  useSakugaTabsSync,
  useServerSyncedInput,
  useWorkspaceSlice,
} from "../presentation/index.js";
import { SettingsInstallSlot } from "../../settings/presentation/index.js";
import {
  useI18n,
  useLocalizedRootRef,
  useLocalizedSakugaSelectRef,
  useLocalizedSakugaTabsRef,
} from "../../../i18n/index.jsx";

const EDITION_PURPOSE_OPTIONS = [
  { value: "personal", label: "Nghe cá nhân" },
  { value: "commercial", label: "Để bán" },
];

const EDITION_SOURCE_OPTIONS = [
  { value: "", label: "Chọn ngôn ngữ gốc…" },
  { value: "vi", label: "Tiếng Việt" },
  { value: "en", label: "Tiếng Anh" },
  { value: "zh", label: "Tiếng Trung" },
  { value: "ja", label: "Tiếng Nhật" },
  { value: "ko", label: "Tiếng Hàn" },
  { value: "other", label: "Ngôn ngữ khác (mã BCP47)…" },
];

export function ReaderHeader() {
  const { t } = useI18n();
  const projectEvents = useUploadAndProjectEvents();
  const drawerEvents = useDrawerAndChromeEvents();
  const workspaceEvents = useWorkspaceAndOutputEvents();

  const readerHeader = useWorkspaceSlice("readerHeader");
  const edition = useWorkspaceSlice("edition");
  const phases = useWorkspaceSlice("phases");
  const drawers = useWorkspaceSlice("drawers");

  const headerRootRef = useLocalizedRootRef();
  const editionLangRef = useRef(null);
  const editionPurposeRef = useRef(null);
  const editionSourceSelectRef = useRef(null);
  const editionSourceCustomRef = useRef(null);
  const phaseStripRef = useRef(null);
  const phaseProgressRef = useRef(null);
  const phasePanelRefs = useRef({});

  const localizedStripLabel = t(phases.stripLabel);
  const localizedPhaseTabs = useMemo(
    () => phases.tabs.map((opt) => ({ ...opt, label: t(opt.label) })),
    [phases.tabs, t],
  );
  const localizedProgressLabel = t(phases.progressLabel);
  const localizedProgressDoneLabel = t(phases.progressDoneLabel);

  useSakugaSelectSync(editionLangRef, {
    value: edition.languageValue,
    disabled: edition.languageDisabled,
    options: edition.languageOptions,
  });
  useSakugaSelectSync(editionPurposeRef, {
    value: edition.purposeValue,
    disabled: edition.purposeDisabled,
  });
  useSakugaSelectSync(editionSourceSelectRef, {
    value: edition.sourceBar.selectValue,
    disabled: edition.sourceBar.selectDisabled,
    syncVersion: edition.sourceBar.serverSourceVersion,
  });
  useServerSyncedInput(editionSourceCustomRef, {
    value: edition.sourceBar.customInputValue,
    syncVersion: edition.sourceBar.serverSourceVersion,
  });
  useSakugaTabsSync(phaseStripRef, {
    visible: !phases.stripRowHidden,
    stripLabel: localizedStripLabel,
    selectedIndex: phases.selectedIndex,
    selectionSyncToken: phases.selectionSyncToken,
    tabs: localizedPhaseTabs,
    panelRefs: phasePanelRefs,
  });
  useSakugaProgressLabelSync(phaseProgressRef, {
    label: localizedProgressLabel,
    doneLabel: localizedProgressDoneLabel,
  });

  const { ref: editionLangEventRef, ...editionLangEventProps } = bindStudioControlProps(
    workspaceEvents,
    "editionLanguageSelect",
  );
  const { ref: editionPurposeEventRef, ...editionPurposeEventProps } = bindStudioControlProps(
    workspaceEvents,
    "editionPurposeSelect",
  );
  const { ref: editionSourceSelectEventRef, ...editionSourceSelectEventProps } =
    bindStudioControlProps(workspaceEvents, "editionSourceSelect");
  const { ref: editionSourceCustomEventRef, ...editionSourceCustomEventProps } =
    bindStudioControlProps(workspaceEvents, "editionSourceCustomInput");
  const { ref: phaseStripEventRef, ...phaseStripEventProps } = bindStudioControlProps(
    workspaceEvents,
    "phaseStrip",
  );
  const { ref: phaseProgressEventRef, ...phaseProgressEventProps } = bindStudioControlProps(
    workspaceEvents,
    "phaseProgress",
  );

  const mergedEditionLangRef = useLocalizedSakugaSelectRef(
    composeRefs(editionLangRef, editionLangEventRef),
  );
  const mergedEditionPurposeRef = useLocalizedSakugaSelectRef(
    composeRefs(editionPurposeRef, editionPurposeEventRef),
  );
  const mergedEditionSourceRef = useLocalizedSakugaSelectRef(
    composeRefs(editionSourceSelectRef, editionSourceSelectEventRef),
  );
  const mergedPhaseStripRef = useLocalizedSakugaTabsRef(
    composeRefs(phaseStripRef, phaseStripEventRef),
  );

  const inc = readerHeader.chapterInclusion;
  const incDataset = inc.dataset || {};
  const srcBar = edition.sourceBar;

  return (
    <header id="reader-header" ref={headerRootRef} className="reader-header shrink-0">
      <div className="reader-header-top flex min-w-0 items-start justify-between">
        <div className="reader-header-copy min-w-0">
          <h1
            id="project-title"
            className="reader-title"
            tabIndex={-1}
            {...bindStudioControlProps(projectEvents, "projectTitle")}
          >
            {readerHeader.projectTitle}
          </h1>
          <div className="reader-subtitle-row flex min-w-0 flex-wrap items-center gap-2">
            <div id="reader-subtitle" className="reader-subtitle" data-i18n="">
              {readerHeader.subtitlePublished ? (
                <WorkspaceReaderSubtitle
                  hasChapter={readerHeader.subtitle.hasChapter}
                  text={readerHeader.subtitle.text}
                  durationText={readerHeader.subtitle.durationText}
                  projectId={readerHeader.subtitle.projectId}
                  chapterId={readerHeader.subtitle.chapterId}
                  chapterText={readerHeader.subtitle.chapterText}
                  titleAttr={readerHeader.subtitle.titleAttr}
                  expanded={readerHeader.subtitle.expanded}
                  onToggleChapterInclusionBar={readerHeader.onToggleChapterInclusionBar}
                />
              ) : (
                t(readerHeader.subtitle.text)
              )}
            </div>
            <div
              id="reader-chapter-inclusion"
              className="reader-chapter-inclusion"
              hidden={inc.hidden}
            >
              <span
                id="reader-chapter-excluded-pill"
                className="chapter-excluded-badge"
                data-i18n=""
                hidden={inc.excludedPillHidden}
              >
                {t(inc.excludedPillText)}
              </span>
              <sakuga-action
                variant="ghost"
                size="xs"
                className={
                  inc.isRestore
                    ? "reader-chapter-inclusion-action is-restore"
                    : "reader-chapter-inclusion-action"
                }
              >
                <button
                  id="reader-chapter-inclusion-btn"
                  className="chapter-inclusion-btn"
                  type="button"
                  data-i18n=""
                  disabled={inc.disabled || undefined}
                  aria-label={inc.ariaLabel}
                  title={inc.title}
                  data-project-id={incDataset.projectId}
                  data-chapter-id={incDataset.chapterId}
                  data-run-number={incDataset.runNumber}
                  data-volume-id={incDataset.volumeId}
                  data-scope-volume-id={incDataset.scopeVolumeId}
                  data-next-included={incDataset.nextIncludedStr}
                  data-chapter-title={incDataset.chapterTitle}
                  {...bindStudioControlProps(projectEvents, "readerChapterInclusionBtn")}
                >
                  {t(inc.label)}
                </button>
              </sakuga-action>
            </div>
          </div>
        </div>

        <div className="reader-header-tools shrink-0">
          <sakuga-action variant="secondary" size="sm" className="tablet-drawer-action">
            <button
              id="output-toggle-btn"
              className="tablet-drawer-btn"
              type="button"
              aria-expanded={drawers.outputExpanded}
              aria-controls="output-pane"
              {...bindStudioControlProps(drawerEvents, "outputToggleBtn")}
            >
              <span data-i18n="">{t("Giọng & Xuất")}</span>
            </button>
          </sakuga-action>
        </div>
      </div>

      <div
        id="edition-bar"
        className="edition-bar"
        role="region"
        aria-label={t("Bản ngôn ngữ và mục đích sử dụng")}
        data-i18n-attrs="aria-label"
        hidden={edition.hidden}
      >
        <div className="edition-controls-row flex flex-wrap items-center">
          <div className="edition-field">
            <label className="edition-field-label" htmlFor="edition-language-select" data-i18n="">
              {t("Bản ngôn ngữ")}
            </label>
            <sakuga-select
              id="edition-language-select"
              ref={mergedEditionLangRef}
              className="edition-select"
              label={t("Bản ngôn ngữ")}
              data-i18n-attrs="label"
              value={edition.languageValue}
              disabled={edition.languageDisabled || undefined}
              {...editionLangEventProps}
            >
              {edition.languageOptions.map((opt) => (
                <option
                  key={opt.value}
                  value={opt.value}
                  data-i18n={opt.isStaticDefault ? "" : undefined}
                >
                  {opt.isStaticDefault ? t(opt.label) : opt.label}
                </option>
              ))}
            </sakuga-select>
          </div>
          <div className="edition-field">
            <label className="edition-field-label" htmlFor="edition-purpose-select" data-i18n="">
              {t("Mục đích")}
            </label>
            <sakuga-select
              id="edition-purpose-select"
              ref={mergedEditionPurposeRef}
              className="edition-select"
              label={t("Mục đích sử dụng")}
              data-i18n-attrs="label"
              value={edition.purposeValue}
              disabled={edition.purposeDisabled || undefined}
              {...editionPurposeEventProps}
            >
              {EDITION_PURPOSE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value} data-i18n="">
                  {t(opt.label)}
                </option>
              ))}
            </sakuga-select>
          </div>
          <div className="edition-badges inline-flex flex-wrap items-center">
            <span
              id="edition-mode-badge"
              className={edition.modeBadge.className}
              title={edition.modeBadge.title}
              hidden={edition.modeBadge.hidden}
            >
              {edition.modeBadge.text}
            </span>
            <span
              id="edition-rights-pill"
              className={edition.rightsPill.className}
              data-rights-state={edition.rightsPill.rightsState}
              hidden={edition.rightsPill.hidden}
            >
              {edition.rightsPill.text}
            </span>
            <span
              id="edition-rebuild-pill"
              className="edition-chip is-rebuild"
              data-i18n=""
              hidden={edition.rebuildPill.hidden}
            >
              {t(edition.rebuildPill.text)}
            </span>
          </div>
        </div>

        <div id="edition-source-bar" className={srcBar.className} hidden={srcBar.hidden}>
          <div className="edition-source-summary">
            <span id="edition-source-status" className="edition-source-status">
              {srcBar.statusText}
            </span>
            <button
              id="edition-source-edit-toggle"
              className="edition-source-toggle-btn"
              type="button"
              aria-expanded={srcBar.editToggleExpanded}
              aria-controls="edition-source-controls"
              aria-label={srcBar.editToggleAriaLabel}
              disabled={srcBar.editToggleDisabled || undefined}
              data-i18n=""
              hidden={srcBar.editToggleHidden}
              {...bindStudioControlProps(workspaceEvents, "editionSourceEditToggle")}
            >
              {t(srcBar.editToggleText)}
            </button>
          </div>
          <div
            id="edition-source-controls"
            className="edition-source-controls"
            hidden={srcBar.controlsHidden}
          >
            <label className="sr-only" htmlFor="edition-source-select" data-i18n="">
              {t("Ngôn ngữ gốc của tập")}
            </label>
            <sakuga-select
              id="edition-source-select"
              ref={mergedEditionSourceRef}
              className="edition-source-select"
              label={t("Ngôn ngữ gốc của tập")}
              data-i18n-attrs="label"
              value=""
              disabled={srcBar.selectDisabled || undefined}
              {...editionSourceSelectEventProps}
            >
              {EDITION_SOURCE_OPTIONS.map((opt) => (
                <option key={opt.value || "empty"} value={opt.value} data-i18n="">
                  {t(opt.label)}
                </option>
              ))}
            </sakuga-select>
            <input
              id="edition-source-custom-input"
              ref={composeRefs(editionSourceCustomRef, editionSourceCustomEventRef)}
              className="edition-source-custom-input"
              type="text"
              placeholder={t("Mã BCP47 (vd: fr, ar, pt-BR)")}
              aria-label={t("Mã ngôn ngữ gốc BCP47")}
              data-i18n-attrs="placeholder,aria-label"
              autoComplete="off"
              spellCheck={false}
              maxLength={32}
              hidden={srcBar.customInputHidden}
              disabled={srcBar.customInputDisabled || undefined}
              {...editionSourceCustomEventProps}
            />
            <sakuga-action id="edition-source-confirm-wrap" variant={srcBar.confirmVariant} size="xs">
              <button
                id="edition-source-confirm-btn"
                className="edition-source-btn"
                type="button"
                data-i18n=""
                disabled={srcBar.confirmDisabled || undefined}
                {...bindStudioControlProps(workspaceEvents, "editionSourceConfirmBtn")}
              >
                {t(srcBar.confirmText)}
              </button>
            </sakuga-action>
          </div>
        </div>

        <div
          id="edition-rights-note"
          className={edition.rightsNote.className}
          role="status"
          aria-live="polite"
          hidden={edition.rightsNote.hidden}
        >
          {!edition.rightsNote.hidden ? (
            <WorkspaceEditionRightsNote
              noteText={edition.rightsNote.noteText}
              disclosureText={edition.rightsNote.disclosureText}
              licenseUrl={edition.rightsNote.licenseUrl}
              licenseLabel={edition.rightsNote.licenseLabel}
            />
          ) : null}
        </div>
      </div>

      <div
        id="phase-strip-row"
        className="phase-strip-row"
        data-i18n-tabs="phase-strip"
        hidden={phases.stripRowHidden}
      >
        <sakuga-tabs
          id="phase-strip"
          ref={mergedPhaseStripRef}
          className="header-phase-tabs"
          label={localizedStripLabel}
          {...phaseStripEventProps}
        >
          {localizedPhaseTabs.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </sakuga-tabs>
        <div id="phase-status-bar" className="phase-status-bar">
          <div id="phase-panels" className="phase-panels">
            {PHASE_ORDER.map((pid) => {
              const panel = phases.panels[pid];
              return (
                <section
                  key={pid}
                  id={`phase-panel-${pid}`}
                  ref={(node) => {
                    phasePanelRefs.current[pid] = node;
                  }}
                  className="phase-panel"
                  role="tabpanel"
                  data-phase={pid}
                  aria-label={panel.ariaLabelledBy ? undefined : t(panel.ariaLabel)}
                  aria-labelledby={panel.ariaLabelledBy}
                  data-i18n-attrs="aria-label"
                  hidden={panel.hidden}
                >
                  {panel.viewProps ? <WorkspacePhasePanel {...panel.viewProps} /> : null}
                </section>
              );
            })}
          </div>
          <div
            id="phase-progress-wrap"
            className="phase-progress-wrap"
            hidden={phases.progressWrapHidden}
          >
            <sakuga-progress
              id="phase-progress"
              ref={composeRefs(phaseProgressRef, phaseProgressEventRef)}
              className="phase-progress"
              data-sakuga-compact=""
              label={localizedProgressLabel}
              done-label={localizedProgressDoneLabel}
              data-i18n-attrs="label,done-label"
              {...phaseProgressEventProps}
            ></sakuga-progress>
          </div>
          <SettingsInstallSlot
            slotKey="phaseAssignVoices"
            id="phase-assign-voices-tts-install"
            className="tts-install-slot phase-panel-install-slot"
            ariaLabel="Cài mô hình giọng đọc cho bước Gán giọng"
          />
        </div>
      </div>
    </header>
  );
}
