// Real two-tab Chromium/Edge CDP regression for RC-16 settings run-pin + draft isolation:
// - Tab A edits Run 1 project AI draft (model, api_key, also_global) and an independent Global draft.
// - Tab B switches the same project to Run 2 via the Studio run selector.
// - Tab A clicks Save -> rejected 409 stale_run (pinned to Run 1).
// - Tab A clicks Settings "Làm mới" -> Run 1 dirty draft is dropped (NOT carried onto Run 2),
//   Run 2's clean server values hydrate, Global draft stays independent.
// - Tab A clicks Save WITHOUT retyping -> saves Run 2's own values (200), preserving both runs.
// - Scenario 2: Tab A checks "clear API key" + edits Run 2 -> Tab B switches to Run 1 ->
//   Tab A Save (409) -> Refresh -> Save without retyping -> neither run's credential is cleared.
// - Scenario 3: Tab A edits Run 1 -> Tab B switches to Run 2 -> Tab A switches UI locale VI->EN ->
//   localized refresh re-hydrates Run 2 cleanly so Save without retyping never leaks Run 1 draft.

import assert from "node:assert/strict";
import { withBrowserSession } from "./cdp_harness.mjs";

const cfg = JSON.parse(process.argv[2] || "{}");
if (!cfg.chromeBin || !cfg.baseUrl || !cfg.projectId) {
  throw new Error("Missing required config: chromeBin, baseUrl, projectId");
}

const SETTINGS_OPEN_EXPR = `Boolean(document.getElementById("settings-page") && !document.getElementById("settings-page").hidden)`;

async function installSettingsFetchSpy(session) {
  await session.evalJs(`(() => {
    window.__settingsEvents = [];
    const origFetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const url = typeof input === "string" ? input : String((input && input.url) || "");
      const method = String((init && init.method) || "GET").toUpperCase();
      let reqBody = null;
      if (init && typeof init.body === "string" && url.includes("/api/settings")) {
        try { reqBody = JSON.parse(init.body); } catch { reqBody = init.body; }
      }
      const res = await origFetch(input, init);
      if (url.includes("/api/settings")) {
        let respJson = null;
        try { respJson = await res.clone().json(); } catch { respJson = null; }
        window.__settingsEvents.push({
          method,
          url,
          status: res.status,
          reqBody,
          respCode: respJson && respJson.code ? respJson.code : null,
          respRun: respJson && respJson.project ? respJson.project.active_run_number : null,
        });
      }
      return res;
    };
    return true;
  })()`);
}

async function getSettingsEvents(session) {
  return session.evalJs(`(window.__settingsEvents || []).slice()`);
}

async function waitForStudioLoaded(session, projectId, expectedRun) {
  await session.navigate(cfg.baseUrl);
  await session.waitFor(
    `(() => {
      const runSel = document.getElementById("run-select");
      const openBtn = document.getElementById("open-setup-btn");
      return Boolean(runSel && openBtn && String(runSel.value) === ${JSON.stringify(String(expectedRun))});
    })()`,
    {
      timeoutMs: 12000,
      label: `Studio loads project ${projectId} on run ${expectedRun}`,
    },
  );
}

async function installRunSwitchSpy(session) {
  await session.evalJs(`(() => {
    window.__runSelectEvents = [];
    const origFetch = window.fetch.bind(window);
    window.fetch = async (input, init) => {
      const url = typeof input === "string" ? input : String((input && input.url) || "");
      const method = String((init && init.method) || "GET").toUpperCase();
      const res = await origFetch(input, init);
      if (method === "POST" && url.includes("/runs/select")) {
        let respJson = null;
        try { respJson = await res.clone().json(); } catch { respJson = null; }
        window.__runSelectEvents.push({
          status: res.status,
          activeRun: respJson && respJson.active_run_number ? respJson.active_run_number : null,
        });
      }
      return res;
    };
    return true;
  })()`);
}

async function switchRunInStudioTab(session, targetRun) {
  const beforeCount = await session.evalJs(`(window.__runSelectEvents || []).length`);
  await session.evalJs(`(() => {
    const runSel = document.getElementById("run-select");
    runSel.value = ${JSON.stringify(String(targetRun))};
    runSel.dispatchEvent(new Event("change", { bubbles: true }));
    return true;
  })()`);
  await session.waitFor(
    `(() => {
      const evts = (window.__runSelectEvents || []).slice(${beforeCount});
      const done = evts.some((e) => e.status === 200 && Number(e.activeRun) === ${Number(targetRun)});
      const runSel = document.getElementById("run-select");
      return Boolean(done && runSel && !runSel.disabled && String(runSel.value) === ${JSON.stringify(String(targetRun))});
    })()`,
    {
      timeoutMs: 12000,
      label: `Tab B finishes switching active project run to ${targetRun}`,
    },
  );
}

