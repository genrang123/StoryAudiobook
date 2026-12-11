// Real Chromium/Edge CDP E2E regression suite for OmniVoice batch voice creation:
// Settings & single-Add switch entry points, inline VI/EN guidance + naming examples,
// flat multi-file batch, grouped directory batch (deterministic primary neutral ordering,
// optional emotions, localized Vietnamese filenames, missing neutral, ambiguous optional
// emotion, unknown audio), preflight duplicate names, unsupported files, zero writes before
// explicit Save, double-click guard, partial server/uncertain errors + retry only failed,
// server 409 duplicate surfacing without overwrite, further creates after partial, immediate
// count & cache refresh, reopen persistence, locale preservation, stable role assignments,
// and 320px/1440px responsive fit.

import assert from "node:assert/strict";
import fs from "node:fs";
import { withBrowserSession } from "./cdp_harness.mjs";

const [configArg] = process.argv.slice(2);
if (!configArg) {
  throw new Error("Expected JSON config argument");
}
const cfg = JSON.parse(configArg);

const VI_DIACRITIC_RE =
  /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớởỡợùúụủũưừứựửữỳýỵỷỹđ]/i;

function hasViDiacritics(text) {
  return VI_DIACRITIC_RE.test(String(text || ""));
}

async function waitForStudioReady(session, extra = "true", label = "Studio ready") {
  await session.waitFor(
    `document.readyState === "complete" && Boolean(document.querySelector('meta[name="csrf-token"]')?.getAttribute("content")) && Boolean(customElements.get("sakuga-button")) && Boolean(window.StoryOmniBatch) && (${extra})`,
    { timeoutMs: 12000, label },
  );
}

async function installFetchSpy(session) {
  await session.evalJs(`(() => {
    if (window.__omniBatchFetchSpyInstalled) {
      window.__omniBatchFetchLog = [];
      window.__omniBatchFaultOnce = {};
      return true;
    }
    const origFetch = window.fetch;
    window.__omniBatchFetchLog = [];
    window.__omniBatchFaultOnce = {};
    window.__omniBatchFetchSpyInstalled = true;
    window.fetch = async function(input, init) {
      const url = typeof input === "string" ? input : (input && input.url ? String(input.url) : String(input));
      const method = String((init && init.method) || (input && typeof input === "object" && input.method) || "GET").toUpperCase();
      const formFields = [];
      let voiceName = "";
      if (init && typeof FormData !== "undefined" && init.body instanceof FormData) {
        for (const [k, v] of init.body.entries()) {
          if (typeof v === "string") {
            formFields.push(k + "=" + v);
            if (k === "name") voiceName = v;
          } else {
            formFields.push(k + ":file:" + (v && v.name ? v.name : "blob"));
          }
        }
      }
      const entry = {
        method,
        url,
        voiceName,
        status: null,
        faultInjected: null,
        formFields,
      };
      window.__omniBatchFetchLog.push(entry);

      if (
        method === "POST" &&
        url.includes("/api/tts/omnivoice/voices") &&
        voiceName &&
        window.__omniBatchFaultOnce[voiceName]
      ) {
        const mode = window.__omniBatchFaultOnce[voiceName];
        delete window.__omniBatchFaultOnce[voiceName];
        entry.faultInjected = mode;
        if (mode === "network_uncertain") {
          throw new TypeError("Simulated connection drop");
        }
        if (mode === "network_after_write") {
          // Let the real server write the voice, then throw a network error so outcome is uncertain.
          await origFetch.apply(this, arguments);
          throw new TypeError("Simulated drop after server commit");
        }
      }

      const resp = await origFetch.apply(this, arguments);
      entry.status = resp.status;
      return resp;
    };
    return true;
  })()`);
}

async function clearFetchSpy(session) {
  await session.evalJs(`window.__omniBatchFetchLog = []; true`);
}

async function readFetchSpy(session) {
  return session.evalJs(`Array.isArray(window.__omniBatchFetchLog) ? window.__omniBatchFetchLog.slice() : []`);
}

