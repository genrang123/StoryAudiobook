import React from "react";
import * as defaultViews from "./views.js";
import * as i18nModule from "../i18n/index.jsx";
import * as sakugaControlsModule from "../shared/sakuga/controls.jsx";
import * as sakugaFeedbackModule from "../shared/sakuga/feedback.jsx";
import * as readerModule from "../features/reader/reader.jsx";
import * as translationModule from "../features/reader/translation.jsx";
import * as playerModule from "../features/player/player.jsx";
import * as voicesModule from "../features/voices/voices.jsx";
import * as batchModule from "../features/voices/batch.jsx";
import * as studioSessionModule from "../features/studio/createStudioSession.js";
import * as studioEventsModule from "../features/studio/StudioEvents.jsx";
import { createPortalStore, createPresentationService } from "./portalStore.jsx";
import { StudioApp } from "./StudioApp.jsx";
import { createWindowFacadeManager } from "./facades.js";
import { mountSingleRoot } from "./runtime.jsx";

export { createPortalStore, createPresentationService, StudioApp };

const FEATURE_KEYS = Object.freeze([
  "i18n",
  "feedback",
  "reader",
  "translation",
  "player",
  "voices",
  "batch",
]);

/**
 * Features whose `.Component` is a headless/portal/dialog controller subtree
 * intended to live permanently inside `<FeatureSubtrees />` of the single Studio
 * React root (`batch` renders the `<dialog id="omni-batch-voice-dialog">`).
 *
 * `<ListeningDock />` lives directly inside `<StudioShell />` (binding
 * `services.player` via session / `PlayerFeatureContext`), while host-targeted
 * workspace features (`reader`, `translation`, `voices`) mount their React views
 * into their dynamic workspace hosts via `services.presentation.render(host, el)`
 * (portaled through `<PortalOutlets />` in the same single root) so they never
 * duplicate DOM IDs or render outside their workspace containers.
 */
const ROOT_SUBTREE_FEATURE_KEYS = new Set(["batch"]);

function defaultWindow() {
  return typeof window !== "undefined" ? window : null;
}

function defaultDocument(win) {
  if (win && typeof win === "object" && "document" in win) {
    return win.document || null;
  }
  return typeof document !== "undefined" ? document : null;
}

function clearPendingClass(doc) {
  if (typeof i18nModule.clearPendingPaintClass === "function") {
    i18nModule.clearPendingPaintClass(doc);
    return;
  }
  const html = doc && doc.documentElement;
  if (html && html.classList && typeof html.classList.remove === "function") {
    html.classList.remove("i18n-pending");
  }
}

export function createProductionFactories() {
  return {
    createI18n: i18nModule.createI18n,
    StudioI18nProvider: i18nModule.StudioI18nProvider || null,
    registerSakugaControls: sakugaControlsModule.registerSakugaControls,
    createFeedbackFeature: sakugaFeedbackModule.createFeedbackFeature,
    createReaderFeature: readerModule.createReaderFeature,
    createAvatarSvg: readerModule.createAvatarSvg || null,
    initialsFor: readerModule.initialsFor || null,
    createTranslationFeature: translationModule.createTranslationFeature,
    createPlayerFeature: playerModule.createPlayerFeature,
    createVoicesFeature: voicesModule.createVoicesFeature,
    createBatchFeature: batchModule.createBatchFeature,
    createStudioSession: studioSessionModule.createStudioSession,
    StudioEventsProvider: studioEventsModule.StudioEventsProvider || null,
  };
}

function resolveAvatarsService(reader, factories, explicitAvatars) {
  if (explicitAvatars !== undefined) {
    return explicitAvatars;
  }
  if (reader && reader.avatars && typeof reader.avatars === "object") {
    return reader.avatars;
  }
  const createAvatarSvg =
    (reader && typeof reader.createAvatarSvg === "function" && reader.createAvatarSvg) ||
    (factories && typeof factories.createAvatarSvg === "function" && factories.createAvatarSvg) ||
    null;
  const initialsFor =
    (reader && typeof reader.initialsFor === "function" && reader.initialsFor) ||
    (factories && typeof factories.initialsFor === "function" && factories.initialsFor) ||
    null;
  if (createAvatarSvg || initialsFor) {
    return { createAvatarSvg, initialsFor };
  }
  return null;
}

