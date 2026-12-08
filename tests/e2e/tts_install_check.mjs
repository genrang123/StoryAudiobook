// Focused real Chromium/Edge CDP browser regression suite for one-click local TTS model installation UI.
// Verifies:
// 1. Hydration/nav never POSTs /api/tts/install and never starts audiobook/AI jobs.
// 2. Beginner-friendly Vietnamese copy (engine, approx size when known, absent size honest, no raw filenames/paths/pip/snapshot/HF cache).
// 3. Direct install CTA in Sidebar, Phase 3 (both before and after done), and Role/Voice Dialog (reachable even when can_edit=false).
// 4. Native form safety, double-click guard, keyboard activation, honest indeterminate vs determinate ARIA progress, localized core phase enums.
// 5. Completion refreshes *the intended current* voice catalog (POST /voices/catalog/refresh with current project/run/volume), preserves open dialog/role/lock/assigned voices and focus.
// 6. Disk/network error + retry (including 200 sync ready), reload (F5) poll resumption without re-POST, cross-project/run/volume switch during install.
// 7. Settings "Giọng đọc & FFmpeg" on empty/settings-only library, engine switching + stale response guard, device selection + dirty settings preservation.
// 8. Hidden install CTA for working models and missing-only-presets/language (with truthful actionable message).
// 9. Small widths (320px, 390px, 960px, 1440px) with 0px horizontal overflow and strict CSP (0 inline <style>, 0 console/CSP errors).

import assert from "node:assert/strict";
import { withBrowserSession } from "./cdp_harness.mjs";

const [configArg] = process.argv.slice(2);
if (!configArg) {
  throw new Error("Expected JSON config argument");
}
const cfg = JSON.parse(configArg);

