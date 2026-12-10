// Dev/test-only React Studio fixture entry module.
// Bundled in memory via esbuild (tests/e2e/studio_fixture_builder.mjs) and served only
// by the local loopback browser unit harness. Never included in /assets/studio-react.js.
//
// Exports every real production factory, view map, single-root runtime, and reusable
// lifecycle-tracked mount/dispose helpers for Studio unit/integration tests (including
// companion i18n, Sakuga, and batch test suites).

import React from "react";
import * as studioViewsNamespace from "../../frontend/src/app/views.js";
import {
  StudioApp,
  createFixtureEnvironment,
  createPortalStore,
  createPresentationService,
  createProductionFactories,
  createStudioEnvironment,
} from "../../frontend/src/app/environment.jsx";
import { mountPortalHost, mountSingleRoot } from "../../frontend/src/app/runtime.jsx";
import { StudioShell } from "../../frontend/src/app/StudioShell.jsx";
import { ListeningDock } from "../../frontend/src/features/studio/components/ReaderWorkspace.jsx";
import * as i18nModule from "../../frontend/src/i18n/index.jsx";
import * as sakugaControlsModule from "../../frontend/src/shared/sakuga/controls.jsx";
import * as sakugaFeedbackModule from "../../frontend/src/shared/sakuga/feedback.jsx";
import * as readerModule from "../../frontend/src/features/reader/reader.jsx";
import * as translationModule from "../../frontend/src/features/reader/translation.jsx";
import * as playerModule from "../../frontend/src/features/player/player.jsx";
import * as voicesModule from "../../frontend/src/features/voices/voices.jsx";
import * as batchModule from "../../frontend/src/features/voices/batch.jsx";
import * as studioSessionModule from "../../frontend/src/features/studio/createStudioSession.js";
import * as studioEventsModule from "../../frontend/src/features/studio/StudioEvents.jsx";

const studioViews = { ...studioViewsNamespace };

export {
  React,
  studioViews as views,
  StudioShell,
  ListeningDock,
  StudioApp,
  createStudioEnvironment,
  createFixtureEnvironment,
  createProductionFactories,
  createPortalStore,
  createPresentationService,
  mountSingleRoot,
  mountPortalHost,
  i18nModule,
  sakugaControlsModule,
  sakugaFeedbackModule,
  readerModule,
  translationModule,
  playerModule,
  voicesModule,
  batchModule,
  studioSessionModule,
  studioEventsModule,
};

export const {
  createI18n,
  createStandaloneFallback,
  STANDALONE_FALLBACK,
  StudioI18nProvider,
  StudioI18nContext,
  useI18n,
  useLocale,
  LocaleSelect,
  LocalizedText,
  CATALOGS,
  CATALOG_NAMES,
  DEFAULT_CATALOG_NAMES,
  getCatalog,
  applyPrepaintLocale,
  clearPendingPaintClass,
} = i18nModule;

export const {
  registerSakugaControls,
  ensureSakugaCore,
  resolveSakugaMode,
} = sakugaControlsModule;

export const { createFeedbackFeature } = sakugaFeedbackModule;

export const {
  createReaderFeature,
  AvatarSvg,
  avatars,
  createAvatarSvg,
  initialsFor,
} = readerModule;

export const { createTranslationFeature } = translationModule;
export const {
  createPlayerFeature,
  PlayerFeatureContext,
  useListeningDock,
} = playerModule;
export const { createVoicesFeature } = voicesModule;
export const {
  createBatchFeature,
  batchInternals,
  classifyEmotionFilename,
  sortNeutralEntries,
  validateVoiceName,
  parseFlatFiles,
  parseDirectoryFiles,
  supportsDirectoryPicker,
} = batchModule;

export const { createStudioSession } = studioSessionModule;
export const {
  StudioEventsProvider,
  StudioEventsContext,
  useStudioEvents,
  bindStudioControlProps,
} = studioEventsModule;

const activeDisposers = new Set();

function trackDisposer(disposeFn) {
  if (typeof disposeFn !== "function") return () => {};
  let done = false;
  const wrapped = () => {
    if (done) return;
    done = true;
    activeDisposers.delete(wrapped);
    disposeFn();
  };
  activeDisposers.add(wrapped);
  return wrapped;
}

/**
 * Dispose all fixture environments / portal hosts created in the current page.
 */
export function disposeAll() {
  const pending = Array.from(activeDisposers).reverse();
  for (const fn of pending) {
    try {
      fn();
    } catch (_err) {
      // Continue cleaning up remaining fixtures.
    }
  }
  activeDisposers.clear();
}

/**
 * Mount a standalone single-root React 19 portal host and return a real
 * `services.presentation` contract `{ React, views, render, clear, store, dispose }`.
 * Useful for isolated feature tests that instantiate individual factories directly.
 */