async function run() {
  const eventsLog = [];
  await withBrowserSession(
    {
      chromeBin: cfg.chromeBin,
      artifactDir: cfg.artifactDir || "",
      sessionLabel: "two-tab-settings-tab-a",
    },
    async (tabA) => {
      await withBrowserSession(
        {
          chromeBin: cfg.chromeBin,
          artifactDir: cfg.artifactDir || "",
          sessionLabel: "two-tab-settings-tab-b",
        },
        async (tabB) => {
          // 1) Open both tabs on Run 1.
          await waitForStudioLoaded(tabA, cfg.projectId, 1);
          await waitForStudioLoaded(tabB, cfg.projectId, 1);
          await installSettingsFetchSpy(tabA);
          await installRunSwitchSpy(tabB);

          // 2) Tab A opens Settings (Project scope, Run 1).
          await tabA.evalJs(`document.getElementById("open-setup-btn").click(); true`);
          await tabA.waitFor(
            `${SETTINGS_OPEN_EXPR} && !document.getElementById("settings-save-btn").disabled && document.getElementById("settings-model").value === "model-run-1"`,
            { timeoutMs: 10000, label: "Tab A opens Settings hydrated with Run 1" },
          );

          // 3) Tab A edits an independent Global draft, then returns to Project scope (Run 1).
          await tabA.evalJs(`(() => {
            const setVal = (id, val) => {
              const el = document.getElementById(id);
              el.value = val;
              el.dispatchEvent(new Event("input", { bubbles: true }));
              el.dispatchEvent(new Event("change", { bubbles: true }));
            };
            const setChecked = (id, checked) => {
              const el = document.getElementById(id);
              el.checked = checked;
              el.dispatchEvent(new Event("change", { bubbles: true }));
            };
            // Switch to Global scope and set an independent global draft
            document.getElementById("settings-scope-global").checked = true;
            document.getElementById("settings-scope-project").checked = false;
            document.getElementById("settings-scope-global").dispatchEvent(new Event("change", { bubbles: true }));
            setVal("settings-model", "global-independent-draft");

            // Switch back to Project scope (Run 1) and edit model + api key + also_global
            document.getElementById("settings-scope-project").checked = true;
            document.getElementById("settings-scope-global").checked = false;
            document.getElementById("settings-scope-project").dispatchEvent(new Event("change", { bubbles: true }));
            if (document.getElementById("settings-model").value !== "model-run-1") {
              throw new Error("Expected Project scope Run 1 model before editing");
            }
            setVal("settings-model", "only-for-run-one");
            setVal("settings-api-key", "sk-only-for-run-one");
            setChecked("settings-also-global", true);
            return true;
          })()`);

          // 4) Tab B switches the project from Run 1 to Run 2.
          await switchRunInStudioTab(tabB, 2);

          // 5) Tab A clicks Save -> must get 409 stale_run with expected_run_number=1.
          const countBeforeFirstSave = (await getSettingsEvents(tabA)).length;
          await tabA.evalJs(`document.getElementById("settings-save-btn").click(); true`);
          await tabA.waitFor(
            `(window.__settingsEvents || []).length > ${countBeforeFirstSave} && !document.getElementById("settings-save-btn").disabled`,
            { timeoutMs: 10000, label: "Tab A first save returns 409 stale_run" },
          );
          const afterFirstSave = await getSettingsEvents(tabA);
          const firstSaveEvt = afterFirstSave.findLast((e) => e.method === "POST");
          assert.ok(firstSaveEvt, "Expected POST /api/settings event on first save");
          assert.equal(firstSaveEvt.status, 409, `Expected 409 stale_run, got ${firstSaveEvt.status}`);
          assert.equal(firstSaveEvt.respCode, "stale_run");
          assert.equal(firstSaveEvt.reqBody.expected_run_number, 1);
          assert.equal(firstSaveEvt.reqBody.ai.model, "only-for-run-one");
          eventsLog.push({ step: "stale-save-1", status: firstSaveEvt.status, pin: firstSaveEvt.reqBody.expected_run_number });

          // 6) Tab A clicks Settings "Làm mới" (Refresh) -> Run 1 draft MUST NOT leak into Run 2!
          const countBeforeRefresh1 = afterFirstSave.length;
          await tabA.evalJs(`document.getElementById("setup-refresh-btn").click(); true`);
          await tabA.waitFor(
            `(window.__settingsEvents || []).slice(${countBeforeRefresh1}).some((e) => e.method === "GET" && e.respRun === 2) && document.getElementById("settings-model").value === "model-run-2"`,
            { timeoutMs: 10000, label: "Tab A refresh hydrates Run 2 without carrying Run 1 dirty draft" },
          );

          const afterRefresh1 = await tabA.evalJs(`(() => {
            const projectView = {
              model: document.getElementById("settings-model").value,
              baseUrl: document.getElementById("settings-base-url").value,
              apiKey: document.getElementById("settings-api-key").value,
              clearApiKey: Boolean(document.getElementById("settings-clear-api-key").checked),
              apiKeyDisabled: Boolean(document.getElementById("settings-api-key").disabled),
              alsoGlobal: Boolean(document.getElementById("settings-also-global").checked),
            };
            // Verify Global draft remained independent across the project run refresh
            document.getElementById("settings-scope-global").checked = true;
            document.getElementById("settings-scope-project").checked = false;
            document.getElementById("settings-scope-global").dispatchEvent(new Event("change", { bubbles: true }));
            const globalModel = document.getElementById("settings-model").value;
            // Switch back to Project scope (Run 2)
            document.getElementById("settings-scope-project").checked = true;
            document.getElementById("settings-scope-global").checked = false;
            document.getElementById("settings-scope-project").dispatchEvent(new Event("change", { bubbles: true }));
            const projectModelAfterToggle = document.getElementById("settings-model").value;
            return { projectView, globalModel, projectModelAfterToggle };
          })()`);

          assert.equal(afterRefresh1.projectView.model, "model-run-2");
          assert.equal(afterRefresh1.projectView.baseUrl, "http://127.0.0.1:18102/v1");
          assert.equal(afterRefresh1.projectView.apiKey, "");
          assert.equal(afterRefresh1.projectView.clearApiKey, false);
          assert.equal(afterRefresh1.projectView.apiKeyDisabled, false);
          assert.equal(afterRefresh1.projectView.alsoGlobal, false);
          assert.equal(afterRefresh1.globalModel, "global-independent-draft", "Global draft must stay independent");
          assert.equal(afterRefresh1.projectModelAfterToggle, "model-run-2");

          // 7) Tab A clicks Save WITHOUT retyping -> must save Run 2's own values, NOT Run 1's draft!
          const countBeforeSecondSave = (await getSettingsEvents(tabA)).length;
          await tabA.evalJs(`document.getElementById("settings-save-btn").click(); true`);
          await tabA.waitFor(
            `(window.__settingsEvents || []).slice(${countBeforeSecondSave}).some((e) => e.method === "POST") && !document.getElementById("settings-save-btn").disabled`,
            { timeoutMs: 10000, label: "Tab A save after refresh completes for Run 2" },
          );
          const secondSaveEvt = (await getSettingsEvents(tabA)).slice(countBeforeSecondSave).find((e) => e.method === "POST");
          assert.ok(secondSaveEvt, "Expected POST /api/settings after refresh");
          assert.equal(secondSaveEvt.status, 200);
          assert.equal(secondSaveEvt.reqBody.expected_run_number, 2);
          assert.equal(secondSaveEvt.reqBody.ai.model, "model-run-2");
          assert.equal(secondSaveEvt.reqBody.ai.base_url, "http://127.0.0.1:18102/v1");
          assert.equal(secondSaveEvt.reqBody.ai.api_key, "");
          assert.equal(secondSaveEvt.reqBody.ai.clear_api_key, false);
          assert.equal(secondSaveEvt.reqBody.also_save_global, false);
          eventsLog.push({ step: "post-refresh-save-2", status: secondSaveEvt.status, pin: secondSaveEvt.reqBody.expected_run_number });

          // 8) Scenario 2: Tab A marks clear_api_key + edits Run 2 -> Tab B switches to Run 1 ->
          //    Tab A Save (409) -> Refresh -> Save without retyping -> Run 1 credential MUST NOT be cleared!
          await tabA.evalJs(`(() => {
            const m = document.getElementById("settings-model");
            m.value = "clear-run-2-draft";
            m.dispatchEvent(new Event("input", { bubbles: true }));
            const clr = document.getElementById("settings-clear-api-key");
            clr.checked = true;
            clr.dispatchEvent(new Event("change", { bubbles: true }));
            return true;
          })()`);

          await switchRunInStudioTab(tabB, 1);

          const countBeforeClearStale = (await getSettingsEvents(tabA)).length;
          await tabA.evalJs(`document.getElementById("settings-save-btn").click(); true`);
          await tabA.waitFor(
            `(window.__settingsEvents || []).slice(${countBeforeClearStale}).some((e) => e.method === "POST") && !document.getElementById("settings-save-btn").disabled`,
            { timeoutMs: 10000, label: "Tab A clear-key stale save returns 409" },
          );
          const clearStaleEvt = (await getSettingsEvents(tabA)).slice(countBeforeClearStale).find((e) => e.method === "POST");
          assert.equal(clearStaleEvt.status, 409);
          assert.equal(clearStaleEvt.reqBody.expected_run_number, 2);

          const countBeforeRefresh2 = (await getSettingsEvents(tabA)).length;
          await tabA.evalJs(`document.getElementById("setup-refresh-btn").click(); true`);
          await tabA.waitFor(
            `(window.__settingsEvents || []).slice(${countBeforeRefresh2}).some((e) => e.method === "GET" && e.respRun === 1) && document.getElementById("settings-model").value === "model-run-1"`,
            { timeoutMs: 10000, label: "Tab A refresh to Run 1 resets clear-api-key checkbox and model" },
          );
          const afterRefresh2 = await tabA.evalJs(`({
            model: document.getElementById("settings-model").value,
            clearApiKey: Boolean(document.getElementById("settings-clear-api-key").checked),
            apiKeyDisabled: Boolean(document.getElementById("settings-api-key").disabled),
          })`);
          assert.equal(afterRefresh2.model, "model-run-1");
          assert.equal(afterRefresh2.clearApiKey, false);
          assert.equal(afterRefresh2.apiKeyDisabled, false);

          const countBeforeRun1Save = (await getSettingsEvents(tabA)).length;
          await tabA.evalJs(`document.getElementById("settings-save-btn").click(); true`);
          await tabA.waitFor(
            `(window.__settingsEvents || []).slice(${countBeforeRun1Save}).some((e) => e.method === "POST") && !document.getElementById("settings-save-btn").disabled`,
            { timeoutMs: 10000, label: "Tab A save after refresh to Run 1 succeeds safely" },
          );
          const run1SaveEvt = (await getSettingsEvents(tabA)).slice(countBeforeRun1Save).find((e) => e.method === "POST");
          assert.equal(run1SaveEvt.status, 200);
          assert.equal(run1SaveEvt.reqBody.expected_run_number, 1);
          assert.equal(run1SaveEvt.reqBody.ai.model, "model-run-1");
          assert.equal(run1SaveEvt.reqBody.ai.clear_api_key, false);

          // 9) Scenario 3: Locale switch (VI -> EN) after Tab B switches Run 1 -> Run 2
          //    must re-hydrate Run 2 cleanly and NEVER leave Run 1 dirty model under Run 2 pin.
          await tabA.evalJs(`(() => {
            const m = document.getElementById("settings-model");
            m.value = "locale-stale-run-1";
            m.dispatchEvent(new Event("input", { bubbles: true }));
            return true;
          })()`);
          await switchRunInStudioTab(tabB, 2);

          const countBeforeLocale = (await getSettingsEvents(tabA)).length;
          await tabA.evalJs(`window.StudioI18n.setLocale("en"); true`);
          await tabA.waitFor(
            `(window.__settingsEvents || []).slice(${countBeforeLocale}).some((e) => e.method === "GET" && e.respRun === 2) && document.getElementById("settings-model").value === "model-run-2"`,
            { timeoutMs: 10000, label: "Locale switch refreshes Run 2 and drops stale Run 1 draft" },
          );
          const countBeforeLocaleSave = (await getSettingsEvents(tabA)).length;
          await tabA.evalJs(`document.getElementById("settings-save-btn").click(); true`);
          await tabA.waitFor(
            `(window.__settingsEvents || []).slice(${countBeforeLocaleSave}).some((e) => e.method === "POST") && !document.getElementById("settings-save-btn").disabled`,
            { timeoutMs: 10000, label: "Save after locale-switch rehydration preserves Run 2" },
          );
          const localeSaveEvt = (await getSettingsEvents(tabA)).slice(countBeforeLocaleSave).find((e) => e.method === "POST");
          assert.equal(localeSaveEvt.status, 200);
          assert.equal(localeSaveEvt.reqBody.expected_run_number, 2);
          assert.equal(localeSaveEvt.reqBody.ai.model, "model-run-2");

          // Strict error/CSP verification on both tabs (allow only the two intentional 409 /api/settings logs on Tab A)
          const intentional409Re =
            /^LOG\[error\]: Failed to load resource: the server responded with a status of 409 \(Conflict\) \(http:\/\/127\.0\.0\.1:\d+\/api\/settings\)$/;
          const unexpectedA = tabA.getErrors().filter((entry) => !intentional409Re.test(entry));
          assert.deepEqual(
            unexpectedA,
            [],
            `Unexpected console/CSP/runtime errors on Tab A: ${unexpectedA.join(" | ")}`,
          );
          tabB.assertNoErrors("two-tab-settings-tab-b");
        },
      );
    },
  );
  console.log("TWO_TAB_SETTINGS_RUN_PIN_E2E_OK", JSON.stringify(eventsLog));
}

run().catch((err) => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
