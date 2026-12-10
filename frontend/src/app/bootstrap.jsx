import React from "react";
import { applyPrepaintLocale, clearPendingPaintClass } from "../i18n/prepaint.js";
import { mountSingleRoot } from "./runtime.jsx";
import { DEMO_ROOT_ID, registerSakugaControls } from "../shared/sakuga/controls.jsx";
import { StudioControlsDemo } from "../shared/sakuga/demo.jsx";
import { SHELL_ROOT_ID } from "./documentTemplate.mjs";
import { createStudioEnvironment } from "./environment.jsx";

const bootedDocuments = new WeakSet();

export function bootApplication(win = window) {
  const doc = win.document;
  if (bootedDocuments.has(doc)) return;
  bootedDocuments.add(doc);
  applyPrepaintLocale({ window: win, document: doc });

  function mount() {
    try {
      const studio = doc.getElementById(SHELL_ROOT_ID);
      if (studio) {
        const app = createStudioEnvironment({ window: win, document: doc, exposeGlobals: true });
        app.mount(studio, { hydrate: true, autoStart: true });
        return;
      }
      const gallery = doc.getElementById(DEMO_ROOT_ID);
      if (gallery) {
        registerSakugaControls({ mode: "demo" });
        mountSingleRoot(gallery, <StudioControlsDemo />, { hydrate: false });
      } else if (doc.querySelector('[data-studio-app="controls"]')) {
        registerSakugaControls({ mode: "studio" });
      }
    } finally {
      clearPendingPaintClass(doc);
    }
  }

  if (doc.readyState === "loading") {
    doc.addEventListener("DOMContentLoaded", mount, { once: true });
  } else {
    mount();
  }
}