export function createMountedPresentation(options = {}) {
  const doc = options.document || document;
  const rootEl = doc.createElement("div");
  rootEl.hidden = true;
  rootEl.setAttribute("data-studio-fixture-root", options.label || "presentation");
  doc.body.appendChild(rootEl);

  const portalStore = options.portalStore || createPortalStore({ initialReady: true });
  const portalHost = mountPortalHost(rootEl, {
    portalStore,
    onRecoverableError: options.onRecoverableError,
  });
  const presentation = createPresentationService({
    views: { ...studioViews, ...(options.views || {}) },
    portalStore,
  });

  const dispose = trackDisposer(() => {
    try {
      portalHost?.dispose();
    } finally {
      if (rootEl.parentNode) {
        rootEl.parentNode.removeChild(rootEl);
      }
    }
  });

  return {
    ...presentation,
    rootEl,
    portalStore,
    portalHost,
    dispose,
  };
}

/**
 * Mount an isolated React fixture environment (no StudioShell, no StudioSession)
 * backed by one single React 19 portal root. Features specified in `features`
 * (or pre-built in `services`) run against the test page's real DOM containers.
 *
 * When `services.player` is enabled (and `mountListeningDock !== false`), mounts
 * the real React `<ListeningDock />` bound via `PlayerFeatureContext` into a
 * visible host container inside the same single React root so isolated tests
 * exercise the real production player presentation, body/dock state, focus,
 * locale, and media bindings without duplicate roots or raw-HTML mock controls.
 */
export function mountFeatureFixture(options = {}) {
  const win = options.window !== undefined ? options.window : window;
  const doc = options.document || document;
  const rootEl = doc.createElement("div");
  rootEl.hidden = true;
  rootEl.setAttribute("data-studio-fixture-root", options.label || "isolated");
  doc.body.appendChild(rootEl);

  const registerControls = options.registerControls === true;
  const env = createFixtureEnvironment({
    window: win,
    document: doc,
    ...options,
  });

  env.mount(rootEl, {
    includeShell: false,
    hydrate: false,
    autoStart: false,
    onRecoverableError: options.onRecoverableError,
  });

  let dockHost = null;
  let createdDockHost = false;
  const shouldMountDock =
    options.mountListeningDock === true ||
    (options.mountListeningDock !== false &&
      Boolean(env.services.player) &&
      !doc.getElementById("listening-dock"));

  if (shouldMountDock && env.services.player) {
    if (typeof options.dockHost === "string") {
      dockHost = doc.getElementById(options.dockHost);
    } else if (options.dockHost && typeof options.dockHost === "object") {
      dockHost = options.dockHost;
    } else {
      dockHost = doc.getElementById("listening-dock-host");
    }
    if (!dockHost) {
      dockHost = doc.createElement("div");
      dockHost.setAttribute("data-studio-fixture-dock-host", options.label || "isolated");
      doc.body.appendChild(dockHost);
      createdDockHost = true;
    }
    env.services.presentation.render(
      dockHost,
      <PlayerFeatureContext.Provider value={env.services.player}>
        <ListeningDock />
      </PlayerFeatureContext.Provider>,
    );
    if (
      !registerControls &&
      options.hydrateSakugaDefaults !== false &&
      win &&
      win.__studioTest &&
      typeof win.__studioTest.hydrateUnregisteredSakugaControls === "function"
    ) {
      win.__studioTest.hydrateUnregisteredSakugaControls({ setTabIndex: true });
    }
  }

  const dispose = trackDisposer(() => {
    try {
      if (dockHost && env.services.presentation && typeof env.services.presentation.clear === "function") {
        env.services.presentation.clear(dockHost);
      }
      env.dispose();
    } finally {
      if (createdDockHost && dockHost && dockHost.parentNode) {
        dockHost.parentNode.removeChild(dockHost);
      }
      if (rootEl.parentNode) {
        rootEl.parentNode.removeChild(rootEl);
      }
    }
  });

  return {
    env,
    services: env.services,
    portalStore: env.portalStore,
    presentation: env.services.presentation,
    rootEl,
    dockHost,
    dispose,
  };
}

/**
 * Mount the real <StudioShell /> + createStudioSession() inside a single React 19 root.
 *
 * Hydration & setup sequence:
 * 1. Hydrates `#studio-app-root` (or mounts `<StudioShell />` if empty) with `autoStart: false`.
 * 2. Initializes production features & `StudioSession` with optional `services` / `factories` overrides.
 * 3. When `registerControls` is false, hydrates default properties on unregistered `<sakuga-*>` elements
 *    AFTER hydration (zero React hydration attribute mismatches).
 * 4. Awaits optional `beforeStart(env)` hook so tests can spy on initialized services before boot.
 * 5. Calls `env.start()` unless `autoStart === false`.
 */