function shouldMountRootSubtree(name, feature, explicitKeys) {
  if (!feature || typeof feature.Component !== "function") {
    return false;
  }
  if (feature.mountInRoot === true) return true;
  if (feature.mountInRoot === false) return false;
  if (explicitKeys) {
    return explicitKeys.has(name);
  }
  return ROOT_SUBTREE_FEATURE_KEYS.has(name);
}

/**
 * Reusable Studio application environment & lifecycle factory.
 *
 * Used by both production Studio boot (`frontend/src/app/bootstrap.jsx`) and
 * isolated React fixture tests (via the frontend build API).
 *
 * Options:
 * - `window` / `document` / `storage`: optional browser/DOM overrides for fixtures.
 * - `views`: extra or override React view map merged with `frontend/src/app/views.js`.
 * - `portalStore`: optional pre-built single-root portal store.
 * - `factories`: override any factory (`createI18n`, `createReaderFeature`, `createPlayerFeature`,
 *   `createTranslationFeature`, `createVoicesFeature`, `createBatchFeature`,
 *   `createFeedbackFeature`, `registerSakugaControls`, `createStudioSession`,
 *   `StudioEventsProvider`, `StudioI18nProvider`). Pass `null` to skip a factory.
 * - `services`: pre-built service overrides (`i18n`, `reader`, `player`, `translation`,
 *   `voices`, `batch`, `feedback`, `avatars`, `sakuga`, `apiRequest`, etc.).
 * - `features`: optional iterable of feature keys to initialize (defaults to all).
 * - `rootSubtreeFeatures`: optional iterable of feature keys whose `.Component` should be
 *   mounted into `<FeatureSubtrees />` of the single root (defaults to `["batch"]`).
 * - `includeSession`: whether to construct `createStudioSession(services)` (default `true`).
 * - `includeShell`: whether `mount()` renders `<StudioShell />` (default `true`).
 * - `registerControls`: whether to invoke `registerSakugaControls` during `initialize()` (default `true`).
 * - `controlsMode`: optional mode forwarded to `registerSakugaControls` (`"studio"` or `"demo"`).
 * - `exposeGlobals`: whether to install backward-compatible `window.StoryAudiobook*` /
 *   `window.StudioI18n` facades (default `false`; enabled by production bootstrap).
 * - `applyI18nDocument`: whether `<StudioI18nProvider>` / `initialize()` applies DOM i18n (default `true`).
 * - `i18nOptions`: extra options forwarded to `createI18n(...)`.
 *
 * Returned environment handle:
 * - `services`: shared service container `{ presentation, i18n, reader, player, translation, voices, batch, feedback, avatars, sakuga, window, document }`.
 * - `portalStore`: single-root portal & feature-subtree external store.
 * - `session`: Studio session instance (once initialized when `includeSession` is true).
 * - `mount(host, mountOptions)`: hydrate/create the single React root on `host`, initialize
 *   features after the DOM shell exists, attach providers/subtrees, and optionally call `start()`.
 * - `initialize()`: initialize features/session against an already-existing DOM shell.
 * - `start()`: run `session.start()` once.
 * - `installFacades()` / `uninstallFacades()`: manage tracked `window.*` public facades.
 * - `dispose()`: deterministically dispose session, features, portals, facades, and React root.
 */
