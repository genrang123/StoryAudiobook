import React, { useCallback, useEffect, useLayoutEffect, useRef } from "react";
import { BrandBookIcon } from "../../../shared/components/Icons.jsx";
import {
  bindStudioControlProps,
  useDrawerAndChromeEvents,
  useSettingsEvents,
  useStudioEvents,
  useUploadAndProjectEvents,
} from "../StudioEvents.jsx";
import {
  composeRefs,
  useInertSync,
  useWorkspaceSlice,
} from "../presentation/index.js";
import { useSettingsPresentation } from "../../settings/presentation/hooks.js";
import { useI18n, useLocalizedRootRef } from "../../../i18n/index.jsx";

const useIsomorphicLayoutEffect =
  typeof window !== "undefined" && typeof document !== "undefined"
    ? useLayoutEffect
    : useEffect;

export function StudioGlobalChrome() {
  const { t } = useI18n();
  const { session } = useStudioEvents();
  const drawerEvents = useDrawerAndChromeEvents();
  const uploadEvents = useUploadAndProjectEvents();
  const settingsEvents = useSettingsEvents();

  const readiness = useWorkspaceSlice("readiness");
  const drawers = useWorkspaceSlice("drawers");
  const settingsOpen = useSettingsPresentation((snapshot) => snapshot.page.visible);

  const skipLinkRef = useRef(null);
  const mobileTopbarRef = useRef(null);
  const toastHomeRef = useRef({ node: null, parent: null, nextSibling: null });

  const restoreToastHome = useCallback(() => {
    const { node, parent, nextSibling } = toastHomeRef.current;
    if (!node || !parent || node.parentNode === parent) return;
    if (typeof node.contains === "function" && node.contains(parent)) return;
    if (
      nextSibling &&
      nextSibling.parentNode === parent &&
      typeof parent.insertBefore === "function"
    ) {
      parent.insertBefore(node, nextSibling);
    } else if (typeof parent.appendChild === "function") {
      parent.appendChild(node);
    }
  }, []);

  const toastBannerRef = useCallback(
    (node) => {
      if (!node) return undefined;
      toastHomeRef.current = {
        node,
        parent: node.parentNode || null,
        nextSibling: node.nextSibling || null,
      };
      return () => {
        restoreToastHome();
        toastHomeRef.current = { node: null, parent: null, nextSibling: null };
      };
    },
    [restoreToastHome],
  );

  useIsomorphicLayoutEffect(() => {
    if (!session) return undefined;
    const actions = session.actions;
    return () => {
      if (actions && typeof actions.syncToastHost === "function") {
        actions.syncToastHost({ detachOnly: true });
      }
      restoreToastHome();
    };
  }, [session, restoreToastHome]);

  useInertSync(skipLinkRef, drawers.backgroundInert);
  useInertSync(mobileTopbarRef, drawers.backgroundInert);

  const { ref: skipLinkEventRef, ...skipLinkEventProps } = bindStudioControlProps(
    drawerEvents,
    "skipLink",
  );
  const localizedSkipLinkRef = useLocalizedRootRef(composeRefs(skipLinkRef, skipLinkEventRef));
  const localizedMobileTopbarRef = useLocalizedRootRef(mobileTopbarRef);

  return (
    <>
      <a
        id="skip-link"
        ref={localizedSkipLinkRef}
        className="skip-link"
        href={settingsOpen ? "#settings-content" : "#reader-pane"}
        aria-hidden={drawers.backgroundInert ? "true" : undefined}
        data-i18n=""
        {...skipLinkEventProps}
      >
        {settingsOpen ? t("Chuyển tới nội dung Cài đặt") : t("Chuyển tới khung đọc bản dịch")}
      </a>

      <input
        id="import-file-input"
        type="file"
        accept=".epub,.pdf"
        hidden
        {...bindStudioControlProps(uploadEvents, "importFileInput")}
      />
      <input
        id="append-file-input"
        type="file"
        accept=".epub,.pdf"
        hidden
        {...bindStudioControlProps(uploadEvents, "appendFileInput")}
      />

      <sakuga-toast
        id="toast-banner"
        ref={toastBannerRef}
        className="studio-toast"
      ></sakuga-toast>

      <header
        id="mobile-topbar"
        ref={localizedMobileTopbarRef}
        hidden={settingsOpen}
        className="mobile-topbar items-center justify-between"
        aria-label={t("Điều hướng di động")}
        aria-hidden={drawers.backgroundInert ? "true" : undefined}
        data-i18n-attrs="aria-label"
      >
        <div className="mobile-brand flex min-w-0 items-center">
          <BrandBookIcon className="mobile-brand-icon" />
          <span className="mobile-brand-title">StoryAudiobook</span>
        </div>
        <div className="mobile-topbar-actions flex shrink-0 items-center">
          <sakuga-action variant="dark" size="sm">
            <button
              id="rail-toggle-btn"
              className="mobile-nav-btn"
              type="button"
              aria-expanded={drawers.railExpanded}
              aria-controls="library-drawer"
              {...bindStudioControlProps(drawerEvents, "railToggleBtn")}
            >
              <span data-i18n="">{t("Thư viện")}</span>
            </button>
          </sakuga-action>
          <sakuga-action variant="dark" size="sm">
            <button
              id="mobile-output-btn"
              className="mobile-nav-btn"
              type="button"
              aria-expanded={drawers.outputExpanded}
              aria-controls="output-pane"
              {...bindStudioControlProps(drawerEvents, "mobileOutputBtn")}
            >
              <span data-i18n="">{t("Giọng & Xuất")}</span>
            </button>
          </sakuga-action>
          <sakuga-action variant="dark" size="sm">
            <button
              id="mobile-setup-btn"
              className="mobile-nav-btn"
              type="button"
              aria-label={t("Mở Cài đặt")}
              data-i18n-attrs="aria-label"
              {...bindStudioControlProps(settingsEvents, "mobileSetupBtn")}
            >
              <span
                id="mobile-readiness-dot"
                className={readiness.mobileDotClass}
                aria-hidden="true"
              ></span>
              <span data-i18n="">{t("Cài đặt")}</span>
            </button>
          </sakuga-action>
        </div>
      </header>

      <div
        id="drawer-backdrop"
        className="drawer-backdrop"
        hidden={drawers.backdropHidden}
        {...bindStudioControlProps(drawerEvents, "drawerBackdrop")}
      ></div>
    </>
  );
}