export async function mountStudioFixture(options = {}) {
  const win = options.window !== undefined ? options.window : window;
  const doc = options.document !== undefined ? options.document : document;
  const rootId = options.rootId || "studio-app-root";
  let rootEl = doc.getElementById(rootId);
  let createdRootEl = false;
  if (!rootEl) {
    rootEl = doc.createElement("div");
    rootEl.id = rootId;
    rootEl.setAttribute("data-studio-app", "studio");
    doc.body.appendChild(rootEl);
    createdRootEl = true;
  }

  const registerControls = options.registerControls === true;
  const env = createStudioEnvironment({
    window: win,
    document: doc,
    includeShell: true,
    includeSession: options.includeSession !== false,
    registerControls,
    exposeGlobals: Boolean(options.exposeGlobals),
    applyI18nDocument: options.applyI18nDocument !== false,
    ...(options.features !== undefined ? { features: options.features } : {}),
    ...(options.rootSubtreeFeatures !== undefined ? { rootSubtreeFeatures: options.rootSubtreeFeatures } : {}),
    ...(options.factories !== undefined ? { factories: options.factories } : {}),
    ...(options.services !== undefined ? { services: options.services } : {}),
    ...(options.views !== undefined ? { views: options.views } : {}),
    ...(options.i18nOptions !== undefined ? { i18nOptions: options.i18nOptions } : {}),
    ...(Object.prototype.hasOwnProperty.call(options, "storage") ? { storage: options.storage } : {}),
  });

  const hasSsrDom = Boolean(rootEl.hasChildNodes && rootEl.hasChildNodes());
  const hydrate = options.hydrate !== undefined ? Boolean(options.hydrate) : hasSsrDom;

  env.mount(rootEl, {
    includeShell: true,
    hydrate,
    autoStart: false,
    onRecoverableError: options.onRecoverableError,
  });

  if (
    !registerControls &&
    options.hydrateSakugaDefaults !== false &&
    win &&
    win.__studioTest &&
    typeof win.__studioTest.hydrateUnregisteredSakugaControls === "function"
  ) {
    win.__studioTest.hydrateUnregisteredSakugaControls({ setTabIndex: true });
  }

  const dispose = trackDisposer(() => {
    try {
      env.dispose();
    } finally {
      if (createdRootEl && rootEl.parentNode) {
        rootEl.parentNode.removeChild(rootEl);
      }
    }
  });

  if (typeof options.beforeStart === "function") {
    await options.beforeStart(env);
  }

  let startResult;
  if (options.autoStart !== false) {
    startResult = await env.start();
  }

  return {
    env,
    session: env.session,
    services: env.services,
    portalStore: env.portalStore,
    presentation: env.services.presentation,
    rootEl,
    startResult,
    start: () => env.start(),
    dispose,
  };
}

export const fixtureApi = {
  React,
  views: studioViews,
  StudioShell,
  ListeningDock,
  StudioApp,
  createStudioEnvironment,
  createFixtureEnvironment,
  createProductionFactories,
  createPortalStore,
  createPresentationService,
  mountSingleRoot,
  mountPortalHost,
  createStudioSession,
  StudioEventsProvider,
  StudioEventsContext,
  useStudioEvents,
  bindStudioControlProps,
  createI18n,
  createStandaloneFallback,
  STANDALONE_FALLBACK,
  StudioI18nProvider,
  StudioI18nContext,
  useI18n,
  useLocale,
  LocaleSelect,
  LocalizedText,
  CATALOGS,
  CATALOG_NAMES,
  DEFAULT_CATALOG_NAMES,
  getCatalog,
  applyPrepaintLocale,
  clearPendingPaintClass,
  registerSakugaControls,
  ensureSakugaCore,
  resolveSakugaMode,
  createFeedbackFeature,
  createReaderFeature,
  AvatarSvg,
  avatars,
  createAvatarSvg,
  initialsFor,
  createTranslationFeature,
  createPlayerFeature,
  PlayerFeatureContext,
  useListeningDock,
  createVoicesFeature,
  createBatchFeature,
  batchInternals,
  classifyEmotionFilename,
  sortNeutralEntries,
  validateVoiceName,
  parseFlatFiles,
  parseDirectoryFiles,
  supportsDirectoryPicker,
  i18nModule,
  sakugaControlsModule,
  sakugaFeedbackModule,
  readerModule,
  translationModule,
  playerModule,
  voicesModule,
  batchModule,
  studioSessionModule,
  studioEventsModule,
  createMountedPresentation,
  mountFeatureFixture,
  mountStudioFixture,
  disposeAll,
};

if (typeof window !== "undefined") {
  window.__studioFixture = fixtureApi;
}

export default fixtureApi;