async function controlPost(baseUrl, path, body = {}) {
  const resp = await fetch(`${baseUrl}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!resp.ok) {
    throw new Error(`Control ${path} failed with HTTP ${resp.status}`);
  }
  return resp.json();
}

async function controlGet(baseUrl, path) {
  const resp = await fetch(`${baseUrl}${path}`);
  if (!resp.ok) {
    throw new Error(`Control ${path} failed with HTTP ${resp.status}`);
  }
  return resp.json();
}

async function run() {
  const baseUrl = cfg.baseUrl;

  await withBrowserSession(
    {
      chromeBin: cfg.chromeBin,
      viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
      reducedMotion: false,
      artifactDir: cfg.artifactDir || "",
      sessionLabel: "tts-install-ui",
    },
    async (session) => {
      // ------------------------------------------------------------------
      // Scenario 1: Missing VieNeu on Project A (can_edit=false initially),
      //             raw low-level message filtered, reachable across Sidebar, Phase 3 & Voice Dialog
      // ------------------------------------------------------------------
      await controlPost(baseUrl, "/__test/reset", { scenario: "missing_vieneu_can_edit_false" });
      await session.navigate(baseUrl);
      await session.waitFor(
        `document.readyState === "complete" && !document.getElementById("sidebar-tts-install").hidden`,
        { timeoutMs: 10000, label: "sidebar TTS install card visible on missing VieNeu" },
      );

      const s1 = await session.evalJs(`(() => {
        const sidebarSlot = document.getElementById("sidebar-tts-install");
        const sidebarBtn = sidebarSlot.querySelector('[data-tts-install-action="install"]');
        const sidebarText = sidebarSlot.textContent;
        return {
          headStyles: document.querySelectorAll("head style").length,
          bodyStyles: document.querySelectorAll("body style").length,
          overflow: document.documentElement.scrollWidth - window.innerWidth,
          sidebarHidden: sidebarSlot.hidden,
          sidebarBtnText: sidebarBtn ? sidebarBtn.textContent.trim() : "",
          sidebarBtnDisabled: sidebarBtn ? sidebarBtn.disabled : null,
          sidebarBtnType: sidebarBtn ? sidebarBtn.getAttribute("type") : "",
          sidebarText,
        };
      })()`);
      assert.equal(s1.headStyles, 0, "Zero inline <style> in <head>");
      assert.equal(s1.bodyStyles, 0, "Zero inline <style> in <body>");
      assert.ok(s1.overflow <= 1, `No desktop horizontal overflow: ${s1.overflow}`);
      assert.equal(s1.sidebarHidden, false);
      assert.equal(s1.sidebarBtnText, "Cài VieNeu");
      assert.equal(s1.sidebarBtnDisabled, false, "Install CTA must remain reachable when can_edit=false");
      assert.equal(s1.sidebarBtnType, "button");
      assert.ok(s1.sidebarText.includes("Cài mô hình giọng đọc"), `Expected heading in sidebar: ${s1.sidebarText}`);
      assert.ok(s1.sidebarText.includes("Studio sẽ tải và cài trên máy này."), `Expected simplified idle copy: ${s1.sidebarText}`);
      assert.equal((s1.sidebarText.match(/VieNeu/g) || []).length, 1, `Engine should appear once (on CTA) in idle card: ${s1.sidebarText}`);
      assert.equal((s1.sidebarText.match(/1,20 GB/g) || []).length, 1, `Size should appear once in idle card: ${s1.sidebarText}`);
      for (const forbidden of [".onnx", "pip", "snapshot", "HF cache", "D:\\runtime"]) {
        assert.equal(
          s1.sidebarText.toLowerCase().includes(forbidden.toLowerCase()),
          false,
          `Beginner idle UI must not leak raw technical string "${forbidden}": ${s1.sidebarText}`,
        );
      }

      // Switch to Phase 3 tab (assign_voices is blocked/pending so #phase-voices-view is hidden,
      // #phase-assign-voices-tts-install must expose the CTA!)
      await session.evalJs(`(() => {
        const tabs = document.getElementById("phase-strip");
        const btn = tabs.shadowRoot.querySelector('button[data-value="assign_voices"]');
        btn.click();
      })()`);
      await session.waitFor(
        `!document.getElementById("phase-assign-voices-tts-install").hidden`,
        { timeoutMs: 5000, label: "Phase 3 panel install CTA visible when phase 3 not done" },
      );
      const p3Blocked = await session.evalJs(`(() => {
        const slot = document.getElementById("phase-assign-voices-tts-install");
        const btn = slot.querySelector('[data-tts-install-action="install"]');
        return {
          text: btn ? btn.textContent.trim() : "",
          disabled: btn ? btn.disabled : null,
          voicesViewHidden: document.getElementById("phase-voices-view").hidden,
        };
      })()`);
      assert.equal(p3Blocked.text, "Cài VieNeu");
      assert.equal(p3Blocked.disabled, false);
      assert.equal(p3Blocked.voicesViewHidden, true);

      // Open Role/Voice Dialog even when can_edit=false: Save disabled, Install button ENABLED
      await session.evalJs(`document.querySelector('#voice-list .voice-row[data-role="narrator"] button').click()`);
      await session.waitFor(`Boolean(document.getElementById("voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "voice dialog opens when can_edit=false",
      });
      const dialogCanEditFalse = await session.evalJs(`(() => {
        const slot = document.getElementById("voice-dialog-tts-install");
        const btn = slot.querySelector('[data-tts-install-action="install"]');
        return {
          slotHidden: slot.hidden,
          btnText: btn ? btn.textContent.trim() : "",
          btnDisabled: btn ? btn.disabled : null,
          btnType: btn ? btn.getAttribute("type") : "",
          choiceFieldHidden: Boolean(document.getElementById("voice-dialog-choice-field")?.hidden),
          lockFieldHidden: Boolean(document.getElementById("voice-dialog-lock-field")?.hidden),
          refreshDisabled: Boolean(document.getElementById("voice-refresh-catalog-btn")?.disabled),
          saveHidden: Boolean(document.getElementById("voice-dialog-save-btn")?.hidden),
          saveDisabled: Boolean(document.getElementById("voice-dialog-save-btn")?.disabled),
          cancelDisabled: Boolean(document.getElementById("voice-dialog-cancel-btn")?.disabled),
        };
      })()`);
      assert.equal(dialogCanEditFalse.slotHidden, false);
      assert.equal(dialogCanEditFalse.btnText, "Cài VieNeu");
      assert.equal(dialogCanEditFalse.btnDisabled, false, "Dialog install CTA must remain clickable when can_edit=false");
      assert.equal(dialogCanEditFalse.btnType, "button", "Dialog install CTA must have type=button");
      assert.equal(dialogCanEditFalse.choiceFieldHidden, true, "Unavailable voice choice group must hide while model is missing");
      assert.equal(dialogCanEditFalse.lockFieldHidden, true, "Unavailable lock toggle must hide while model is missing");
      assert.equal(dialogCanEditFalse.refreshDisabled, true, "Redundant catalog refresh must be disabled while model is missing");
      assert.equal(dialogCanEditFalse.saveHidden, true, "Unavailable Save button must hide while model is missing");
      assert.equal(dialogCanEditFalse.saveDisabled, true, "Save must stay disabled while model is missing");
      assert.equal(dialogCanEditFalse.cancelDisabled, false, "Cancel must stay available");

      // Confirm ZERO POST /api/tts/install or audiobook/AI calls occurred during hydration & navigation
      let log = await controlGet(baseUrl, "/__test/log");
      assert.equal(log.install_posts.length, 0, `Hydration/nav must never POST /api/tts/install: ${JSON.stringify(log.install_posts)}`);
      assert.equal(log.forbidden_calls.length, 0, `Must never trigger audiobook/AI calls: ${JSON.stringify(log.forbidden_calls)}`);

      // Close dialog
      await session.evalJs(`document.getElementById("voice-dialog-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("voice-dialog").open`, { timeoutMs: 5000, label: "voice dialog closes" });

      // ------------------------------------------------------------------
      // Scenario 2: Missing VieNeu with Phase 3 DONE (so #phase-voices-view is visible),
      //             absent size honest, role dialog one-click + double-click guard,
      //             indeterminate -> determinate ARIA progress + localized phase enums,
      //             completion refreshes catalog and keeps dialog/role/lock usable + focus safe
      // ------------------------------------------------------------------
      await controlPost(baseUrl, "/__test/reset", { scenario: "missing_vieneu_phase3_done_no_size" });
      await session.reload();
      await session.waitFor(
        `!document.getElementById("sidebar-tts-install").hidden`,
        { timeoutMs: 10000, label: "missing VieNeu (no size) loaded" },
      );

      // Select Phase 3 tab -> #phase-voices-view mounts with .pv-tts-install-slot visible and panel slot hidden (no duplicate!)
      await session.evalJs(`(() => {
        const tabs = document.getElementById("phase-strip");
        tabs.shadowRoot.querySelector('button[data-value="assign_voices"]').click();
      })()`);
      await session.waitFor(
        `!document.getElementById("phase-voices-view").hidden && !document.querySelector("#phase-voices-view .pv-tts-install-slot").hidden`,
        { timeoutMs: 5000, label: "Phase 3 voices view shows install card" },
      );
      const p3Done = await session.evalJs(`(() => {
        const pvSlot = document.querySelector("#phase-voices-view .pv-tts-install-slot");
        const sizeChip = pvSlot.querySelector(".tts-install-chip.is-size");
        return {
          panelSlotHidden: document.getElementById("phase-assign-voices-tts-install").hidden,
          pvBannerHidden: document.querySelector("#phase-voices-view .pv-tts-banner").hidden,
          sizeChipHidden: sizeChip ? sizeChip.hidden : true,
          pvText: pvSlot.textContent,
          btnText: pvSlot.querySelector('[data-tts-install-action="install"]')?.textContent?.trim() || "",
        };
      })()`);
      assert.equal(p3Done.panelSlotHidden, true, "No duplicate install card in phase panel when Phase 3 view is visible");
      assert.equal(p3Done.pvBannerHidden, true, "Generic warning banner hidden when install card is shown");
      assert.equal(p3Done.sizeChipHidden, true, "Absent size must be honestly omitted");
      assert.equal(p3Done.btnText, "Cài VieNeu");
      assert.equal(p3Done.pvText.includes("0 B"), false, "Must never display fake 0 B size");

      // Open Role Dialog from Phase 3 card (expand narrator -> click Gán giọng/Đổi giọng)
      await session.evalJs(`(() => {
        const card = document.querySelector('#phase-voices-view .pv-card[data-role="narrator"]');
        card.querySelector(".pv-avatar-btn").click();
        card.querySelector(".pv-edit-btn").click();
      })()`);
      await session.waitFor(`Boolean(document.getElementById("voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "voice dialog opens from Phase 3",
      });

      // Verify unavailable choice group/refresh/save are hidden while model is missing,
      // and narrator's pre-existing locked=true state is preserved in the dialog!
      const dialogMissingBeforeInstall = await session.evalJs(`({
        choiceHidden: Boolean(document.getElementById("voice-dialog-choice-field")?.hidden),
        lockHidden: Boolean(document.getElementById("voice-dialog-lock-field")?.hidden),
        saveHidden: Boolean(document.getElementById("voice-dialog-save-btn")?.hidden),
        refreshDisabled: Boolean(document.getElementById("voice-refresh-catalog-btn")?.disabled),
        cancelDisabled: Boolean(document.getElementById("voice-dialog-cancel-btn")?.disabled),
      })`);
      assert.equal(dialogMissingBeforeInstall.choiceHidden, true);
      assert.equal(dialogMissingBeforeInstall.lockHidden, true);
      assert.equal(dialogMissingBeforeInstall.saveHidden, true);
      assert.equal(dialogMissingBeforeInstall.refreshDisabled, true);
      assert.equal(dialogMissingBeforeInstall.cancelDisabled, false);

      // Focus install button and trigger rapid double-click (must send ONLY 1 POST, never submit form!)
      await session.evalJs(`(() => {
        const btn = document.querySelector('#voice-dialog-tts-install [data-tts-install-action="install"]');
        btn.focus();
        btn.click();
        btn.click();
      })()`);

      // Step 1 of installing: honest indeterminate progress (installing_runtime, total_bytes=null)
      await session.waitFor(
        `document.querySelector('#voice-dialog-tts-install .tts-install-card')?.dataset?.installState === "installing" && document.querySelector('#voice-dialog-tts-install .tts-install-msg')?.textContent?.includes("chuẩn bị")`,
        { timeoutMs: 5000, label: "voice dialog enters installing_runtime state" },
      );
      const indet = await session.evalJs(`(() => {
        const card = document.querySelector("#voice-dialog-tts-install .tts-install-card");
        const prog = card.querySelector("progress.tts-install-progress");
        const btn = card.querySelector('[data-tts-install-action="install"]');
        return {
          dialogOpen: document.getElementById("voice-dialog").open,
          ariaBusy: card.getAttribute("aria-busy"),
          btnDisabled: btn.disabled,
          hasValueAttr: prog.hasAttribute("value"),
          hasAriaValueNow: prog.hasAttribute("aria-valuenow"),
          ariaLabel: prog.getAttribute("aria-label"),
          ariaValueText: prog.getAttribute("aria-valuetext"),
          msg: card.querySelector(".tts-install-msg").textContent.trim(),
          meta: card.querySelector(".tts-install-progress-meta").textContent.trim(),
          sidebarInstalling: document.querySelector("#sidebar-tts-install .tts-install-card")?.dataset?.installState,
        };
      })()`);
      assert.equal(indet.dialogOpen, true, "Clicking install must NOT submit or close voice dialog");
      assert.equal(indet.ariaBusy, "true");
      assert.equal(indet.btnDisabled, true, "Install button must be disabled while installing");
      assert.equal(indet.hasValueAttr, false, "Indeterminate <progress> must omit value attribute");
      assert.equal(indet.hasAriaValueNow, false, "Indeterminate <progress> must omit aria-valuenow");
      assert.ok(indet.ariaLabel.includes("VieNeu"));
      assert.ok(indet.ariaValueText.length > 0);
      assert.equal(indet.msg, "Đang chuẩn bị thành phần chạy cục bộ…", `Phase enum must be localized: ${indet.msg}`);
      assert.equal(indet.meta.includes("%"), false, `Indeterminate meta must never fake %: ${indet.meta}`);
      assert.equal(indet.sidebarInstalling, "installing", "Shared controller must update sidebar simultaneously");

      // Advance server fixture to determinate downloading (50%)
      await controlPost(baseUrl, "/__test/set-install", {
        engine: "vieneu",
        state: "installing",
        phase: "downloading",
        needed: true,
        available: true,
        message: "downloading",
        downloaded_bytes: 524288000,
        total_bytes: 1048576000,
        estimated_bytes: 1048576000,
        job_id: "job-vien-1",
      });
      await session.waitFor(
        `document.querySelector('#voice-dialog-tts-install progress.tts-install-progress')?.getAttribute("aria-valuenow") === "50"`,
        { timeoutMs: 5000, label: "determinate 50% progress renders" },
      );
      const det = await session.evalJs(`(() => {
        const card = document.querySelector("#voice-dialog-tts-install .tts-install-card");
        const prog = card.querySelector("progress.tts-install-progress");
        return {
          value: prog.value,
          ariaNow: prog.getAttribute("aria-valuenow"),
          ariaMin: prog.getAttribute("aria-valuemin"),
          ariaMax: prog.getAttribute("aria-valuemax"),
          msg: card.querySelector(".tts-install-msg").textContent.trim(),
          meta: card.querySelector(".tts-install-progress-meta").textContent.trim(),
        };
      })()`);
      assert.equal(det.value, 50);
      assert.equal(det.ariaNow, "50");
      assert.equal(det.ariaMin, "0");
      assert.equal(det.ariaMax, "100");
      assert.equal(det.msg, "Đang tải mô hình giọng đọc về máy…");
      assert.ok(det.meta.includes("50%"));

      // Advance to validating then ready!
      await controlPost(baseUrl, "/__test/set-install", {
        engine: "vieneu",
        state: "installing",
        phase: "validating",
        needed: true,
        available: true,
        message: "validating",
        downloaded_bytes: 1048576000,
        total_bytes: 1048576000,
        job_id: "job-vien-1",
      });
      await session.waitFor(
        `document.querySelector('#voice-dialog-tts-install .tts-install-msg')?.textContent?.includes("kiểm tra")`,
        { timeoutMs: 5000, label: "validating phase localized" },
      );

      await controlPost(baseUrl, "/__test/set-install", {
        engine: "vieneu",
        state: "ready",
        phase: "complete",
        needed: false,
        available: true,
        message: "",
        downloaded_bytes: 1048576000,
        total_bytes: 1048576000,
        job_id: "job-vien-1",
      });

      // Wait for automatic catalog refresh & voice select populated while dialog stays open!
      await session.waitFor(
        `document.getElementById("voice-dialog").open && !document.getElementById("voice-dialog-select").disabled && document.getElementById("voice-dialog-tts-install").hidden`,
        { timeoutMs: 8000, label: "completion refreshes catalog and enables voice select in open dialog" },
      );

      const afterComplete = await session.evalJs(`(() => {
        const dialog = document.getElementById("voice-dialog");
        const sel = document.getElementById("voice-dialog-select");
        const lock = document.getElementById("voice-dialog-lock");
        const activeInsideDialog = dialog.contains(document.activeElement);
        return {
          dialogOpen: dialog.open,
          dialogTitle: document.getElementById("voice-dialog-title").textContent.trim(),
          choiceHidden: Boolean(document.getElementById("voice-dialog-choice-field")?.hidden),
          lockHidden: Boolean(document.getElementById("voice-dialog-lock-field")?.hidden),
          refreshDisabled: Boolean(document.getElementById("voice-refresh-catalog-btn")?.disabled),
          saveHidden: Boolean(document.getElementById("voice-dialog-save-btn")?.hidden),
          saveDisabled: Boolean(document.getElementById("voice-dialog-save-btn")?.disabled),
          selectDisabled: sel.disabled,
          optionCount: sel.querySelectorAll("option").length,
          lockChecked: Boolean(lock.checked),
          sidebarInstallHidden: document.getElementById("sidebar-tts-install").hidden,
          pvInstallHidden: document.querySelector("#phase-voices-view .pv-tts-install-slot").hidden,
          activeInsideDialog,
          heroAssignedText: document.querySelector('#voice-list .voice-row[data-role="character:1"] .voice-assigned')?.textContent?.trim() || "",
        };
      })()`);
      assert.equal(afterComplete.dialogOpen, true, "Voice dialog must stay open on completion");
      assert.ok(afterComplete.dialogTitle.includes("Người kể chuyện"), "Same role must stay selected");
      assert.equal(afterComplete.choiceHidden, false, "Choice group must reappear after install completes");
      assert.equal(afterComplete.lockHidden, false, "Lock toggle must reappear after install completes");
      assert.equal(afterComplete.refreshDisabled, false, "Catalog refresh must remain available after install");
      assert.equal(afterComplete.saveHidden, false, "Save button must reappear after install completes");
      assert.equal(afterComplete.saveDisabled, false, "Save button must be enabled after install completes");
      assert.equal(afterComplete.selectDisabled, false, "Voice dropdown must become usable immediately");
      assert.ok(afterComplete.optionCount >= 2, `Expected populated voice options, got ${afterComplete.optionCount}`);
      assert.equal(afterComplete.lockChecked, true, "User lock toggle state must be preserved");
      assert.equal(afterComplete.sidebarInstallHidden, true, "Sidebar install CTA must hide once ready");
      assert.equal(afterComplete.pvInstallHidden, true, "Phase 3 install CTA must hide once ready");
      assert.equal(afterComplete.activeInsideDialog, true, "Keyboard focus must stay inside voice dialog after CTA hides");
      assert.ok(afterComplete.heroAssignedText.includes("Giọng Nam Trầm"), `Existing assigned character voice must be preserved: ${afterComplete.heroAssignedText}`);

      log = await controlGet(baseUrl, "/__test/log");
      assert.equal(log.install_posts.length, 1, `Double-click must send exactly 1 POST: ${JSON.stringify(log.install_posts)}`);
      assert.equal(log.install_posts[0].engine, "vieneu");
      assert.equal(log.catalog_refreshes.length, 1, `Expected exactly 1 catalog refresh: ${JSON.stringify(log.catalog_refreshes)}`);
      assert.deepEqual(log.catalog_refreshes[0], { project_id: "proj-a", expected_run_number: 1, volume_id: 1 });
      assert.equal(log.voice_assigns.length, 0, "Install click inside voice form must never trigger /voices/assign");
      assert.equal(log.forbidden_calls.length, 0);

      await session.evalJs(`document.getElementById("voice-dialog-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("voice-dialog").open`, { timeoutMs: 5000, label: "close dialog" });

      // ------------------------------------------------------------------
      // Scenario 3: Disk error -> role="alert" + Retry (synchronous 200 ready)
      // ------------------------------------------------------------------
      await controlPost(baseUrl, "/__test/reset", { scenario: "disk_error_then_sync_200" });
      await session.reload();
      await session.waitFor(`!document.getElementById("sidebar-tts-install").hidden`, {
        timeoutMs: 10000,
        label: "disk error scenario ready",
      });

      // Keyboard activation (Enter) on sidebar install button!
      await session.evalJs(`document.querySelector('#sidebar-tts-install [data-tts-install-action="install"]').focus()`);
      await session.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", unmodifiedText: "\r", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
      await session.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });

      await session.waitFor(
        `document.querySelector('#sidebar-tts-install .tts-install-card')?.dataset?.installState === "error"`,
        { timeoutMs: 5000, label: "disk error card displays" },
      );
      const errState = await session.evalJs(`(() => {
        const card = document.querySelector("#sidebar-tts-install .tts-install-card");
        const msg = card.querySelector(".tts-install-msg");
        const btn = card.querySelector('[data-tts-install-action="install"]');
        return {
          role: msg.getAttribute("role"),
          msgText: msg.textContent.trim(),
          btnText: btn.textContent.trim(),
          btnDisabled: btn.disabled,
        };
      })()`);
      assert.equal(errState.role, "alert");
      assert.ok(errState.msgText.includes("dung lượng"), `Expected clear disk error: ${errState.msgText}`);
      assert.equal(errState.btnText, "Thử cài lại VieNeu");
      assert.equal(errState.btnDisabled, false);

      // Click Retry -> backend returns HTTP 200 state="ready" synchronously!
      await session.evalJs(`document.querySelector('#sidebar-tts-install [data-tts-install-action="install"]').click()`);
      await session.waitFor(`document.getElementById("sidebar-tts-install").hidden`, {
        timeoutMs: 8000,
        label: "retry 200 ready hides CTA and refreshes catalog",
      });
      log = await controlGet(baseUrl, "/__test/log");
      assert.equal(log.install_posts.length, 2, "Initial click + Retry click = 2 POSTs");
      assert.equal(log.catalog_refreshes.length, 1);

      // ------------------------------------------------------------------
      // Scenario 4: Reload (F5) resumes installing poll (0 extra POSTs) AND
      //             switching to Project B (Run #2, Volume 2) refreshes Project B's catalog!
      // ------------------------------------------------------------------
      await controlPost(baseUrl, "/__test/reset", { scenario: "reload_and_switch_project_run_volume" });
      await session.reload();
      await session.waitFor(
        `document.querySelector('#sidebar-tts-install .tts-install-card')?.dataset?.installState === "installing"`,
        { timeoutMs: 10000, label: "F5 reload resumes installing state from /voices without POST" },
      );

      // Switch to Project B (Run #2, Volume 2) while install is STILL running!
      await session.evalJs(`document.querySelector('#project-list .rail-project-tile[data-project-id="proj-b"]').click()`);
      await session.waitFor(
        `document.getElementById("project-title").textContent.includes("Dự án B") && document.querySelector('#sidebar-tts-install .tts-install-card')?.dataset?.installState === "installing"`,
        { timeoutMs: 8000, label: "switched to Project B while install keeps polling" },
      );

      // Complete install on server
      await controlPost(baseUrl, "/__test/set-install", {
        engine: "vieneu",
        state: "ready",
        phase: "complete",
        needed: false,
        available: true,
        message: "",
        downloaded_bytes: 900000000,
        total_bytes: 900000000,
        job_id: "job-resume-1",
      });
      await session.waitFor(`document.getElementById("sidebar-tts-install").hidden`, {
        timeoutMs: 8000,
        label: "resumed install finishes on Project B",
      });

      log = await controlGet(baseUrl, "/__test/log");
      assert.equal(log.install_posts.length, 0, "Resumed reload poll must NEVER dispatch POST /api/tts/install");
      assert.equal(log.catalog_refreshes.length, 1, "Must refresh catalog once on completion");
      assert.deepEqual(
        log.catalog_refreshes[0],
        { project_id: "proj-b", expected_run_number: 2, volume_id: 2 },
        `Must refresh the INTENDED CURRENT project/run/volume (proj-b, run 2, vol 2), got: ${JSON.stringify(log.catalog_refreshes[0])}`,
      );

      // ------------------------------------------------------------------
      // Scenario 5: Empty library (settings-only) -> Giọng đọc & FFmpeg,
      //             stale response guard across engine switch, device="cuda" & dirty AI draft preserved
      // ------------------------------------------------------------------
      await controlPost(baseUrl, "/__test/reset", { scenario: "empty_library_settings_only" });
      await session.reload();
      await session.waitFor(`!document.getElementById("reader-empty").hidden`, {
        timeoutMs: 10000,
        label: "empty library workspace loaded",
      });

      await session.evalJs(`document.getElementById("open-setup-btn").click()`);
      await session.waitFor(
        `(() => {
          const page = document.getElementById("settings-page");
          const studio = document.getElementById("studio");
          return Boolean(page && !page.hidden && getComputedStyle(page).display !== "none" && page.getBoundingClientRect().width > 0)
            && Boolean(!studio || studio.hidden)
            && /^#settings(?:\\/(ai|tts|overview))?$/.test(window.location.hash || "");
        })()`,
        {
          timeoutMs: 8000,
          label: "settings page opens on empty library",
        },
      );

      // Edit an AI field (dirty draft) first
      await session.evalJs(`(() => {
        const aiTab = document.getElementById("settings-tab-ai");
        aiTab.click();
        const modelEl = document.getElementById("settings-model");
        modelEl.value = "user-edited-ai-model";
        modelEl.dispatchEvent(new Event("input", { bubbles: true }));
      })()`);

      // Switch to Giọng đọc & FFmpeg tab -> triggers slow GET for vieneu
      await session.evalJs(`document.getElementById("settings-tab-tts").click()`);
      // Immediately switch engine to kokoro BEFORE slow vieneu GET completes (tests stale response guard!),
      // and set device = "cuda"
      await session.evalJs(`(() => {
        const eng = document.getElementById("settings-tts-engine");
        eng.value = "kokoro";
        eng.dispatchEvent(new Event("change", { bubbles: true }));
        document.getElementById("settings-tts-advanced").open = true;
        const dev = document.getElementById("settings-tts-device");
        dev.value = "cuda";
        dev.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);

      await session.waitFor(
        `document.querySelector('#settings-tts-install [data-tts-install-action="install"]')?.textContent?.trim() === "Cài Kokoro ONNX"`,
        { timeoutMs: 8000, label: "settings shows Kokoro ONNX install CTA (uncorrupted by stale VieNeu GET)" },
      );
      // Wait a bit past the delayed VieNeu GET (300ms) and verify Kokoro stays displayed!
      await new Promise((r) => setTimeout(r, 450));
      const settingsKokoro = await session.evalJs(`(() => {
        const card = document.querySelector("#settings-tts-install .tts-install-card");
        return {
          engine: card?.dataset?.engine || "",
          btnText: card?.querySelector('[data-tts-install-action="install"]')?.textContent?.trim() || "",
          deviceVal: document.getElementById("settings-tts-device").value,
        };
      })()`);
      assert.equal(settingsKokoro.engine, "kokoro", "Delayed VieNeu GET must not overwrite Kokoro card");
      assert.equal(settingsKokoro.btnText, "Cài Kokoro ONNX");
      assert.equal(settingsKokoro.deviceVal, "cuda");

      // Click Cài Kokoro ONNX -> sends { engine: "kokoro", device: "cuda" } -> completes!
      await session.evalJs(`document.querySelector('#settings-tts-install [data-tts-install-action="install"]').click()`);
      await session.waitFor(
        `document.querySelector('#settings-tts-install .tts-install-card')?.dataset?.installState === "success"`,
        { timeoutMs: 8000, label: "Kokoro install completes in Settings" },
      );
      const afterSettingsInstall = await session.evalJs(`(() => {
        const card = document.querySelector("#settings-tts-install .tts-install-card");
        const actions = card.querySelector(".tts-install-actions");
        return {
          ctaHidden: actions.hidden,
          engineVal: document.getElementById("settings-tts-engine").value,
          deviceVal: document.getElementById("settings-tts-device").value,
          aiModelVal: document.getElementById("settings-model").value,
        };
      })()`);
      assert.equal(afterSettingsInstall.ctaHidden, true, "Install CTA must hide after completion in Settings");
      assert.equal(afterSettingsInstall.engineVal, "kokoro", "Selected engine must be preserved");
      assert.equal(afterSettingsInstall.deviceVal, "cuda", "User device selection must be preserved");
      assert.equal(afterSettingsInstall.aiModelVal, "user-edited-ai-model", "User-edited AI draft must be preserved");

      log = await controlGet(baseUrl, "/__test/log");
      assert.equal(log.install_posts.length, 1);
      assert.deepEqual(log.install_posts[0], { engine: "kokoro", device: "cuda" });
      assert.equal(log.catalog_refreshes.length, 0, "Empty library must not POST catalog refresh");
      assert.equal(log.forbidden_calls.length, 0);

      await session.evalJs(`document.getElementById("setup-close-btn").click()`);
      await session.waitFor(
        `Boolean(document.getElementById("settings-page")?.hidden) && !document.getElementById("studio")?.hidden && !(window.location.hash || "").startsWith("#settings")`,
        {
          timeoutMs: 5000,
          label: "settings page closes back to Studio before Scenario 6",
        },
      );

      // ------------------------------------------------------------------
      // Scenario 6: Working model (hide CTA) & Missing-only-presets/language (hide CTA + truthful message)
      // ------------------------------------------------------------------
      await controlPost(baseUrl, "/__test/reset", { scenario: "working_model_and_missing_presets" });
      await session.reload();
      await session.waitFor(`document.querySelectorAll("#voice-list .voice-row").length >= 1`, {
        timeoutMs: 10000,
        label: "working model project loaded",
      });
      const workingUi = await session.evalJs(`({
        sidebarHidden: document.getElementById("sidebar-tts-install").hidden,
      })`);
      assert.equal(workingUi.sidebarHidden, true, "Working model must completely hide install card/CTA");

      // Switch to Project B which has OmniVoice model ready (needed=false) but missing presets (available=false)
      await session.evalJs(`document.querySelector('#project-list .rail-project-tile[data-project-id="proj-presets"]').click()`);
      await session.waitFor(`!document.getElementById("sidebar-tts-install").hidden`, {
        timeoutMs: 8000,
        label: "missing-presets project shows truthful notice",
      });
      const presetsUi = await session.evalJs(`(() => {
        const card = document.querySelector("#sidebar-tts-install .tts-install-card");
        const actions = card.querySelector(".tts-install-actions");
        return {
          mode: card.dataset.installState,
          ctaHidden: actions.hidden,
          msg: card.querySelector(".tts-install-msg").textContent.trim(),
        };
      })()`);
      assert.equal(presetsUi.mode, "notice");
      assert.equal(presetsUi.ctaHidden, true, "Missing-only-presets must HIDE install CTA");
      assert.ok(presetsUi.msg.includes("mẫu giọng"), `Expected truthful actionable message: ${presetsUi.msg}`);

      // ------------------------------------------------------------------
      // Scenario 7: Responsive small widths (960x600, 390x844, 320x844) -> 0px horizontal overflow
      // ------------------------------------------------------------------
      await controlPost(baseUrl, "/__test/reset", { scenario: "missing_vieneu_can_edit_false" });
      await session.reload();
      await session.waitFor(`!document.getElementById("sidebar-tts-install").hidden`, {
        timeoutMs: 10000,
        label: "reload for responsive width checks",
      });

      for (const vp of [
        { width: 960, height: 600, mobile: false, label: "tablet-960" },
        { width: 390, height: 844, mobile: true, label: "mobile-390" },
        { width: 320, height: 844, mobile: true, label: "mobile-320" },
      ]) {
        await session.setViewport({ width: vp.width, height: vp.height, deviceScaleFactor: 1, mobile: vp.mobile });
        await new Promise((r) => setTimeout(r, 120));
        // Open Output drawer on tablet/mobile so sidebar install card is visible in viewport!
        await session.evalJs(`(() => {
          const btn = document.getElementById(${JSON.stringify(vp.mobile ? "mobile-output-btn" : "output-toggle-btn")});
          if (btn && !document.getElementById("output-pane").classList.contains("is-drawer-open")) btn.click();
        })()`);
        await new Promise((r) => setTimeout(r, 120));
        const metrics = await session.evalJs(`(() => {
          const card = document.querySelector("#sidebar-tts-install .tts-install-card");
          const btn = card?.querySelector('[data-tts-install-action="install"]');
          const cRect = card ? card.getBoundingClientRect() : null;
          const bRect = btn ? btn.getBoundingClientRect() : null;
          return {
            docOverflow: document.documentElement.scrollWidth - window.innerWidth,
            cardWidth: cRect ? cRect.width : 0,
            btnFits: bRect && cRect ? (bRect.right <= cRect.right + 2 && bRect.left >= cRect.left - 2) : false,
          };
        })()`);
        assert.ok(metrics.docOverflow <= 1, `[${vp.label}] Horizontal overflow: ${metrics.docOverflow}px`);
        assert.ok(metrics.cardWidth > 0, `[${vp.label}] Install card must be visible`);
        assert.equal(metrics.btnFits, true, `[${vp.label}] Install button must fit within card width`);
      }

      // Final strict error/CSP check across entire session!
      session.assertNoErrors("tts-install-ui-complete");
      console.log("TTS_INSTALL_UI_E2E_OK");
    },
  );
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
