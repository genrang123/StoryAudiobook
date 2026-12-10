import React, { useRef } from "react";
import { PlusIcon } from "../../../shared/components/Icons.jsx";
import { bindStudioControlProps, useUploadAndProjectEvents } from "../StudioEvents.jsx";
import { WorkspaceChapterList, WorkspaceSelectOptions } from "./Workspace.jsx";
import {
  composeRefs,
  useInertSync,
  useSakugaSelectSync,
  useWorkspaceSlice,
} from "../presentation/index.js";
import { useI18n, useLocalizedRootRef } from "../../../i18n/index.jsx";

export function ChapterPane() {
  const { t } = useI18n();
  const projectEvents = useUploadAndProjectEvents();
  const chapterPane = useWorkspaceSlice("chapterPane");
  const drawers = useWorkspaceSlice("drawers");

  const paneRef = useRef(null);
  const localizedPaneRef = useLocalizedRootRef(paneRef);
  const volumeSelectRef = useRef(null);
  const runSelectRef = useRef(null);

  useInertSync(paneRef, drawers.libraryInert);
  useSakugaSelectSync(volumeSelectRef, {
    value: chapterPane.volumeValue,
    disabled: chapterPane.volumeDisabled,
    options: chapterPane.volumeOptions,
  });
  useSakugaSelectSync(runSelectRef, {
    value: chapterPane.runValue,
    disabled: chapterPane.runDisabled,
    options: chapterPane.runOptions,
  });

  const { ref: volumeEventRef, ...volumeEventProps } = bindStudioControlProps(
    projectEvents,
    "volumeSelect",
  );
  const { ref: runEventRef, ...runEventProps } = bindStudioControlProps(
    projectEvents,
    "runSelect",
  );

  return (
    <aside
      id="chapter-pane"
      ref={localizedPaneRef}
      className="chapter-pane flex min-w-0 flex-col"
      aria-label={t("Tập và danh sách chương")}
      aria-hidden={drawers.libraryInert ? "true" : undefined}
      data-i18n-attrs="aria-label"
    >
      <div className="chapter-pane-header flex shrink-0 flex-col">
        <div className="chapter-pane-title-row flex items-center justify-between gap-2">
          <label className="pane-heading" htmlFor="volume-select" data-i18n="">
            {t("Tập")}
          </label>
          <sakuga-action variant="icon" size="xs">
            <button
              id="append-volume-btn"
              className="icon-mini-btn"
              type="button"
              title={t("Thêm tập EPUB/PDF vào dự án")}
              aria-label={t("Thêm tập EPUB/PDF")}
              data-i18n-attrs="title,aria-label"
              disabled={chapterPane.appendDisabled}
              {...bindStudioControlProps(projectEvents, "appendVolumeBtn")}
            >
              <PlusIcon size={14} />
            </button>
          </sakuga-action>
        </div>
        <sakuga-select
          id="volume-select"
          ref={composeRefs(volumeSelectRef, volumeEventRef)}
          className="volume-select"
          label={t("Chọn tập")}
          data-i18n-attrs="label"
          disabled={chapterPane.volumeDisabled}
          {...volumeEventProps}
        >
          {chapterPane.volumeOptions.length > 0 ? (
            <WorkspaceSelectOptions options={chapterPane.volumeOptions} />
          ) : null}
        </sakuga-select>
        <div
          id="run-picker-wrap"
          className="run-picker-wrap flex flex-col"
          hidden={chapterPane.runPickerHidden}
        >
          <label className="pane-subheading" htmlFor="run-select" data-i18n="">
            {t("Phiên bản chạy")}
          </label>
          <sakuga-select
            id="run-select"
            ref={composeRefs(runSelectRef, runEventRef)}
            className="run-select"
            label={t("Chọn bản chạy")}
            data-i18n-attrs="label"
            disabled={chapterPane.runDisabled || undefined}
            {...runEventProps}
          >
            {chapterPane.runOptions.length > 0 ? (
              <WorkspaceSelectOptions options={chapterPane.runOptions} />
            ) : null}
          </sakuga-select>
        </div>
      </div>

      <div id="chapter-list-wrap" className="chapter-list-wrap min-h-0 flex-1 overflow-y-auto">
        <div
          id="chapter-list-empty"
          className="pane-empty-note"
          data-i18n=""
          hidden={chapterPane.chapterListEmptyHidden}
        >
          {t(chapterPane.chapterListEmptyText)}
        </div>
        <div
          id="chapter-list"
          className="chapter-list flex flex-col"
          role="navigation"
          aria-label={t("Danh sách chương")}
          data-i18n-attrs="aria-label"
        >
          {chapterPane.chapters.length > 0 ? (
            <WorkspaceChapterList
              items={chapterPane.chapters}
              onActivateChapter={chapterPane.chapterHandlers.onActivateChapter}
              onToggleInclusion={chapterPane.chapterHandlers.onToggleInclusion}
              onFocusNode={chapterPane.chapterHandlers.onFocusNode}
            />
          ) : null}
        </div>
      </div>
    </aside>
  );
}