export function createStudioEnvironment(options = {}) {
  const win =
    Object.prototype.hasOwnProperty.call(options, "window") ? options.window : defaultWindow();
  const doc =
    Object.prototype.hasOwnProperty.call(options, "document") ? options.document : defaultDocument(win);

  const factories = {
    ...createProductionFactories(),
    ...(options.factories || {}),
  };

  const allowedFeatures =
    Array.isArray(options.features) || options.features instanceof Set
      ? new Set(options.features)
      : null;

  const explicitSubtreeKeys =
    Array.isArray(options.rootSubtreeFeatures) || options.rootSubtreeFeatures instanceof Set
      ? new Set(options.rootSubtreeFeatures)
      : null;

  const includeSession = options.includeSession !== false;
  const registerControls = options.registerControls !== false;
  const controlsMode = options.controlsMode || "studio";
  const exposeGlobals = Boolean(options.exposeGlobals);
  const applyI18nDocument = options.applyI18nDocument !== false;

  const mergedViews = {
    ...(defaultViews || {}),
    ...(options.views || {}),
  };

  const portalStore = options.portalStore || createPortalStore({ initialReady: false });
  const presentation = createPresentationService({
    views: mergedViews,
    portalStore,
  });

  const providedServices =
    options.services && typeof options.services === "object" ? options.services : {};

  const services = {
    ...providedServices,
    window: win,
    document: doc,
    presentation,
    i18n: Object.prototype.hasOwnProperty.call(providedServices, "i18n")
      ? providedServices.i18n
      : null,
    sakuga: Object.prototype.hasOwnProperty.call(providedServices, "sakuga")
      ? providedServices.sakuga
      : null,
    feedback: Object.prototype.hasOwnProperty.call(providedServices, "feedback")
      ? providedServices.feedback
      : null,
    reader: Object.prototype.hasOwnProperty.call(providedServices, "reader")
      ? providedServices.reader
      : null,
    avatars: Object.prototype.hasOwnProperty.call(providedServices, "avatars")
      ? providedServices.avatars
      : null,
    translation: Object.prototype.hasOwnProperty.call(providedServices, "translation")
      ? providedServices.translation
      : null,
    player: Object.prototype.hasOwnProperty.call(providedServices, "player")
      ? providedServices.player
      : null,
    voices: Object.prototype.hasOwnProperty.call(providedServices, "voices")
      ? providedServices.voices
      : null,
    batch: Object.prototype.hasOwnProperty.call(providedServices, "batch")
      ? providedServices.batch
      : null,
  };

  if (Object.prototype.hasOwnProperty.call(options, "storage")) {
    services.storage = options.storage;
  }

  const ownedDisposables = [];
  const facadeManager = createWindowFacadeManager(win);

  let i18nCreated = false;
  let initialized = false;
  let started = false;
  let disposed = false;
  let rootHandle = null;
  let session = options.session || null;

  function isFeatureEnabled(key) {
    if (Object.prototype.hasOwnProperty.call(providedServices, key)) {
      return true;
    }
    return !allowedFeatures || allowedFeatures.has(key);
  }

  function trackDisposable(name, instance) {
    if (instance && typeof instance.dispose === "function") {
      ownedDisposables.push({ name, instance });
    }
  }

  /**
   * Create the i18n service without mutating the DOM (`prepaint: false`, `exposeGlobal: false`)
   * so `<StudioI18nProvider>` can be kept at a stable outer fiber position from hydration onward.
   */
  function ensureI18nCreated() {
    if (i18nCreated) return services.i18n;
    i18nCreated = true;

    if (
      isFeatureEnabled("i18n") &&
      !Object.prototype.hasOwnProperty.call(providedServices, "i18n") &&
      typeof factories.createI18n === "function"
    ) {
      const i18nConfig = {
        window: win,
        document: doc,
        prepaint: false,
        exposeGlobal: false,
        ...(Object.prototype.hasOwnProperty.call(options, "storage")
          ? { storage: options.storage }
          : {}),
        ...(options.i18nOptions || {}),
      };
      services.i18n = factories.createI18n(i18nConfig);
      trackDisposable("i18n", services.i18n);
    }
    return services.i18n;
  }

  function registerFeatureSubtrees() {
    for (const key of FEATURE_KEYS) {
      const feature = services[key];
      if (shouldMountRootSubtree(key, feature, explicitSubtreeKeys)) {
        const FeatureComp = feature.Component;
        portalStore.setSubtree(
          `feature:${key}`,
          React.createElement(FeatureComp, { feature, services, session }),
          { sync: false },
        );
      }
    }
    if (session && typeof session.Component === "function" && session.mountInRoot !== false) {
      const SessionComp = session.Component;
      portalStore.setSubtree(
        "feature:session",
        React.createElement(SessionComp, { session, services }),
        { sync: false },
      );
    }
  }

  function attachRuntime() {
    registerFeatureSubtrees();
    portalStore.setRuntime(
      {
        ready: true,
        EventsProvider: includeSession ? factories.StudioEventsProvider || null : null,
        session: includeSession ? session : null,
        I18nProvider: services.i18n ? factories.StudioI18nProvider || null : null,
        i18n: services.i18n || null,
        applyI18nDocument,
      },
      { sync: true },
    );

    if (applyI18nDocument && doc) {
      const providerApplies = Boolean(
        rootHandle && services.i18n && factories.StudioI18nProvider,
      );
      if (!providerApplies && services.i18n && typeof services.i18n.apply === "function") {
        services.i18n.apply(doc);
      }
      clearPendingClass(doc);
    }
  }

  function initialize() {
    if (disposed) {
      throw new Error("Cannot initialize a disposed StudioEnvironment.");
    }
    if (initialized) {
      return services;
    }
    initialized = true;

    // 1) Ensure i18n service exists so custom elements and all features receive `services.i18n`.
    ensureI18nCreated();

    if (exposeGlobals && services.i18n) {
      facadeManager.installKey("StudioI18n", services.i18n);
    }

    // 2) Register Sakuga custom elements after shell hydration (and after i18n exists).
    if (registerControls && typeof factories.registerSakugaControls === "function") {
      const sakugaResult = factories.registerSakugaControls({
        mode: controlsMode,
        window: win,
        document: doc,
        i18n: services.i18n,
      });
      if (!Object.prototype.hasOwnProperty.call(providedServices, "sakuga")) {
        const resolvedFx =
          sakugaResult && typeof sakugaResult === "object" && "fx" in sakugaResult
            ? sakugaResult.fx
            : sakugaResult;
        services.sakuga = resolvedFx || (win && win.SakugaFX ? win.SakugaFX : null);
      }
    }

    // 3) Sakuga feedback feature
    if (
      isFeatureEnabled("feedback") &&
      !Object.prototype.hasOwnProperty.call(providedServices, "feedback") &&
      typeof factories.createFeedbackFeature === "function"
    ) {
      services.feedback = factories.createFeedbackFeature({
        ...services,
        win,
        doc,
        getFx: () =>
          services.sakuga || (win && (win.SakugaFX || win.StoryAudiobookSakugaFX)) || null,
        exposeGlobal: false,
      });
      trackDisposable("feedback", services.feedback);
    }

    // 4) Reader & Avatars
    if (
      isFeatureEnabled("reader") &&
      !Object.prototype.hasOwnProperty.call(providedServices, "reader") &&
      typeof factories.createReaderFeature === "function"
    ) {
      services.reader = factories.createReaderFeature(services);
      trackDisposable("reader", services.reader);
    }
    services.avatars = resolveAvatarsService(
      services.reader,
      factories,
      Object.prototype.hasOwnProperty.call(providedServices, "avatars")
        ? providedServices.avatars
        : undefined,
    );

    // 5) Translation, Player, Voices, Batch features
    if (
      isFeatureEnabled("translation") &&
      !Object.prototype.hasOwnProperty.call(providedServices, "translation") &&
      typeof factories.createTranslationFeature === "function"
    ) {
      services.translation = factories.createTranslationFeature(services);
      trackDisposable("translation", services.translation);
    }

    if (
      isFeatureEnabled("player") &&
      !Object.prototype.hasOwnProperty.call(providedServices, "player") &&
      typeof factories.createPlayerFeature === "function"
    ) {
      services.player = factories.createPlayerFeature(services);
      trackDisposable("player", services.player);
    }

    if (
      isFeatureEnabled("voices") &&
      !Object.prototype.hasOwnProperty.call(providedServices, "voices") &&
      typeof factories.createVoicesFeature === "function"
    ) {
      services.voices = factories.createVoicesFeature(services);
      trackDisposable("voices", services.voices);
    }

    if (
      isFeatureEnabled("batch") &&
      !Object.prototype.hasOwnProperty.call(providedServices, "batch") &&
      typeof factories.createBatchFeature === "function"
    ) {
      services.batch = factories.createBatchFeature(services);
      trackDisposable("batch", services.batch);
    }

    // 6) Studio session coordinator (after DOM shell & all feature services exist)
    if (includeSession && !session && typeof factories.createStudioSession === "function") {
      session = factories.createStudioSession(services);
      trackDisposable("session", session);
    }

    if (exposeGlobals) {
      facadeManager.installFromEnvironment(env);
    }

    attachRuntime();
    return services;
  }

  function mount(host, mountOptions = {}) {
    if (disposed) {
      throw new Error("Cannot mount a disposed StudioEnvironment.");
    }
    if (!host || typeof host !== "object") {
      throw new Error("StudioEnvironment.mount(host) requires a valid DOM container.");
    }
    if (rootHandle && !rootHandle.isUnmounted()) {
      return env;
    }

    const includeShell =
      mountOptions.includeShell !== undefined
        ? Boolean(mountOptions.includeShell)
        : options.includeShell !== false;
    const hydrate =
      mountOptions.hydrate !== undefined ? Boolean(mountOptions.hydrate) : includeShell;

    // Create i18n instance (no DOM side effects) before hydrating so provider tree shape
    // stays identical between hydration and post-hydration runtime attachment.
    ensureI18nCreated();

    const EventsProvider = includeSession ? factories.StudioEventsProvider || null : null;
    const I18nProvider = services.i18n ? factories.StudioI18nProvider || null : null;

    // 1) Hydrate or mount the single React root FIRST so the DOM shell exists
    //    and matches build-time SSR byte-for-byte with zero hydration mismatch.
    rootHandle = mountSingleRoot(
      host,
      React.createElement(StudioApp, {
        portalStore,
        includeShell,
        EventsProvider,
        I18nProvider,
        i18n: services.i18n,
      }),
      {
        hydrate,
        portalStore,
        onRecoverableError: mountOptions.onRecoverableError || options.onRecoverableError,
      },
    );

    // 2) Initialize services, custom controls, session, facades, and attach feature subtrees.
    initialize();

    // 3) Optionally kick off the session startup sequence.
    if (mountOptions.autoStart === true) {
      start();
    }

    return env;
  }

  function start() {
    if (disposed || started) {
      return undefined;
    }
    if (!initialized) {
      initialize();
    }
    started = true;
    if (session && typeof session.start === "function") {
      return session.start();
    }
    return undefined;
  }

  function installFacades() {
    facadeManager.installFromEnvironment(env);
  }

  function uninstallFacades() {
    facadeManager.uninstall();
  }

  function dispose() {
    if (disposed) return;
    disposed = true;

    // Dispose in reverse creation order (session first, then features, then i18n).
    for (let i = ownedDisposables.length - 1; i >= 0; i -= 1) {
      const entry = ownedDisposables[i];
      try {
        entry.instance.dispose();
      } catch (_err) {
        // Ensure every remaining disposable and React root still cleans up.
      }
    }
    ownedDisposables.length = 0;

    try {
      portalStore.dispose();
    } catch (_err) {
      // Ignore portal cleanup errors during teardown.
    }

    facadeManager.uninstall();

    if (rootHandle && !rootHandle.isUnmounted()) {
      const handle = rootHandle;
      rootHandle = null;
      try {
        handle.unmount();
      } catch (_err) {
        // Ignore unmount errors during teardown.
      }
    }
  }

  const env = {
    services,
    portalStore,
    get session() {
      return session;
    },
    get root() {
      return rootHandle;
    },
    get initialized() {
      return initialized;
    },
    get started() {
      return started;
    },
    get disposed() {
      return disposed;
    },
    mount,
    initialize,
    start,
    installFacades,
    uninstallFacades,
    dispose,
  };

  return env;
}

/**
 * Convenience wrapper over `createStudioEnvironment` configured for isolated
 * React fixture mounting (no StudioShell, no full StudioSession, no global
 * window mutations unless explicitly requested).
 */
export function createFixtureEnvironment(options = {}) {
  return createStudioEnvironment({
    includeShell: false,
    includeSession: false,
    registerControls: false,
    exposeGlobals: false,
    applyI18nDocument: false,
    ...options,
  });
}
