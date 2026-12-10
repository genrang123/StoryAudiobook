"use strict";

/*
 * Deferred CJS loader for canonical Sakuga VFX graphics/vendor runtime dependencies.
 *
 * Uses function-scoped require() so esbuild wraps each file as a lazy __commonJS factory
 * inside studio-react.js rather than executing top-level side effects at bundle load time.
 * This keeps:
 *  - src/story_audiobook/web/static/components/sakuga-core.js as the single canonical core
 *    (shared with /assets/sakuga-fx.js and /assets/slider.js),
 *  - src/story_audiobook/web/static/components/sakuga-slider.js as the single canonical slider
 *    (shared with /assets/slider.js), and
 *  - src/story_audiobook/web/static/{button,toast,tabs,progress}.js completely unmodified
 *    (exact pinned upstream SHA-256 hashes), loaded only in Studio mode after sakuga-core.js.
 */

let coreLoaded = false;
let vendorLoaded = false;
let sliderLoaded = false;

function ensureSakugaCore() {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return null;
  }
  if (!coreLoaded || !window.SakugaFX || window.StoryAudiobookSakugaFX !== window.SakugaFX) {
    require("../../../../src/story_audiobook/web/static/components/sakuga-core.js");
    coreLoaded = true;
  }
  return window.SakugaFX || null;
}

function registerVendorSakugaControls() {
  const fx = ensureSakugaCore();
  if (!fx) {
    return null;
  }
  if (!vendorLoaded) {
    require("../../../../src/story_audiobook/web/static/button.js");
    require("../../../../src/story_audiobook/web/static/toast.js");
    require("../../../../src/story_audiobook/web/static/tabs.js");
    require("../../../../src/story_audiobook/web/static/progress.js");
    vendorLoaded = true;
  }
  return fx;
}

function registerCanonicalSliderControl() {
  const fx = ensureSakugaCore();
  if (!fx) {
    return null;
  }
  if (!sliderLoaded) {
    require("../../../../src/story_audiobook/web/static/components/sakuga-slider.js");
    sliderLoaded = true;
  }
  return fx;
}

module.exports = {
  ensureSakugaCore,
  registerVendorSakugaControls,
  registerCanonicalSliderControl,
};
