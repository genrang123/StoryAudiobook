import runtimeBridge from "./runtimeBridge.cjs";
import { registerSakugaButton } from "./button.jsx";
import { registerSakugaAction } from "./action.jsx";
import { registerSakugaSelect } from "./select.jsx";
import { registerSakugaChoiceRow } from "./choiceRow.jsx";
import { registerSakugaToggle } from "./toggle.jsx";
import { registerSakugaCheckbox } from "./checkbox.jsx";
import { registerSakugaInput } from "./input.jsx";
import { registerSakugaTabs } from "./tabs.jsx";
import { registerSakugaProgress } from "./progress.jsx";
import { registerSakugaToast } from "./toast.jsx";

export const DEMO_ROOT_ID = "studio-controls-demo-root";
const STUDIO_ROOT_ID = "studio-app-root";

let initializedMode = null;

export function ensureSakugaCore() {
  return runtimeBridge.ensureSakugaCore();
}

export function resolveSakugaMode(options = {}) {
  if (options && (options.mode === "studio" || options.mode === "demo")) {
    return options.mode;
  }
  if (typeof document !== "undefined" && typeof document.getElementById === "function") {
    const hasDemoRoot = Boolean(document.getElementById(DEMO_ROOT_ID));
    const hasStudioRoot = Boolean(document.getElementById(STUDIO_ROOT_ID));
    if (hasDemoRoot && !hasStudioRoot) {
      return "demo";
    }
  }
  return "studio";
}

/**
 * Consolidated once-per-page initializer for the Sakuga VFX engine, pinned upstream
 * vendor controls (Studio mode), canonical <sakuga-slider>, and all React-rendered
 * first-party Sakuga custom elements.
 *
 * Order is critical:
 *  1. Canonical sakuga-core.js initializes window.SakugaFX === window.StoryAudiobookSakugaFX
 *     so unmodified vendor controls reuse the CSP-clean, sleep-when-settled core instead of
 *     injecting inline <style> tags.
 *  2. In Studio mode, the 4 unmodified pinned upstream vendor files (button/toast/tabs/progress)
 *     register their authentic custom elements first.
 *  3. Canonical sakuga-slider.js registers <sakuga-slider> (shared with /assets/slider.js).
 *  4. First-party React-rendered controls register their tags; legacy demo fallback tags
 *     (<sakuga-button>, <sakuga-tabs>, <sakuga-progress>, <sakuga-toast>) are skipped via
 *     fx.define() when vendor controls already claimed them in Studio mode, and claim those
 *     tags cleanly in Demo mode.
 */
export function registerSakugaControls(options = {}) {
  const mode = resolveSakugaMode(options);
  const includeVendor =
    options && options.includeVendor !== undefined
      ? Boolean(options.includeVendor)
      : mode !== "demo";

  const fx = ensureSakugaCore();
  if (!fx) {
    return { fx: null, mode, includeVendor };
  }

  if (initializedMode === mode && (!includeVendor || (typeof customElements !== "undefined" && customElements.get("sakuga-button")))) {
    return { fx, mode, includeVendor };
  }

  if (includeVendor) {
    runtimeBridge.registerVendorSakugaControls();
  }

  runtimeBridge.registerCanonicalSliderControl();

  registerSakugaButton(fx);
  registerSakugaAction(fx);
  registerSakugaSelect(fx);
  registerSakugaChoiceRow(fx);
  registerSakugaToggle(fx);
  registerSakugaCheckbox(fx);
  registerSakugaInput(fx);
  registerSakugaTabs(fx);
  registerSakugaProgress(fx);
  registerSakugaToast(fx);

  initializedMode = mode;
  return { fx, mode, includeVendor };
}
