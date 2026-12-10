import React, { useEffect, useLayoutEffect, useRef } from "react";
import { SettingsTtsInstallCard } from "../components/SettingsInstallCard.jsx";
import { composeRefs, useSettingsPresentation, useSettingsSession } from "./hooks.js";
import { useI18n } from "../../../i18n/index.jsx";

const useIsomorphicLayoutEffect =
  typeof window !== "undefined" && typeof document !== "undefined"
    ? useLayoutEffect
    : useEffect;

/**
 * Shared declarative React slot for TTS model installation cards across Settings,
 * Voice Assignment dialog, Output sidebar, Phase 3 fallback panel, and Phase 3
 * voices subview.
 *
 * Retains focused native focus-management effects:
 * - Moves focus to `.tts-install-card` when a CTA disables while focused.
 * - Restores focus via `focusFallback()` when the slot hides or removes its CTA
 *   while holding focus.
 */
export function TtsInstallSlot({
  slot = null,
  id,
  className = "tts-install-slot",
  ariaLabel = "",
  dataI18nAttrs,
  externalBridge = false,
  slotRef = null,
}) {
  const containerRef = useRef(null);
  const wasVisibleRef = useRef(false);
  const lastFocusSeqRef = useRef((slot && slot.focusRequestSeq) || 0);
  const lastFallbackSeqRef = useRef((slot && slot.focusFallbackSeq) || 0);

  const visible = Boolean(!externalBridge && slot && slot.visible && slot.view && slot.view.visible);

  useIsomorphicLayoutEffect(() => {
    if (externalBridge) return;
    const container = containerRef.current;
    const prevVisible = wasVisibleRef.current;
    wasVisibleRef.current = visible;

    if (
      slot &&
      slot.focusFallbackSeq &&
      slot.focusFallbackSeq !== lastFallbackSeqRef.current
    ) {
      lastFallbackSeqRef.current = slot.focusFallbackSeq;
      if (typeof slot.focusFallback === "function") {
        slot.focusFallback();
      }
      return;
    }

    if (!visible) {
      if (prevVisible && container && slot && typeof slot.focusFallback === "function") {
        const doc = container.ownerDocument || (typeof document !== "undefined" ? document : null);
        const activeEl = doc ? doc.activeElement : null;
        if (activeEl && typeof container.contains === "function" && container.contains(activeEl)) {
          slot.focusFallback();
        }
      }
      return;
    }

    if (
      container &&
      slot &&
      slot.focusRequestSeq &&
      slot.focusRequestSeq !== lastFocusSeqRef.current
    ) {
      lastFocusSeqRef.current = slot.focusRequestSeq;
      const cardEl =
        typeof container.querySelector === "function"
          ? container.querySelector(".tts-install-card")
          : null;
      if (cardEl && typeof cardEl.focus === "function") {
        try {
          cardEl.focus();
        } catch (_err) {
          // Ignore focus errors in detached environments.
        }
      }
    }
  }, [externalBridge, visible, slot]);

  const mergedRef = composeRefs(containerRef, slotRef);

  if (externalBridge) {
    return (
      <div
        ref={mergedRef}
        id={id}
        className={className}
        role="region"
        aria-label={ariaLabel}
        data-i18n-attrs={dataI18nAttrs}
      />
    );
  }

  return (
    <div
      ref={mergedRef}
      id={id}
      className={className}
      role="region"
      aria-label={ariaLabel}
      data-i18n-attrs={dataI18nAttrs}
      hidden={!visible}
    >
      {visible ? (
        <SettingsTtsInstallCard
          view={slot.view}
          compact={Boolean(slot.compact)}
          engine={slot.engine || ""}
          defaultTitle={slot.defaultTitle || ""}
          defaultProgressAriaLabel={slot.defaultProgressAriaLabel || ""}
          defaultCtaAriaLabel={slot.defaultCtaAriaLabel || ""}
          showSettingsLink={Boolean(slot.showSettingsLink)}
          settingsLinkLabel={slot.settingsLinkLabel || ""}
          onOpenSettings={slot.onOpenSettings}
          onInstall={slot.onInstall}
        />
      ) : null}
    </div>
  );
}

export function SettingsInstallSlot({
  slotKey,
  id,
  className = "tts-install-slot",
  ariaLabel = "Cài mô hình giọng đọc",
  sessionOverride = null,
}) {
  const { t } = useI18n();
  const session = useSettingsSession(sessionOverride);
  const slot = useSettingsPresentation((snap) => snap.installSlots[slotKey], sessionOverride);

  return (
    <TtsInstallSlot
      slot={session ? slot : null}
      id={id}
      className={className}
      ariaLabel={t(ariaLabel)}
      dataI18nAttrs="aria-label"
    />
  );
}
