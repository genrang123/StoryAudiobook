import React, { useRef } from "react";
import { StudioShell } from "./StudioShell.jsx";
import {
  FeatureSubtrees,
  LifecyclePhaseEnd,
  LifecyclePhaseStart,
  PortalOutlets,
  usePortalRuntime,
} from "./portalStore.jsx";

const MemoStudioShell = React.memo(function MemoStudioShell() {
  return <StudioShell />;
});

/**
 * Single-root React 19 application tree for StoryAudiobook Studio.
 *
 * Hydration & provider stability contract:
 * - Provider wrappers (`I18nProvider`, `EventsProvider`) stay at constant fiber
 *   positions from initial hydration onward so `<MemoStudioShell />` NEVER unmounts
 *   or remounts when `session` and feature subtrees attach after hydration.
 * - During the initial hydration pass (`runtime.ready === false`):
 *   - `I18nProvider` receives `applyDocument={false}` (zero DOM mutations during hydration).
 *   - `EventsProvider` receives `session={null}` (inert event maps, zero effects).
 *   - Runtime subtrees/portals render `null`, matching `renderToString(<StudioShell />)`
 *     byte for byte.
 * - Once the DOM shell is hydrated and features/session are constructed, `portalStore.setRuntime`
 *   flips `ready: true` and supplies `session`. All shell components receive live JSX event
 *   bindings via `StudioEventsContext` in place while `<FeatureSubtrees />` and
 *   `<PortalOutlets />` mount inside the same single React root.
 * - Subsequent `presentation.render()` portal updates only re-render `<PortalOutlets />`.
 */
export function StudioApp({
  portalStore,
  includeShell = true,
  EventsProvider = null,
  I18nProvider = null,
  i18n = null,
}) {
  const runtime = usePortalRuntime(portalStore);
  const tokenRef = useRef({ layout: null, passive: null });

  let tree = (
    <>
      <LifecyclePhaseStart store={portalStore} tokenRef={tokenRef} />
      {includeShell ? <MemoStudioShell /> : null}
      {runtime.ready ? (
        <>
          <FeatureSubtrees store={portalStore} />
          <PortalOutlets store={portalStore} />
        </>
      ) : null}
      <LifecyclePhaseEnd store={portalStore} tokenRef={tokenRef} />
    </>
  );

  if (EventsProvider) {
    tree = <EventsProvider session={runtime.session || null}>{tree}</EventsProvider>;
  }

  const activeI18n = i18n || runtime.i18n;
  if (I18nProvider && activeI18n) {
    tree = (
      <I18nProvider
        i18n={activeI18n}
        applyDocument={Boolean(runtime.ready && runtime.applyI18nDocument !== false)}
      >
        {tree}
      </I18nProvider>
    );
  }

  return tree;
}
