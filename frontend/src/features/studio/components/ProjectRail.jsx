import React, { useRef } from "react";
import { BrandBookIcon, PlusIcon, SettingsGearIcon } from "../../../shared/components/Icons.jsx";
import {
  bindStudioControlProps,
  useSettingsEvents,
  useUploadAndProjectEvents,
} from "../StudioEvents.jsx";
import { WorkspaceProjectRailList } from "./Workspace.jsx";
import {
  composeRefs,
  useInertSync,
  useWorkspaceSlice,
} from "../presentation/index.js";
import { useI18n, useLocalizedRootRef } from "../../../i18n/index.jsx";

export function ProjectRail() {
  const { t } = useI18n();
  const projectEvents = useUploadAndProjectEvents();
  const settingsEvents = useSettingsEvents();
  const readiness = useWorkspaceSlice("readiness");
  const projectRail = useWorkspaceSlice("projectRail");
  const drawers = useWorkspaceSlice("drawers");

  const railRef = useRef(null);
  useInertSync(railRef, drawers.libraryInert);

  const { ref: railEventRef, ...railEventProps } = bindStudioControlProps(
    projectEvents,
    "projectRail",
  );
  const localizedRailRef = useLocalizedRootRef(composeRefs(railRef, railEventRef));

  return (
    <aside
      id="project-rail"
      ref={localizedRailRef}
      className="project-rail flex flex-col items-center"
      aria-label={t("Thư viện dự án")}
      aria-hidden={drawers.libraryInert ? "true" : undefined}
      data-i18n-attrs="aria-label"
      {...railEventProps}
    >
      <div className="rail-brand flex flex-col items-center">
        <BrandBookIcon className="rail-brand-icon" showPages />
        <span className="rail-brand-label">
          Story
          <br />
          Audiobook
        </span>
      </div>

      <div className="rail-create-group flex flex-col items-center">
        <sakuga-studio-button variant="primary" sfx="none" className="rail-create-sk">
          <button
            id="create-project-btn"
            className="rail-create-btn"
            type="button"
            aria-label={t("Tạo dự án mới")}
            title={t("Nhập EPUB hoặc PDF để tạo dự án mới")}
            data-i18n-attrs="aria-label,title"
            {...bindStudioControlProps(projectEvents, "createProjectBtn")}
          >
            <PlusIcon size={20} />
          </button>
        </sakuga-studio-button>
        <span className="rail-create-caption" aria-hidden="true" data-i18n="">
          {t("Tạo")}
        </span>
      </div>

      <div
        className="rail-projects-scroll"
        {...bindStudioControlProps(projectEvents, "railProjectsScroll")}
      >
        <div
          id="project-list"
          className="rail-project-list flex flex-col items-center"
          role="listbox"
          aria-label={t("Danh sách dự án cục bộ")}
          data-i18n-attrs="aria-label"
        >
          {projectRail.items.length > 0 ? (
            <WorkspaceProjectRailList
              items={projectRail.items}
              onSelectProject={projectRail.handlers.onSelectProject}
              bindContextTriggers={projectRail.handlers.bindContextTriggers}
              resolveContextTarget={projectRail.handlers.resolveContextTarget}
              onFocusNode={projectRail.handlers.onFocusNode}
            />
          ) : null}
        </div>
      </div>

      <div className="rail-footer flex flex-col items-center">
        <sakuga-action variant="dark" className="rail-settings-action">
          <button
            id="open-setup-btn"
            className="rail-settings-btn"
            type="button"
            aria-label={t("Cài đặt")}
            title={t("Cài đặt AI, giọng đọc, FFmpeg và thống kê token")}
            data-i18n-attrs="aria-label,title"
            {...bindStudioControlProps(settingsEvents, "openSetupBtn")}
          >
            <span id="readiness-dot" className={readiness.dotClass} aria-hidden="true"></span>
            <SettingsGearIcon />
          </button>
        </sakuga-action>
      </div>
    </aside>
  );
}