function assertNoForbiddenTraffic(fetchLog, label) {
  const forbidden = fetchLog.filter((item) => {
    if (/\/api\/settings\/probe\//i.test(item.url)) return true;
    if (/\/api\/settings$/i.test(item.url) && item.method !== "GET") return true;
    if (/\/api\/tts\/install/i.test(item.url) && item.method === "POST") return true;
    if (/\/api\/projects\/[^/]+\/(run|consent|pause)/i.test(item.url)) return true;
    if (/\/voices\/catalog\/refresh/i.test(item.url) && item.method === "POST") return true;
    return false;
  });
  assert.deepEqual(
    forbidden,
    [],
    `[${label}] Unexpected forbidden requests: ${JSON.stringify(forbidden)}`,
  );
}

async function openSettingsTtsOmni(session, { mobile = false } = {}) {
  const isOpen = await session.evalJs(`Boolean(document.getElementById("settings-page") && !document.getElementById("settings-page").hidden)`);
  if (!isOpen) {
    const btnId = mobile ? "mobile-setup-btn" : "open-setup-btn";
    await session.evalJs(`document.getElementById(${JSON.stringify(btnId)}).click()`);
    await session.waitFor(`!document.getElementById("settings-page").hidden`, {
      timeoutMs: 8000,
      label: "Settings page opens",
    });
  }
  await session.evalJs(`(() => {
    document.getElementById("settings-tab-tts").click();
    const eng = document.getElementById("settings-tts-engine");
    if (eng.value !== "omnivoice") {
      eng.value = "omnivoice";
      eng.dispatchEvent(new Event("change", { bubbles: true }));
    }
  })()`);
  await session.waitFor(
    `!document.getElementById("settings-panel-tts").hidden && !document.getElementById("settings-omni-voices-block").hidden && !document.getElementById("settings-voice-library-count").hidden`,
    { timeoutMs: 8000, label: "Settings TTS OmniVoice block ready" },
  );
}

async function attachBatchFlatFiles(session, filePaths) {
  await session.setFileInput("#omni-batch-files-input", filePaths);
  await session.evalJs(`(() => {
    const inp = document.getElementById("omni-batch-files-input");
    if (inp) inp.dispatchEvent(new Event("change", { bubbles: true }));
  })()`);
}

async function attachBatchDirectorySpec(session, fileSpecs) {
  // fileSpecs: Array<{ absPath: string, relPath: string, mime?: string }>
  const encoded = fileSpecs.map((spec) => ({
    relPath: spec.relPath,
    baseName: spec.relPath.split("/").pop(),
    mime: spec.mime || "audio/wav",
    b64: fs.readFileSync(spec.absPath).toString("base64"),
  }));
  await session.evalJs(`((specs) => {
    const inp = document.getElementById("omni-batch-dir-input");
    const dt = new DataTransfer();
    const files = specs.map((item) => {
      const bin = atob(item.b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
      const f = new File([bytes], item.baseName, { type: item.mime });
      Object.defineProperty(f, "webkitRelativePath", { value: item.relPath, configurable: true });
      dt.items.add(f);
      return f;
    });
    Object.defineProperty(inp, "files", { value: dt.files, configurable: true });
    // Ensure webkitRelativePath survives DataTransfer.files in Chromium
    for (let i = 0; i < dt.files.length; i += 1) {
      if (!dt.files[i].webkitRelativePath) {
        Object.defineProperty(dt.files[i], "webkitRelativePath", { value: specs[i].relPath, configurable: true });
      }
    }
    inp.dispatchEvent(new Event("change", { bubbles: true }));
    return dt.files.length;
  })(${JSON.stringify(encoded)})`);
}

async function selectBatchLanguages(session, byName = {}) {
  const rows = await readReviewRows(session);
  for (const row of rows) {
    if (row.saveState === "saved") continue;
    const languages = byName[row.name] || ["vi"];
    await session.evalJs(`((rowId, languages) => {
      const selector = '[data-row-id="' + rowId + '"] [data-omni-batch-languages] input[type="checkbox"]';
      const values = Array.from(document.querySelectorAll(selector)).map((el) => el.value);
      if (values.length !== 14) throw new Error("Each batch voice must offer all 14 language tags");
      for (const value of values) {
        const input = Array.from(document.querySelectorAll(selector)).find((el) => el.value === value);
        if (input.checked !== languages.includes(value)) input.click();
      }
    })(${JSON.stringify(row.rowId)}, ${JSON.stringify(languages)})`);
  }
}

function assertLanguagePart(formFields, languages) {
  const parts = formFields.filter((field) => field.startsWith("supported_languages="));
  assert.equal(parts.length, 1, "Each speaker must send one JSON array language part");
  assert.deepEqual(JSON.parse(parts[0].slice("supported_languages=".length)), languages);
}

async function pressEscape(session) {
  await session.send("Input.dispatchKeyEvent", {
    type: "keyDown",
    key: "Escape",
    code: "Escape",
    windowsVirtualKeyCode: 27,
    nativeVirtualKeyCode: 27,
  });
  await session.send("Input.dispatchKeyEvent", {
    type: "keyUp",
    key: "Escape",
    code: "Escape",
    windowsVirtualKeyCode: 27,
    nativeVirtualKeyCode: 27,
  });
}

async function verifyBatchDialogFitsViewport(session, label) {
  const metrics = await session.evalJs(`(() => {
    const dlg = document.getElementById("omni-batch-voice-dialog");
    const rect = dlg.getBoundingClientRect();
    const pickFilesRect = document.getElementById("omni-batch-pick-files-btn").getBoundingClientRect();
    const cancelRect = document.getElementById("omni-batch-cancel-btn").getBoundingClientRect();
    const submitRect = document.getElementById("omni-batch-submit-btn").getBoundingClientRect();
    const checkedEls = Array.from(dlg.querySelectorAll(
      "#omni-batch-guide, .omni-batch-example-card, .omni-batch-row, .omni-batch-row-name, .omni-batch-remove-btn"
    )).map((el) => {
      const r = el.getBoundingClientRect();
      return {
        tag: el.tagName,
        cls: el.className,
        left: r.left,
        right: r.right,
        width: r.width,
      };
    });
    const rowInputs = checkedEls.filter((item) => item.cls.includes("omni-batch-row-name"));
    const overflowingEls = checkedEls.filter((item) => item.width > 0 && (item.right > rect.right + 2 || item.left < rect.left - 2));
    return {
      docOverflow: document.documentElement.scrollWidth - window.innerWidth,
      vw: window.innerWidth,
      dlgWidth: rect.width,
      dlgLeft: rect.left,
      dlgRight: rect.right,
      pickFilesFits: pickFilesRect.width > 40 && pickFilesRect.right <= window.innerWidth + 2,
      cancelFits: cancelRect.width > 30 && cancelRect.right <= window.innerWidth + 2,
      submitFits: submitRect.width > 40 && submitRect.right <= window.innerWidth + 2,
      rowInputs,
      overflowingEls,
    };
  })()`);
  assert.ok(metrics.docOverflow <= 1, `[${label}] Document horizontal overflow: ${metrics.docOverflow}px`);
  assert.deepEqual(metrics.overflowingEls, [], `[${label}] Dialog child elements overflowed: ${JSON.stringify(metrics.overflowingEls)}`);
  assert.ok(
    metrics.dlgWidth > 0 && metrics.dlgLeft >= -2 && metrics.dlgRight <= metrics.vw + 2,
    `[${label}] Dialog does not fit viewport (${metrics.vw}px): ${JSON.stringify(metrics)}`,
  );
  assert.equal(metrics.pickFilesFits, true, `[${label}] Pick files button must fit viewport`);
  assert.equal(metrics.cancelFits, true, `[${label}] Cancel button must fit viewport`);
  assert.equal(metrics.submitFits, true, `[${label}] Submit button must fit viewport`);
  for (const r of metrics.rowInputs) {
    assert.ok(r.width > 60 && r.right <= metrics.vw + 2, `[${label}] Row input overflow: ${JSON.stringify(r)}`);
  }
}

async function readReviewRows(session) {
  return session.evalJs(`Array.from(document.querySelectorAll("#omni-batch-review-list .omni-batch-row")).map((li) => ({
    rowId: li.dataset.rowId,
    saveState: li.dataset.saveState,
    eligible: li.dataset.eligible === "true",
    checked: Boolean(li.querySelector(".omni-batch-row-checkbox")?.checked),
    name: li.querySelector(".omni-batch-row-name")?.value || "",
    nameDisabled: Boolean(li.querySelector(".omni-batch-row-name")?.disabled),
    languages: Array.from(li.querySelectorAll('[data-omni-batch-languages] input:checked')).map((el) => el.value),
    badge: li.querySelector(".omni-batch-status-badge")?.textContent?.trim() || "",
    source: li.querySelector(".omni-batch-row-source")?.textContent?.trim() || "",
    emotions: Array.from(li.querySelectorAll(".omni-batch-emo-chip")).map((c) => c.textContent.trim()),
    messages: Array.from(li.querySelectorAll(".omni-batch-row-msg")).map((m) => m.textContent.trim()),
  }))`);
}

async function run() {
  const flat = cfg.flatFiles;
  const dirSpecs = cfg.dirSpecs;

  await withBrowserSession(
    {
      chromeBin: cfg.chromeBin,
      viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
      reducedMotion: false,
      artifactDir: cfg.artifactDir || "",
      sessionLabel: "omni-batch-ui",
    },
    async (session) => {
      // =====================================================================
      // PART 1: Settings entry, visibility, inline guidance, flat batch,
      // preflight double names + unsupported, locale switch preservation,
      // no writes before confirm
      // =====================================================================
      await session.navigate(cfg.settingsBaseUrl);
      await waitForStudioReady(session, `!document.getElementById("reader-empty").hidden`, "empty library boots");
      await installFetchSpy(session);

      const bootCheck = await session.evalJs(`({
        headStyles: document.querySelectorAll("head style").length,
        bodyStyles: document.querySelectorAll("body style").length,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
      })`);
      assert.equal(bootCheck.headStyles, 0, "Zero inline <style> in <head>");
      assert.equal(bootCheck.bodyStyles, 0, "Zero inline <style> in <body>");
      assert.ok(bootCheck.overflow <= 1, `No desktop overflow on boot: ${bootCheck.overflow}`);

      await openSettingsTtsOmni(session);

      const entryCheck = await session.evalJs(`({
        batchBtnText: document.getElementById("settings-omni-batch-voice-btn")?.textContent?.trim() || "",
        batchBtnDisabled: Boolean(document.getElementById("settings-omni-batch-voice-btn")?.disabled),
        countText: document.getElementById("settings-voice-library-count")?.textContent?.trim() || "",
      })`);
      assert.equal(entryCheck.batchBtnText, "Thêm nhiều giọng");
      assert.equal(entryCheck.batchBtnDisabled, false);
      assert.equal(entryCheck.countText, "0 giọng");

      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-batch-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-batch-voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "Batch dialog opens from Settings",
      });

      const openVi = await session.evalJs(`({
        title: document.getElementById("omni-batch-title").textContent.trim(),
        focusedId: document.activeElement?.id || "",
        stepsCount: document.querySelectorAll("#omni-batch-guide .omni-batch-guide-steps li").length,
        exampleText: document.getElementById("omni-batch-example-details").textContent,
        submitDisabled: Boolean(document.getElementById("omni-batch-submit-btn").disabled),
      })`);
      assert.equal(openVi.title, "Thêm nhiều giọng OmniVoice");
      assert.equal(openVi.focusedId, "omni-batch-pick-files-btn");
      assert.equal(openVi.stepsCount, 3);
      assert.ok(openVi.exampleText.includes("neutral.wav") && openVi.exampleText.includes("Trung tính"));
      assert.equal(openVi.submitDisabled, true, "Save must start disabled with 0 rows");
      await verifyBatchDialogFitsViewport(session, "desktop-1440-batch-empty");

      // Attach 4 flat files: An.wav, dup/An.wav (duplicate stem!), Cuong.wav, BadFormat.txt
      await attachBatchFlatFiles(session, [flat.an1, flat.anDup, flat.cuong, flat.badTxt]);
      await session.waitFor(`document.querySelectorAll("#omni-batch-review-list .omni-batch-row").length === 4`, {
        timeoutMs: 5000,
        label: "4 flat rows populate review list",
      });

      // Without tags even a valid file/name remains ineligible and cannot write.
      await selectBatchLanguages(session, { Cuong: [] });
      let rows = await readReviewRows(session);
      assert.equal(rows.find((r) => r.name === "Cuong")?.eligible, false);
      assert.equal(await session.evalJs(`document.getElementById("omni-batch-submit-btn").disabled`), true);
      assert.equal((await readFetchSpy(session)).filter((f) => f.method === "POST").length, 0);
      await selectBatchLanguages(session, { Cuong: ["vi", "en"] });
      rows = await readReviewRows(session);
      assert.equal(rows.length, 4);
      const anRows = rows.filter((r) => r.name === "An");
      assert.equal(anRows.length, 2, "Expected 2 rows named An");
      assert.ok(anRows.every((r) => !r.eligible && r.badge === "Cần sửa"), `Both An rows must be blocked as duplicates: ${JSON.stringify(anRows)}`);
      const badRow = rows.find((r) => r.source.includes("BadFormat.txt"));
      assert.ok(badRow && !badRow.eligible && badRow.badge === "Cần sửa", `BadFormat.txt must be invalid: ${JSON.stringify(badRow)}`);
      const cuongRow = rows.find((r) => r.name === "Cuong");
      assert.ok(cuongRow && cuongRow.eligible && cuongRow.badge === "Sẵn sàng", `Cuong must be eligible: ${JSON.stringify(cuongRow)}`);

      // Edit one duplicate name to "An Hai" -> both An and An Hai become eligible immediately!
      await session.evalJs(`(() => {
        const inputs = Array.from(document.querySelectorAll("#omni-batch-review-list .omni-batch-row-name"))
          .filter((el) => el.value === "An");
        inputs[1].value = "An Hai";
        inputs[1].dispatchEvent(new Event("input", { bubbles: true }));
      })()`);

      rows = await readReviewRows(session);
      assert.equal(rows.filter((r) => r.eligible).length, 3, "Renaming duplicate should unlock both rows + Cuong");

      // Switch locale VI -> EN -> VI while dialog is open with files/edited names/errors -> preserve everything!
      await session.evalJs(`window.StudioI18n.setLocale("en", { persist: false })`);
      await session.waitFor(`document.getElementById("omni-batch-title").textContent.trim() === "Add multiple OmniVoice voices"`, {
        timeoutMs: 4000,
        label: "Batch dialog switches to EN",
      });
      const enSnapshot = await session.evalJs(`({
        title: document.getElementById("omni-batch-title").textContent.trim(),
        desc: document.getElementById("omni-batch-desc").textContent.trim(),
        guide: document.getElementById("omni-batch-guide").textContent.trim(),
        pickFiles: document.getElementById("omni-batch-pick-files-btn").textContent.trim(),
        pickDir: document.getElementById("omni-batch-pick-dir-btn").textContent.trim(),
        submit: document.getElementById("omni-batch-submit-btn").textContent.trim(),
      })`);
      assert.equal(hasViDiacritics(enSnapshot.title), false, `EN title leaked VI: ${enSnapshot.title}`);
      assert.equal(hasViDiacritics(enSnapshot.desc), false, `EN desc leaked VI: ${enSnapshot.desc}`);
      assert.equal(hasViDiacritics(enSnapshot.guide), false, `EN guide leaked VI: ${enSnapshot.guide}`);
      assert.equal(enSnapshot.pickFiles, "Choose audio files");
      assert.equal(enSnapshot.pickDir, "Choose voice folder");
      assert.equal(enSnapshot.submit, "Save 3 voices");

      const enRows = await readReviewRows(session);
      assert.equal(enRows.length, 4, "Locale switch must preserve all 4 rows and their files");
      assert.ok(enRows.some((r) => r.name === "An Hai" && r.badge === "Ready"), "Edited name must survive locale switch");
      assert.deepEqual(enRows.find((r) => r.name === "Cuong")?.languages, ["vi", "en"], "Per-voice tags must survive locale switch");
      assert.ok(enRows.some((r) => r.source.includes("BadFormat.txt") && r.badge === "Needs attention"), "Error row must localize to EN");

      // Switch back to VI and cancel with Escape -> 0 POSTs written before confirm!
      await session.evalJs(`window.StudioI18n.setLocale("vi", { persist: false })`);
      await session.waitFor(`document.getElementById("omni-batch-title").textContent.trim() === "Thêm nhiều giọng OmniVoice"`, {
        timeoutMs: 4000,
        label: "Batch dialog returns to VI",
      });

      // Remove BadFormat.txt row to verify remove control works cleanly
      await session.evalJs(`(() => {
        const badLi = Array.from(document.querySelectorAll("#omni-batch-review-list .omni-batch-row"))
          .find((li) => li.textContent.includes("BadFormat.txt"));
        badLi.querySelector(".omni-batch-remove-btn").click();
      })()`);
      assert.equal((await readReviewRows(session)).length, 3, "Remove button must remove only bad row");

      await pressEscape(session);
      await session.waitFor(`!document.getElementById("omni-batch-voice-dialog").open`, {
        timeoutMs: 4000,
        label: "Escape closes batch dialog",
      });
      let fetchLog = await readFetchSpy(session);
      assert.equal(
        fetchLog.filter((f) => f.method === "POST").length,
        0,
        `Zero POSTs allowed before explicit Save: ${JSON.stringify(fetchLog)}`,
      );

      // =====================================================================
      // PART 2: Partial errors (real 400 too-short + simulated uncertain) +
      // double-click guard + retry ONLY failed + further creates after partial
      // + server 409 duplicate after uncertain commit (no overwrite!)
      // =====================================================================
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-batch-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-batch-voice-dialog")?.open)`, {
        timeoutMs: 4000,
        label: "Batch dialog reopens clean",
      });
      assert.equal((await readReviewRows(session)).length, 0, "Reopened dialog starts clean");

      await attachBatchFlatFiles(session, [flat.mai, flat.loiNgan, flat.quang]);
      await session.waitFor(`document.querySelectorAll("#omni-batch-review-list .omni-batch-row").length === 3`, {
        timeoutMs: 4000,
        label: "3 flat rows loaded for partial error test",
      });

      await selectBatchLanguages(session);

      // Inject 1-time network drop on "Quang" so Mai=201, LoiNgan=400 (real server), Quang=uncertain
      await session.evalJs(`window.__omniBatchFaultOnce["Quang"] = "network_uncertain"; true`);

      // Double-click guard: click submit twice synchronously
      await session.evalJs(`(() => {
        const btn = document.getElementById("omni-batch-submit-btn");
        btn.click();
        btn.click();
      })()`);

      await session.waitFor(
        `document.getElementById("omni-batch-voice-form").getAttribute("aria-busy") === "false" && !document.getElementById("omni-batch-feedback").hidden`,
        { timeoutMs: 15000, label: "Partial batch run completes" },
      );

      fetchLog = await readFetchSpy(session);
      const run1Posts = fetchLog.filter((f) => f.method === "POST" && f.url.includes("/api/tts/omnivoice/voices"));
      assert.equal(run1Posts.length, 3, `Double-click must guard against duplicate POSTs (expected 3, got ${run1Posts.length})`);

      rows = await readReviewRows(session);
      const maiRow = rows.find((r) => r.name === "Mai");
      const loiRow = rows.find((r) => r.name === "LoiNgan");
      const quangRow = rows.find((r) => r.name === "Quang");
      assert.equal(maiRow?.saveState, "saved", `Mai should be saved: ${JSON.stringify(maiRow)}`);
      assert.equal(maiRow?.nameDisabled, true, "Saved row must be locked");
      assert.equal(loiRow?.saveState, "failed", `LoiNgan (<1s) should fail server validation: ${JSON.stringify(loiRow)}`);
      assert.equal(quangRow?.saveState, "uncertain", `Quang should be marked uncertain: ${JSON.stringify(quangRow)}`);

      // Settings count must ALREADY refresh immediately after partial success!
      const countAfterPartial = await session.evalJs(`document.getElementById("settings-voice-library-count").textContent.trim()`);
      assert.equal(countAfterPartial, "1 giọng", "Settings voice count must refresh immediately after partial save");

      // Exclude LoiNgan (bad <1s WAV), click Retry -> ONLY Quang is POSTed (Mai is NOT created twice!)
      await clearFetchSpy(session);
      await session.evalJs(`(() => {
        const loiLi = Array.from(document.querySelectorAll("#omni-batch-review-list .omni-batch-row"))
          .find((li) => li.querySelector(".omni-batch-row-name")?.value === "LoiNgan");
        const chk = loiLi.querySelector(".omni-batch-row-checkbox");
        chk.checked = false;
        chk.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);

      const retryBtnText = await session.evalJs(`document.getElementById("omni-batch-submit-btn").textContent.trim()`);
      assert.equal(retryBtnText, "Thử lại 1 giọng lỗi");

      await session.evalJs(`document.getElementById("omni-batch-submit-btn").click()`);
      await session.waitFor(
        `document.getElementById("omni-batch-voice-form").getAttribute("aria-busy") === "false" && document.getElementById("settings-voice-library-count").textContent.trim() === "2 giọng"`,
        { timeoutMs: 12000, label: "Retry saves only Quang and refreshes count to 2" },
      );

      fetchLog = await readFetchSpy(session);
      const retryPosts = fetchLog.filter((f) => f.method === "POST" && f.url.includes("/api/tts/omnivoice/voices"));
      assert.deepEqual(
        retryPosts.map((p) => p.voiceName),
        ["Quang"],
        `Retry must ONLY POST failed/uncertain eligible row Quang, never Mai or excluded LoiNgan: ${JSON.stringify(retryPosts)}`,
      );

      // Further create after partial: append Chi.wav + Duong.wav (with network_after_write fault on Duong to verify uncertain -> server 409 duplicate surfacing without overwrite!)
      await clearFetchSpy(session);
      await attachBatchFlatFiles(session, [flat.chi, flat.duong]);
      await session.waitFor(`document.querySelectorAll("#omni-batch-review-list .omni-batch-row").length === 5`, {
        timeoutMs: 4000,
        label: "Further files appended after partial",
      });
      await selectBatchLanguages(session);
      await session.evalJs(`window.__omniBatchFaultOnce["Duong"] = "network_after_write"; true`);
      await session.evalJs(`document.getElementById("omni-batch-submit-btn").click()`);
      await session.waitFor(
        `document.getElementById("omni-batch-voice-form").getAttribute("aria-busy") === "false" && document.getElementById("settings-voice-library-count").textContent.trim() === "4 giọng"`,
        { timeoutMs: 12000, label: "Chi saved and Duong committed on server before simulated drop -> catalog count refreshes to 4" },
      );

      rows = await readReviewRows(session);
      const chiRow = rows.find((r) => r.name === "Chi");
      const duongRow = rows.find((r) => r.name === "Duong");
      assert.equal(chiRow?.saveState, "saved");
      assert.equal(duongRow?.saveState, "uncertain");
      // Because catalog refreshed after uncertain drop, Duong is now also detected as duplicate_existing so it cannot overwrite!
      assert.equal(duongRow?.eligible, false, "Uncertain row whose voice already exists on server must be surfaced as duplicate and not overwrite");
      assert.ok(
        duongRow?.messages.some((m) => m.includes("đã tồn tại") || m.includes("already exists")),
        `Expected duplicate surfacing for uncertain committed voice: ${JSON.stringify(duongRow)}`,
      );

      // Close batch dialog
      await session.evalJs(`document.getElementById("omni-batch-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-batch-voice-dialog").open`, {
        timeoutMs: 4000,
        label: "Batch dialog closes after partial/further creates",
      });

      // =====================================================================
      // PART 3: Grouped Directory Picker Mode (deterministic primary neutral,
      // optional happy/sad/angry, Vietnamese names, missing neutral,
      // ambiguous emotion, unknown audio) + Reopen persistence
      // =====================================================================
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-batch-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-batch-voice-dialog")?.open)`, {
        timeoutMs: 4000,
        label: "Batch dialog opens for grouped directory mode",
      });

      await attachBatchDirectorySpec(session, dirSpecs);
      await session.waitFor(`document.querySelectorAll("#omni-batch-review-list .omni-batch-row").length === 4`, {
        timeoutMs: 5000,
        label: "4 grouped speaker folders parsed into review list",
      });

      await selectBatchLanguages(session, { "Minh Anh": ["vi", "en", "ja"], "Quốc Bảo": ["fr"] });

      // Zero POSTs before confirm
      fetchLog = await readFetchSpy(session);
      assert.equal(fetchLog.filter((f) => f.method === "POST").length, 0, "Directory parse must emit 0 POSTs");

      rows = await readReviewRows(session);
      const minhAnh = rows.find((r) => r.name === "Minh Anh");
      const quocBao = rows.find((r) => r.name === "Quốc Bảo");
      const thieuChuan = rows.find((r) => r.name === "Thiếu Chuẩn");
      const moHo = rows.find((r) => r.name === "Mơ Hồ");

      assert.ok(minhAnh && minhAnh.eligible, `Minh Anh must be eligible: ${JSON.stringify(minhAnh)}`);
      assert.ok(
        minhAnh.emotions.some((e) => e.includes("Trung tính: 3") && e.includes("neutral.wav")),
        `Minh Anh must pick neutral.wav as primary among 3 neutrals: ${JSON.stringify(minhAnh.emotions)}`,
      );
      assert.ok(minhAnh.emotions.some((e) => e.includes("Vui: 1")), "Minh Anh must include happy");
      assert.ok(minhAnh.emotions.some((e) => e.includes("Buồn: 1")), "Minh Anh must include sad");
      assert.ok(minhAnh.emotions.some((e) => e.includes("Giận: 1")), "Minh Anh must include angry");
      assert.ok(
        minhAnh.messages.some((m) => m.includes("extra_note.wav")),
        `Minh Anh must surface unknown audio warning: ${JSON.stringify(minhAnh.messages)}`,
      );

      assert.ok(quocBao && quocBao.eligible, `Quốc Bảo must be eligible: ${JSON.stringify(quocBao)}`);
      assert.ok(
        quocBao.emotions.some((e) => e.includes("Trung tính: 2") && e.includes("Trung tính.wav")),
        `Quốc Bảo must recognize localized Vietnamese neutral clips: ${JSON.stringify(quocBao.emotions)}`,
      );
      assert.ok(quocBao.emotions.some((e) => e.includes("Vui: 1")) && quocBao.emotions.some((e) => e.includes("Giận: 1")));

      assert.ok(thieuChuan && !thieuChuan.eligible, `Thiếu Chuẩn must be blocked: ${JSON.stringify(thieuChuan)}`);
      assert.ok(thieuChuan.emotions.some((e) => e.includes("Trung tính: 0")), "Thiếu Chuẩn must show 0 neutral");
      assert.ok(thieuChuan.messages.some((m) => m.includes("Trung tính")), "Thiếu Chuẩn must report missing neutral");

      assert.ok(moHo && !moHo.eligible, `Mơ Hồ must be blocked: ${JSON.stringify(moHo)}`);
      assert.ok(moHo.emotions.some((e) => e.includes("Vui: 2")), "Mơ Hồ must flag 2 happy files as ambiguous");

      // Remove Mơ Hồ, exclude Thiếu Chuẩn, save Minh Anh & Quốc Bảo
      await session.evalJs(`(() => {
        const list = Array.from(document.querySelectorAll("#omni-batch-review-list .omni-batch-row"));
        const moHoLi = list.find((li) => li.querySelector(".omni-batch-row-name")?.value === "Mơ Hồ");
        moHoLi.querySelector(".omni-batch-remove-btn").click();
        const thieuLi = Array.from(document.querySelectorAll("#omni-batch-review-list .omni-batch-row"))
          .find((li) => li.querySelector(".omni-batch-row-name")?.value === "Thiếu Chuẩn");
        const chk = thieuLi.querySelector(".omni-batch-row-checkbox");
        chk.checked = false;
        chk.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);

      await session.evalJs(`document.getElementById("omni-batch-submit-btn").click()`);
      await session.waitFor(
        `document.getElementById("omni-batch-voice-form").getAttribute("aria-busy") === "false" && document.getElementById("settings-voice-library-count").textContent.trim() === "6 giọng"`,
        { timeoutMs: 15000, label: "Grouped directory batch saves Minh Anh and Quốc Bảo -> count 6" },
      );

      fetchLog = await readFetchSpy(session);
      const dirPosts = fetchLog.filter((f) => f.method === "POST" && f.url.includes("/api/tts/omnivoice/voices"));
      assert.equal(dirPosts.length, 2, `Expected exactly 2 grouped POSTs, got ${dirPosts.length}`);
      const minhPost = dirPosts.find((p) => p.voiceName === "Minh Anh");
      const quocPost = dirPosts.find((p) => p.voiceName === "Quốc Bảo");
      assert.deepEqual(
        minhPost.formFields.filter((field) => !field.startsWith("supported_languages=")),
        [
          "name=Minh Anh",
          "neutral:file:neutral.wav",
          "neutral:file:neutral-2.wav",
          "neutral:file:neutral-10.wav",
          "happy:file:happy.wav",
          "sad:file:sad.wav",
          "angry:file:angry.wav",
        ],
        `Minh Anh multipart order/filenames must be deterministic & path-free: ${JSON.stringify(minhPost.formFields)}`,
      );
      assert.deepEqual(
        quocPost.formFields.filter((field) => !field.startsWith("supported_languages=")),
        [
          "name=Quốc Bảo",
          "neutral:file:Trung tính.wav",
          "neutral:file:Trung tính 2.wav",
          "happy:file:Vui.wav",
          "angry:file:Giận.wav",
        ],
        `Quốc Bảo localized multipart fields mismatch: ${JSON.stringify(quocPost.formFields)}`,
      );
      assertLanguagePart(minhPost.formFields, ["vi", "en", "ja"]);
      assertLanguagePart(quocPost.formFields, ["fr"]);
      assertNoForbiddenTraffic(fetchLog, "settings-batch-all");

      // Reopen persistence check: full page reload -> Settings -> OmniVoice still has 6 voices & exact details!
      await session.navigate(cfg.settingsBaseUrl);
      await waitForStudioReady(session, `!document.getElementById("reader-empty").hidden`, "page reloads cleanly");
      await installFetchSpy(session);
      await openSettingsTtsOmni(session);
      await session.waitFor(`document.getElementById("settings-voice-library-count").textContent.trim() === "6 giọng"`, {
        timeoutMs: 8000,
        label: "All 6 batch voices persist after reload",
      });

      const persistedTags = await session.evalJs(`(async () => {
        const { voices } = await (await fetch("/api/tts/omnivoice/voices")).json();
        return Object.fromEntries(voices.map((v) => [v.label, v.supported_languages]));
      })()`);
      assert.deepEqual(persistedTags["Minh Anh"], ["vi", "en", "ja"]);
      assert.deepEqual(persistedTags["Quốc Bảo"], ["fr"]);
      const filteredNames = await session.evalJs(`(async () => {
        const results = {};
        for (const language of ["vi", "en", "ja", "fr", "de"]) {
          const response = await fetch("/api/tts/omnivoice/voices?language=" + language);
          if (!response.ok) throw new Error("Target-language catalog failed: " + response.status);
          results[language] = (await response.json()).voices.map((v) => v.label).sort();
        }
        return results;
      })()`);
      assert.deepEqual(filteredNames.vi, ["Chi", "Duong", "Mai", "Minh Anh", "Quang"]);
      assert.deepEqual(filteredNames.en, ["Minh Anh"]);
      assert.deepEqual(filteredNames.ja, ["Minh Anh"]);
      assert.deepEqual(filteredNames.fr, ["Quốc Bảo"]);
      assert.deepEqual(filteredNames.de, []);
      const persistedNames = await session.evalJs(`Array.from(document.querySelectorAll("#settings-voice-library-list .settings-voice-item-name")).map((el) => el.textContent.trim()).sort()`);
      assert.deepEqual(persistedNames, ["Chi", "Duong", "Mai", "Minh Anh", "Quang", "Quốc Bảo"]);
      const displayedTags = await session.evalJs(`Object.fromEntries(Array.from(document.querySelectorAll('#settings-voice-library-list .settings-voice-item')).map((el) => [
        el.querySelector('.settings-voice-item-name').textContent.trim(),
        Array.from(el.querySelectorAll('[data-lang]')).map((tag) => tag.dataset.lang),
      ]))`);
      assert.deepEqual(displayedTags["Minh Anh"], ["vi", "en", "ja"]);
      assert.deepEqual(displayedTags["Quốc Bảo"], ["fr"]);

      // Click Minh Anh in library list and verify detail shows neutral: 3, happy: 1, sad: 1, angry: 1
      await session.evalJs(`(() => {
        const btn = Array.from(document.querySelectorAll("#settings-voice-library-list .settings-voice-item"))
          .find((el) => el.textContent.includes("Minh Anh"));
        btn.click();
      })()`);
      await session.waitFor(
        `document.querySelector('#settings-omni-detail-samples [data-emotion="neutral"]')?.dataset.count === "3"`,
        { timeoutMs: 8000, label: "Minh Anh detail shows 3 neutral clips after reload" },
      );
      assert.deepEqual(await session.evalJs(`Array.from(document.querySelectorAll('#settings-omni-detail-lang [data-lang]')).map((el) => el.dataset.lang)`), ["vi", "en", "ja"]);

      // =====================================================================
      // PART 4: Single-Add switch entry point (from Voice Assignment Dialog),
      // role assignment stability, and 320px mobile responsive + EN/VI check
      // =====================================================================
      await session.navigate(cfg.studioBaseUrl);
      await waitForStudioReady(
        session,
        `document.querySelectorAll("#voice-list .voice-row").length >= 2`,
        "Studio OmniVoice project loads",
      );
      await installFetchSpy(session);
      await clearFetchSpy(session);

      // Open Voice Assignment dialog for character role -> click Thêm giọng -> click Thêm nhiều giọng
      await session.evalJs(`(() => {
        const rows = Array.from(document.querySelectorAll("#voice-list .voice-row"));
        const target = rows.find((r) => r.textContent.includes("Minh Anh")) || rows[1];
        target.querySelector("button").click();
      })()`);
      await session.waitFor(`Boolean(document.getElementById("voice-dialog")?.open)`, {
        timeoutMs: 6000,
        label: "Voice assignment dialog opens",
      });
      await session.evalJs(`document.getElementById("voice-dialog-omni-add-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "Single Add dialog opens from Voice dialog",
      });
      await session.evalJs(`document.getElementById("omni-add-switch-batch-btn").click()`);
      await session.waitFor(
        `!document.getElementById("omni-add-voice-dialog").open && Boolean(document.getElementById("omni-batch-voice-dialog")?.open)`,
        { timeoutMs: 5000, label: "Switched cleanly from Single Add to Batch dialog" },
      );

      await attachBatchFlatFiles(session, [flat.ha, flat.khang]);
      await session.waitFor(`document.querySelectorAll("#omni-batch-review-list .omni-batch-row").length === 2`, {
        timeoutMs: 4000,
        label: "2 flat voices queued from Voice dialog switch",
      });
      await selectBatchLanguages(session, { Ha: ["vi", "en"] });
      await session.evalJs(`document.getElementById("omni-batch-submit-btn").click()`);
      await session.waitFor(
        `document.getElementById("omni-batch-voice-form").getAttribute("aria-busy") === "false" && document.getElementById("omni-batch-submit-btn").textContent.trim() === "Xong"`,
        { timeoutMs: 12000, label: "Batch create from Voice dialog completes" },
      );

      // Click Xong to close batch dialog -> Voice dialog select immediately contains Ha and Khang
      await session.evalJs(`document.getElementById("omni-batch-submit-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-batch-voice-dialog").open`, {
        timeoutMs: 4000,
        label: "Batch dialog closes on Done",
      });

      const voiceSelectLabels = await session.evalJs(`Array.from(document.getElementById("voice-dialog-select").querySelectorAll("option")).map((o) => o.textContent.trim())`);
      assert.ok(
        voiceSelectLabels.some((lbl) => lbl === "Ha" || lbl.startsWith("Ha (")) &&
          voiceSelectLabels.some((lbl) => lbl === "Khang" || lbl.startsWith("Khang (")),
        `Voice dialog select should immediately include Ha & Khang: ${JSON.stringify(voiceSelectLabels)}`,
      );

      // Cancel Voice dialog without saving -> role assignments stay 100% untouched!
      await session.evalJs(`document.getElementById("voice-dialog-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("voice-dialog").open`, {
        timeoutMs: 4000,
        label: "Voice dialog closes without mutating assignments",
      });

      fetchLog = await readFetchSpy(session);
      assertNoForbiddenTraffic(fetchLog, "studio-batch-switch");

      // =====================================================================
      // PART 5: 320px Mobile Viewport & EN/VI Layout Verification
      // =====================================================================
      await session.setViewport({ width: 320, height: 640, deviceScaleFactor: 2, mobile: true });
      await openSettingsTtsOmni(session, { mobile: true });
      await session.evalJs(`document.getElementById("settings-omni-batch-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-batch-voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "Batch dialog opens on 320px mobile",
      });
      await attachBatchDirectorySpec(session, dirSpecs);
      await session.waitFor(`document.querySelectorAll("#omni-batch-review-list .omni-batch-row").length === 4`, {
        timeoutMs: 5000,
        label: "4 rows rendered on 320px mobile",
      });
      await verifyBatchDialogFitsViewport(session, "mobile-320-vi-populated");

      await session.evalJs(`window.StudioI18n.setLocale("en", { persist: false })`);
      await session.waitFor(`document.getElementById("omni-batch-title").textContent.trim() === "Add multiple OmniVoice voices"`, {
        timeoutMs: 4000,
        label: "Mobile batch dialog switches to EN",
      });
      await verifyBatchDialogFitsViewport(session, "mobile-320-en-populated");

      // Verify reduced-motion CSS disables row/button transitions
      await session.send("Emulation.setEmulatedMedia", {
        features: [{ name: "prefers-reduced-motion", value: "reduce" }],
      });
      const reducedTransition = await session.evalJs(`(() => {
        const row = document.querySelector("#omni-batch-review-list .omni-batch-row");
        return row ? getComputedStyle(row).transitionDuration : "";
      })()`);
      assert.equal(reducedTransition, "0s", `Expected 0s transition under reduced motion, got ${reducedTransition}`);

      await session.evalJs(`document.getElementById("omni-batch-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-batch-voice-dialog").open`, {
        timeoutMs: 4000,
        label: "Mobile batch dialog closes cleanly",
      });

      // Allow ONLY the intentional negative HTTP 400 test (LoiNgan < 1s WAV) on /api/tts/omnivoice/voices
      const allErrors = session.getErrors();
      const intentionalHttpLogRe =
        /^LOG\[error\]: Failed to load resource: the server responded with a status of (400 \(Bad Request\)|409 \(Conflict\)) \(http:\/\/127\.0\.0\.1:\d+\/api\/tts\/omnivoice\/voices(?:\/[^)]+)?\)$/;
      const unexpectedErrors = allErrors.filter((entry) => !intentionalHttpLogRe.test(entry));
      assert.deepEqual(
        unexpectedErrors,
        [],
        `Unexpected console/CSP/runtime errors (omni-batch-ui): ${unexpectedErrors.join(" | ")}`,
      );
    },
  );

  console.log("OMNI_BATCH_UI_E2E_OK");
}

run().catch((err) => {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
