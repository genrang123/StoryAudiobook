import React, { createContext, useContext, useEffect, useLayoutEffect, useMemo } from "react";
import {
  EMPTY_PROPS,
  OMNI_EMOTION_KEYS,
  OMNI_OPTIONAL_EMOTIONS,
  OPTIONAL_SESSION_ACTIONS,
  REQUIRED_SESSION_ACTIONS,
  createDrawerAndChromeEventBindings,
  createSettingsEventBindings,
  createUploadAndProjectEventBindings,
  createVoiceAndOmniEventBindings,
  createWorkspaceAndOutputEventBindings,
  installOmniBatchBridge,
  installWindowAndDocumentEffects,
} from "./events/index.js";

function createInertEmotionMap(keys) {
  const map = {};
  for (const key of keys) {
    map[key] = EMPTY_PROPS;
  }
  return Object.freeze(map);
}

const INERT_STUDIO_EVENTS = Object.freeze({
  active: false,
  session: null,
  uploadsAndProjects: Object.freeze({}),
  workspaceAndOutput: Object.freeze({}),
  voicesAndOmni: Object.freeze({
    omniVoiceFiles: createInertEmotionMap(OMNI_EMOTION_KEYS),
    omniVoiceClearBtns: createInertEmotionMap(OMNI_EMOTION_KEYS),
    omniVoiceRemoveChecks: createInertEmotionMap(OMNI_OPTIONAL_EMOTIONS),
  }),
  settings: Object.freeze({}),
  drawersAndChrome: Object.freeze({}),
});

const useIsomorphicLayoutEffect =
  typeof window !== "undefined" && typeof document !== "undefined" ? useLayoutEffect : useEffect;

export const StudioEventsContext = createContext(INERT_STUDIO_EVENTS);

/**
 * Bind React JSX event props & focused native/browser-only effects for the
 * Studio shell from a `createStudioSession()` instance.
 *
 * Outside this provider (such as build-time SSR via `renderToString`), all
 * hooks return inert empty prop maps so components render cleanly with zero
 * browser side effects.
 */
export function StudioEventsProvider({ session, children }) {
  const value = useMemo(() => {
    if (!session) return INERT_STUDIO_EVENTS;
    return {
      active: true,
      session,
      uploadsAndProjects: createUploadAndProjectEventBindings(session),
      workspaceAndOutput: createWorkspaceAndOutputEventBindings(session),
      voicesAndOmni: createVoiceAndOmniEventBindings(session),
      settings: createSettingsEventBindings(session),
      drawersAndChrome: createDrawerAndChromeEventBindings(session),
    };
  }, [session]);

  useIsomorphicLayoutEffect(() => {
    if (!session) return undefined;
    return installWindowAndDocumentEffects(session);
  }, [session]);

  useIsomorphicLayoutEffect(() => {
    if (!session) return undefined;
    return installOmniBatchBridge(session);
  }, [session]);

  useIsomorphicLayoutEffect(() => {
    if (!session || !session.state) return;
    const toggle = session.els && session.els.phaseAutoToggle;
    if (!toggle) return;
    const desired = Boolean(session.state.phaseAutoEnabled);
    const isUpgraded = Boolean(
      typeof customElements !== "undefined" &&
      typeof customElements.get === "function" &&
      customElements.get("sakuga-toggle"),
    );
    if (isUpgraded) {
      toggle.checked = desired;
    } else {
      if (typeof toggle.toggleAttribute === "function") {
        toggle.toggleAttribute("checked", desired);
      }
      if ("checked" in toggle) {
        toggle.checked = desired;
      }
    }
  }, [session]);

  return (
    <StudioEventsContext.Provider value={value}>
      {children}
    </StudioEventsContext.Provider>
  );
}

export function useStudioEvents() {
  return useContext(StudioEventsContext);
}

export function useUploadAndProjectEvents() {
  return useContext(StudioEventsContext).uploadsAndProjects;
}

export function useWorkspaceAndOutputEvents() {
  return useContext(StudioEventsContext).workspaceAndOutput;
}

export function useVoiceAndOmniEvents() {
  return useContext(StudioEventsContext).voicesAndOmni;
}

export function useSettingsEvents() {
  return useContext(StudioEventsContext).settings;
}

export function useDrawerAndChromeEvents() {
  return useContext(StudioEventsContext).drawersAndChrome;
}

/**
 * Helper to resolve JSX event props for a single control inside a feature map,
 * defaulting to an inert empty object outside `StudioEventsProvider` (SSR).
 */
export function bindStudioControlProps(featureEvents, controlKey) {
  if (!featureEvents || !controlKey) return EMPTY_PROPS;
  return featureEvents[controlKey] || EMPTY_PROPS;
}

export {
  EMPTY_PROPS,
  OPTIONAL_SESSION_ACTIONS,
  REQUIRED_SESSION_ACTIONS,
};
