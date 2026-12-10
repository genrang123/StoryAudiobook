import assert from "node:assert/strict";
import { withBrowserSession } from "./cdp_harness.mjs";

const cfg = JSON.parse(process.argv[2] || "{}");
if (!cfg.url || !cfg.chromeBin || !cfg.espeakModelDir || !cfg.pythonExe) {
  throw new Error("Missing url, chromeBin, espeakModelDir, or pythonExe in config");
}

async function main() {
  await withBrowserSession(
    {
      chromeBin: cfg.chromeBin,
      viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
      reducedMotion: true,
      sessionLabel: "espeak-settings-e2e",
    },
    async (session) => {
      // 1) Open Settings -> TTS tab directly and wait for settings hydration
      await session.navigate(`${cfg.url}/#settings/tts`);
      await session.waitFor(
        `!document.getElementById("settings-page")?.hidden
          && !document.getElementById("settings-panel-tts")?.hidden
          && !document.getElementById("settings-save-btn")?.disabled
          && Boolean(document.getElementById("settings-tts-engine"))`,
        { timeoutMs: 12000, label: "Settings TTS panel opens and hydrates" },
      );

      // 2) Verify #settings-tts-engine contains the eSpeak NG option and select it
      const engineOptions = await session.evalJs(`Array.from(document.querySelectorAll('#settings-tts-engine option')).map(o => ({ value: o.value, text: o.textContent.trim() }))`);
      const espeakOpt = engineOptions.find((o) => o.value === "espeak");
      assert.ok(espeakOpt, `Expected <option value="espeak"> in #settings-tts-engine, got ${JSON.stringify(engineOptions)}`);
      assert.ok(espeakOpt.text.includes("eSpeak NG"), `Expected eSpeak NG label, got ${espeakOpt.text}`);

      await session.evalJs(`(() => {
        const sel = document.getElementById("settings-tts-engine");
        sel.value = "espeak";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);

      await session.waitFor(
        `document.getElementById("settings-tts-engine")?.value === "espeak" && (document.getElementById("settings-tts-guidance")?.textContent || "").includes("CPU")`,
        { timeoutMs: 8000, label: "Selecting espeak updates CPU guidance" },
      );

      const viEspeakState = await session.evalJs(`(() => {
        const dev = document.getElementById("settings-tts-device");
        const hfRow = document.getElementById("settings-tts-hf-cache-row");
        const guidance = document.getElementById("settings-tts-guidance")?.textContent.trim() || "";
        const installCard = document.querySelector("#settings-tts-install .tts-install-card");
        return {
          deviceValue: dev?.value || "",
          deviceDisabled: Boolean(dev?.disabled),
          hfRowHidden: Boolean(hfRow?.hidden),
          guidance,
          installVisible: !document.getElementById("settings-tts-install")?.hidden,
          installEngine: installCard?.dataset?.engine || "",
          installState: installCard?.dataset?.installState || "",
        };
      })()`);
      assert.equal(viEspeakState.deviceValue, "cpu", "eSpeak NG must lock device to CPU");
      assert.equal(viEspeakState.deviceDisabled, true, "eSpeak NG device selector must be disabled (CPU-only)");
      assert.equal(viEspeakState.hfRowHidden, true, "eSpeak NG must hide VieNeu HF cache row");
      assert.ok(viEspeakState.guidance.includes("eSpeak NG") && viEspeakState.guidance.includes("CPU"), `Expected VI CPU guidance, got: ${viEspeakState.guidance}`);
      assert.equal(viEspeakState.installVisible, true, "Uninstalled eSpeak NG must surface install/status card");
      assert.equal(viEspeakState.installEngine, "espeak", `Install card must bind engine=espeak, got ${viEspeakState.installEngine}`);

      // 2b) Verify Supertonic 3 (CPU English-only) option, CPU device lock, and OpenRAIL (e) disclosure link in Settings
      const supertonicCheck = await session.evalJs(`(() => {
        const sel = document.getElementById("settings-tts-engine");
        const hasOpt = Boolean(sel && sel.querySelector('option[value="supertonic"]'));
        if (!hasOpt) return { hasOpt: false };
        sel.value = "supertonic";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
        const dev = document.getElementById("settings-tts-device");
        const hfRow = document.getElementById("settings-tts-hf-cache-row");
        const licNote = document.getElementById("settings-tts-license-note");
        const licLink = document.getElementById("settings-tts-license-link");
        const out = {
          hasOpt: true,
          deviceValue: dev?.value || "",
          deviceDisabled: Boolean(dev?.disabled),
          hfRowHidden: Boolean(hfRow?.hidden),
          licNoteHidden: Boolean(licNote?.hidden),
          licHref: licLink?.getAttribute("href") || "",
        };
        sel.value = "espeak";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
        return out;
      })()`);
      assert.equal(supertonicCheck.hasOpt, true, "Settings TTS selector must include Supertonic 3 option");
      assert.equal(supertonicCheck.deviceValue, "cpu", "Supertonic 3 must lock device to CPU");
      assert.equal(supertonicCheck.deviceDisabled, true, "Supertonic 3 device selector must be disabled");
      assert.equal(supertonicCheck.hfRowHidden, true, "Supertonic 3 must hide VieNeu HF cache row");
      assert.equal(supertonicCheck.licNoteHidden, false, "Supertonic 3 must display OpenRAIL (e) disclosure note in Settings");
      assert.ok(supertonicCheck.licHref.includes("Supertone/supertonic-3"), `Expected official Supertonic 3 OpenRAIL link, got: ${supertonicCheck.licHref}`);

      // 3) Live EN locale switch translates option + CPU guidance cleanly without Vietnamese diacritics
      await session.evalJs(`window.StudioI18n.setLocale("en", { persist: false })`);
      await session.waitFor(
        `/CPU[- ]only/i.test(document.getElementById("settings-tts-guidance")?.textContent || "")`,
        { timeoutMs: 6000, label: "EN locale updates espeak CPU guidance" },
      );
      const enGuidance = await session.evalJs(`({
        guidance: document.getElementById("settings-tts-guidance")?.textContent.trim() || "",
        optionText: document.querySelector('#settings-tts-engine option[value="espeak"]')?.textContent.trim() || "",
      })`);
      assert.ok(enGuidance.guidance.includes("eSpeak NG") && enGuidance.guidance.includes("CPU"), `Unexpected EN guidance: ${enGuidance.guidance}`);
      assert.ok(!/[àáảãạăắằẳẵặâấầẩẫậđèéẻẽẹêếềểễệìíỉĩịòóỏõọôốồổỗộơớờởỡợùúủũụưứừửữựỳýỷỹỵ]/i.test(enGuidance.guidance), `Leftover VI diacritics in EN guidance: ${enGuidance.guidance}`);
      assert.ok(enGuidance.optionText.includes("eSpeak NG") && enGuidance.optionText.includes("US English"), `Expected localized EN option text, got ${enGuidance.optionText}`);

      // Switch back to VI before saving & continuing Studio checks
      await session.evalJs(`window.StudioI18n.setLocale("vi", { persist: false })`);
      await session.waitFor(
        `(() => { const g = document.getElementById("settings-tts-guidance")?.textContent || ""; return g.includes("eSpeak NG") && g.includes("CPU") && !/CPU[- ]only/i.test(g); })()`,
        { timeoutMs: 6000, label: "VI locale restored for espeak guidance" },
      );

      // 4) Enter synthetic local eSpeak NG bundle path, save settings, reload, and verify voice catalog match
      await session.evalJs(`(() => {
        const adv = document.getElementById("settings-tts-advanced");
        if (adv) adv.open = true;
        const setVal = (id, val) => {
          const el = document.getElementById(id);
          el.value = val;
          el.dispatchEvent(new Event("input", { bubbles: true }));
          el.dispatchEvent(new Event("change", { bubbles: true }));
        };
        setVal("settings-tts-python", ${JSON.stringify(cfg.pythonExe)});
        setVal("settings-tts-model", ${JSON.stringify(cfg.espeakModelDir)});
        document.getElementById("settings-save-btn").click();
      })()`);

      await session.waitFor(
        `!document.getElementById("settings-save-btn")?.disabled && (document.getElementById("settings-save-status")?.textContent || "").trim().length > 0`,
        { timeoutMs: 10000, label: "Settings save finishes with status message" },
      );
      const saveStatusText = await session.evalJs(`document.getElementById("settings-save-status")?.textContent.trim() || ""`);
      assert.ok(saveStatusText.includes("Đã lưu cài đặt"), `Expected saved confirmation, got: ${saveStatusText}`);

      // Reload #settings/tts to verify persistence and real GET /api/tts/voices?engine=espeak catalog listing
      await session.reload();
      await session.waitFor(
        `!document.getElementById("settings-page")?.hidden
          && document.getElementById("settings-tts-engine")?.value === "espeak"
          && document.querySelectorAll("#settings-voice-library-list .settings-voice-item").length >= 2`,
        { timeoutMs: 12000, label: "Reloaded Settings restores espeak engine and lists real discovered espeak voices" },
      );

      const persistedEspeak = await session.evalJs(`(() => {
        const items = Array.from(document.querySelectorAll("#settings-voice-library-list .settings-voice-item")).map((el) => ({
          id: el.dataset.voiceId || "",
          name: el.querySelector(".settings-voice-item-name")?.textContent.trim() || "",
          lang: el.querySelector(".settings-voice-item-lang")?.textContent.trim() || "",
        }));
        return {
          engine: document.getElementById("settings-tts-engine")?.value || "",
          device: document.getElementById("settings-tts-device")?.value || "",
          deviceDisabled: Boolean(document.getElementById("settings-tts-device")?.disabled),
          model: document.getElementById("settings-tts-model")?.value || "",
          voices: items,
        };
      })()`);
      assert.equal(persistedEspeak.engine, "espeak");
      assert.equal(persistedEspeak.device, "cpu");
      assert.equal(persistedEspeak.deviceDisabled, true);
      assert.equal(persistedEspeak.model, cfg.espeakModelDir);
      assert.ok(persistedEspeak.voices.some((v) => v.lang.toLowerCase().startsWith("en")), `Expected en-US voice in espeak catalog: ${JSON.stringify(persistedEspeak.voices)}`);
      assert.ok(persistedEspeak.voices.some((v) => v.lang.toLowerCase().startsWith("zh")), `Expected Mandarin (zh) voice in espeak catalog: ${JSON.stringify(persistedEspeak.voices)}`);

      // 5) Return to Studio and verify FAIL-CLOSED commercial rights for eSpeak NG (no fake verified badge, no unverified export!)
      await session.evalJs(`document.getElementById("setup-close-btn").click()`);
      await session.waitFor(
        `document.getElementById("settings-page")?.hidden && !document.getElementById("edition-bar")?.hidden`,
        { timeoutMs: 10000, label: "Returned to Studio workspace" },
      );

      // Switch edition language to 'en' (supported by espeak) and test compact per-edition engine override in sidebar Voices area
      await session.evalJs(`(() => {
        const langSel = document.getElementById("edition-language-select");
        langSel.value = "en";
        langSel.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(
        `document.getElementById("edition-language-select")?.value === "en" && !document.getElementById("sidebar-edition-engine-row")?.hidden`,
        { timeoutMs: 8000, label: "Switched edition to en and sidebar engine selector rendered" },
      );

      const sidebarEngineBefore = await session.evalJs(`(() => {
        const row = document.getElementById("sidebar-edition-engine-row");
        const sel = document.getElementById("edition-tts-engine-select");
        return {
          inVoicesSection: Boolean(row && row.closest(".voices-section")),
          inEditionBar: Boolean(row && row.closest("#edition-bar")),
          value: sel?.value || "",
          options: Array.from(sel?.options || []).map((o) => o.value),
        };
      })()`);
      assert.equal(sidebarEngineBefore.inVoicesSection, true, "Per-edition engine override must live in sidebar .voices-section");
      assert.equal(sidebarEngineBefore.inEditionBar, false, "Per-edition engine override must NOT clutter top #edition-bar");
      assert.equal(sidebarEngineBefore.value, "auto", "Default per-edition engine must be Auto");
      assert.ok(sidebarEngineBefore.options.includes("espeak"), `Expected espeak in live en engine choices: ${JSON.stringify(sidebarEngineBefore.options)}`);

      // Pin en edition explicitly to espeak via live backend PATCH /edition
      await session.evalJs(`(() => {
        const sel = document.getElementById("edition-tts-engine-select");
        sel.value = "espeak";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(
        `document.getElementById("edition-tts-engine-select")?.value === "espeak" && !document.getElementById("edition-tts-engine-select")?.disabled`,
        { timeoutMs: 8000, label: "Real backend persists per-edition tts_engine override=espeak" },
      );

      // In personal mode (assign_voices done with espeak voice), open Phase 3 and verify compact engine override & 0 fake commercial badges
      await session.evalJs(`(() => {
        const tabs = document.getElementById("phase-strip")?.shadowRoot?.querySelectorAll('button[role="tab"]');
        if (tabs && tabs[2]) {
          tabs[2].click();
        } else {
          const strip = document.getElementById("phase-strip");
          strip.selected = 2;
          strip.dispatchEvent(new CustomEvent("change", { detail: { index: 2, value: "assign_voices" } }));
        }
      })()`);
      await session.waitFor(
        `Boolean(document.querySelector("#phase-voices-view:not([hidden]) .pv-edition-engine-row:not([hidden]) [data-pv-edition-engine-select]"))`,
        { timeoutMs: 8000, label: "Phase 3 shows the engine selector after loading the personal voice catalog" },
      );
      const personalPhase3 = await session.evalJs(`(() => ({
        pvEngineValue: document.querySelector("#phase-voices-view [data-pv-edition-engine-select]")?.value || "",
        okBadges: document.querySelectorAll("#phase-voices-view .pv-chip-rights-ok").length,
      }))()`);
      assert.equal(personalPhase3.pvEngineValue, "espeak", "Phase 3 compact engine selector must reflect active espeak override");
      assert.equal(personalPhase3.okBadges, 0, "Personal mode must not show commercial Đủ quyền bán badge");

      // Now switch en edition to commercial -> MUST fail closed (no fake verified badge, no unverified export!)
      await session.evalJs(`(() => {
        const purposeSel = document.getElementById("edition-purpose-select");
        purposeSel.value = "commercial";
        purposeSel.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(
        `document.getElementById("edition-purpose-select")?.value === "commercial" && document.getElementById("edition-rights-pill")?.dataset.rightsState === "unverified"`,
        { timeoutMs: 8000, label: "Commercial purpose on espeak fails closed to unverified" },
      );

      const commercialGuard = await session.evalJs(`(() => {
        const pvHost = document.getElementById("phase-voices-view");
        const pvHidden = Boolean(!pvHost || pvHost.hidden);
        return {
          rightsState: document.getElementById("edition-rights-pill")?.dataset.rightsState || "",
          rightsPillText: document.getElementById("edition-rights-pill")?.textContent.trim() || "",
          rightsNoteHidden: Boolean(document.getElementById("edition-rights-note")?.hidden),
          mergedDownloadHidden: Boolean(document.getElementById("download-merged-link")?.hidden),
          okBadges: document.querySelectorAll(".pv-chip-rights-ok").length,
          pvHidden,
          singleVoiceOptionCount: pvHidden
            ? 0
            : document.querySelectorAll('#phase-voices-view .pv-single-voice-select option[value]:not([value=""])').length,
          singleApplyDisabled: pvHidden
            ? true
            : Boolean(document.querySelector('#phase-voices-view [data-pv-single-action="apply"]')?.disabled),
        };
      })()`);
      assert.equal(commercialGuard.rightsState, "unverified", "eSpeak NG commercial rights MUST fail closed (never verified)");
      assert.equal(commercialGuard.rightsPillText, "Chưa xác minh quyền bán");
      assert.equal(commercialGuard.rightsNoteHidden, false, "Commercial warning note must be visible for unverified espeak");
      assert.equal(commercialGuard.mergedDownloadHidden, true, "Unverified commercial merged download link must stay hidden");
      assert.equal(commercialGuard.okBadges, 0, "Commercial mode must NEVER render fake Đủ quyền bán badges for espeak");
      assert.equal(commercialGuard.singleVoiceOptionCount, 0, "Single-voice commercial picker must expose 0 unverified espeak voices");
      assert.equal(commercialGuard.singleApplyDisabled, true, "Single-voice apply button must be disabled when 0 voices are commercially eligible");

      // Restore en override back to Auto via sidebar selector
      await session.evalJs(`(() => {
        const sel = document.getElementById("edition-tts-engine-select");
        sel.value = "auto";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(
        `document.getElementById("edition-tts-engine-select")?.value === "auto" && !document.getElementById("edition-tts-engine-select")?.disabled`,
        { timeoutMs: 8000, label: "Real backend clears per-edition override back to auto" },
      );

      session.assertNoErrors("espeak-settings");
      console.log("ESPEAK_SETTINGS_E2E_OK");
    },
  );
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
