/**
 * Pure presentation helpers for localized feedback banners, footer status,
 * state pills, and className derivation in Settings and Studio dialogs.
 */

export const EMPTY_FEEDBACK = Object.freeze({
  text: "",
  tone: "info",
  i18nKey: "",
  i18nParams: null,
  announce: true,
  role: "",
});

export function createFeedbackDescriptor(
  message = "",
  tone = "info",
  { i18nKey = "", i18nParams = null, announce = true, role = "" } = {},
) {
  const cleanKey = typeof i18nKey === "string" ? i18nKey : "";
  const cleanText = typeof message === "string" ? message : String(message ?? "");
  if (!cleanKey && !cleanText) {
    return EMPTY_FEEDBACK;
  }
  return Object.freeze({
    text: cleanText,
    tone: tone || "info",
    i18nKey: cleanKey,
    i18nParams: i18nParams && typeof i18nParams === "object" ? Object.freeze({ ...i18nParams }) : null,
    announce: announce !== false,
    role: role || "",
  });
}

export function resolveFeedbackText(descriptor, t) {
  if (!descriptor) return "";
  if (descriptor.i18nKey) {
    if (typeof t === "function") {
      return t(descriptor.i18nKey, descriptor.i18nParams || {});
    }
    return descriptor.i18nKey;
  }
  return descriptor.text || "";
}

export function inlineFeedbackClassName(descriptor, defaultTone = "info") {
  if (!descriptor) return "inline-feedback";
  const tone = descriptor.tone || defaultTone;
  if (!tone || tone === "info") return "inline-feedback";
  return `inline-feedback tone-${tone}`;
}

export function footerStatusClassName(descriptor) {
  if (!descriptor) return "footer-status";
  if (descriptor.tone === "error") return "footer-status is-error";
  if (descriptor.tone === "success") return "footer-status is-success";
  return "footer-status";
}

export function statePillClassName(stateValue) {
  if (stateValue === "verified") return "state-pill state-current";
  if (stateValue === "missing") return "state-pill state-uncertain";
  return "state-pill";
}

export function createErrorSource(kind, extra = null) {
  if (!kind) return null;
  return Object.freeze({
    kind,
    ...(extra && typeof extra === "object" ? extra : {}),
  });
}
