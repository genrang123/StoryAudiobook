// Real Chromium/Edge CDP E2E regression suite for OmniVoice preset library,
// neutral-first / multi-neutral creation, detail view, edit (rename, sample replace,
// primary neutral promotion, optional emotion removal), protected & confirmed delete,
// role chooser + sidebar sync, VI/EN locale & draft preservation, keyboard nav, and 320px/1440px fit.

import assert from "node:assert/strict";
import { withBrowserSession } from "./cdp_harness.mjs";

const [configArg] = process.argv.slice(2);
if (!configArg) {
  throw new Error("Expected JSON config argument");
}
const cfg = JSON.parse(configArg);

const VI_DIACRITIC_RE =
  /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]/i;

function hasViDiacritics(text) {
  return VI_DIACRITIC_RE.test(String(text || ""));
}

async function waitForStudioReady(session, extra = "true", label = "Studio ready") {
  await session.waitFor(
    `document.readyState === "complete" && Boolean(document.querySelector('meta[name="csrf-token"]')?.getAttribute("content")) && Boolean(customElements.get("sakuga-button")) && (${extra})`,
    { timeoutMs: 12000, label },
  );
}

async function installFetchSpy(session) {
  await session.evalJs(`(() => {
    if (window.__omniFetchSpyInstalled) {
      window.__omniFetchLog = [];
      return true;
    }
    const origFetch = window.fetch;
    window.__omniFetchLog = [];
    window.__omniFetchSpyInstalled = true;
    window.fetch = async function(input, init) {
      const url = typeof input === "string" ? input : (input && input.url ? String(input.url) : String(input));
      const method = String((init && init.method) || (input && typeof input === "object" && input.method) || "GET").toUpperCase();
      const formKeys = [];
      if (init && typeof FormData !== "undefined" && init.body instanceof FormData) {
        for (const [k, v] of init.body.entries()) {
          formKeys.push(typeof v === "string" ? (k + "=" + v) : (k + ":file:" + (v && v.name ? v.name : "blob")));
        }
      }
      const entry = {
        method,
        url,
        status: null,
        isFormData: Boolean(init && typeof FormData !== "undefined" && init.body instanceof FormData),
        formKeys,
        bodyText: init && typeof init.body === "string" ? init.body : null,
        responseJson: null,
      };
      window.__omniFetchLog.push(entry);
      const resp = await origFetch.apply(this, arguments);
      entry.status = resp.status;
      if (url.includes("/api/tts/omnivoice/voices")) {
        try {
          entry.responseJson = await resp.clone().json();
        } catch {
          entry.responseJson = null;
        }
      }
      return resp;
    };
    return true;
  })()`);
}

async function clearFetchSpy(session) {
  await session.evalJs(`window.__omniFetchLog = []; true`);
}

async function readFetchSpy(session) {
  return session.evalJs(`Array.isArray(window.__omniFetchLog) ? window.__omniFetchLog.slice() : []`);
}

function assertNoForbiddenTraffic(fetchLog, label) {
  const forbidden = fetchLog.filter((item) => {
    if (/\/api\/settings\/probe\//i.test(item.url)) return true;
    if (/\/api\/tts\/install/i.test(item.url) && item.method === "POST") return true;
    if (/\/api\/projects\/[^/]+\/(run|consent|pause)/i.test(item.url)) return true;
    if (/\/voices\/catalog\/refresh/i.test(item.url) && item.method === "POST") return true;
    return false;
  });
  assert.deepEqual(
    forbidden,
    [],
    `[${label}] Unexpected probe/pipeline/install/refresh mutation requests: ${JSON.stringify(forbidden)}`,
  );
}

// Supports both dedicated #settings-page (if active) and legacy #setup-dialog seamlessly.
async function openSettings(session, { mobile = false } = {}) {
  const isOpen = await session.evalJs(`(() => {
    const page = document.getElementById("settings-page");
    if (page) return !page.hidden;
    const dlg = document.getElementById("setup-dialog");
    return Boolean(dlg && dlg.open);
  })()`);
  if (!isOpen) {
    const btnId = mobile ? "mobile-setup-btn" : "open-setup-btn";
    await session.evalJs(`document.getElementById(${JSON.stringify(btnId)}).click()`);
    await session.waitFor(
      `(() => {
        const page = document.getElementById("settings-page");
        if (page) return !page.hidden;
        const dlg = document.getElementById("setup-dialog");
        return Boolean(dlg && dlg.open);
      })()`,
      { timeoutMs: 8000, label: "Settings opens" },
    );
  }
}

async function closeSettings(session) {
  const isOpen = await session.evalJs(`(() => {
    const page = document.getElementById("settings-page");
    if (page) return !page.hidden;
    const dlg = document.getElementById("setup-dialog");
    return Boolean(dlg && dlg.open);
  })()`);
  if (isOpen) {
    await session.evalJs(`document.getElementById("setup-close-btn").click()`);
    await session.waitFor(
      `(() => {
        const page = document.getElementById("settings-page");
        if (page) return Boolean(page.hidden);
        const dlg = document.getElementById("setup-dialog");
        return !dlg || !dlg.open;
      })()`,
      { timeoutMs: 5000, label: "Settings closes" },
    );
  }
}

async function attachWavFiles(session, fileMap) {
  for (const [emotion, filePaths] of Object.entries(fileMap)) {
    const selector = `#omni-add-voice-dialog input[type="file"][name="${emotion}"]`;
    const list = Array.isArray(filePaths) ? filePaths : [filePaths];
    await session.setFileInput(selector, list);
    await session.evalJs(`(() => {
      const inp = document.querySelector(${JSON.stringify(selector)});
      if (inp) inp.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
  }
}

async function selectSupportedLanguages(session, languages) {
  const available = await session.evalJs(`Array.from(document.querySelectorAll('#omni-supported-languages input[type="checkbox"]')).map((el) => el.value)`);
  assert.deepEqual(available.slice().sort(), ["vi", "en", "zh", "ja", "ko", "fr", "de", "es", "it", "pt", "ru", "hi", "th", "id"].sort());
  await session.evalJs(`((languages) => {
    for (const value of ${JSON.stringify(available)}) {
      const input = document.querySelector('#omni-supported-languages input[value="' + value + '"]');
      if (input.checked !== languages.includes(value)) input.click();
    }
  })(${JSON.stringify(languages)})`);
  const selected = await session.evalJs(`Array.from(document.querySelectorAll('#omni-supported-languages input:checked')).map((el) => el.value).sort()`);
  assert.deepEqual(selected, languages.slice().sort(), "Language choices must update through checkbox events");
}

function assertLanguagePart(formKeys, languages) {
  const parts = formKeys.filter((key) => key.startsWith("supported_languages="));
  assert.equal(parts.length, 1, "Capabilities must be one JSON array multipart text field");
  assert.deepEqual(JSON.parse(parts[0].slice("supported_languages=".length)).sort(), languages.slice().sort());
}

async function setVoiceName(session, value) {
  await session.evalJs(`(() => {
    const inp = document.getElementById("omni-voice-name");
    inp.value = ${JSON.stringify(value)};
    inp.dispatchEvent(new Event("input", { bubbles: true }));
  })()`);
}

async function renameInAnotherEditor(session, id, label) {
  const route = `/api/tts/omnivoice/voices/${encodeURIComponent(id)}`;
  const status = await session.evalJs(`(async () => {
    const route = ${JSON.stringify(route)};
    const {voice} = await (await fetch(route)).json();
    const change = new FormData();
    change.set("revision", voice.revision);
    change.set("name", ${JSON.stringify(label)});
    return (await fetch(route, {
      method: "PATCH", body: change,
      headers: {"X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content},
    })).status;
  })()`);
  assert.equal(status, 200);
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

async function verifyDialogFitsViewport(session, label) {
  const metrics = await session.evalJs(`(() => {
    const dlg = document.getElementById("omni-add-voice-dialog");
    const rect = dlg.getBoundingClientRect();
    const nameRect = document.getElementById("omni-voice-name").getBoundingClientRect();
    const cancelRect = document.getElementById("omni-add-voice-cancel-btn").getBoundingClientRect();
    const submitRect = document.getElementById("omni-add-voice-submit-btn").getBoundingClientRect();
    const inputRects = ["neutral", "happy", "sad", "angry"].map((emotion) => {
      const el = dlg.querySelector('input[type="file"][name="' + emotion + '"]');
      const r = el.getBoundingClientRect();
      return { emotion, left: r.left, right: r.right, width: r.width, height: r.height };
    });
    return {
      docOverflow: document.documentElement.scrollWidth - window.innerWidth,
      vw: window.innerWidth,
      dlgWidth: rect.width,
      dlgLeft: rect.left,
      dlgRight: rect.right,
      nameFits: nameRect.width > 80 && nameRect.right <= window.innerWidth + 2,
      cancelFits: cancelRect.width > 30 && cancelRect.right <= window.innerWidth + 2,
      submitFits: submitRect.width > 40 && submitRect.right <= window.innerWidth + 2,
      inputRects,
    };
  })()`);
  assert.ok(metrics.docOverflow <= 1, `[${label}] Horizontal overflow: ${metrics.docOverflow}px`);
  assert.ok(metrics.dlgWidth > 0 && metrics.dlgLeft >= -2 && metrics.dlgRight <= metrics.vw + 2,
    `[${label}] Dialog must fit viewport (${metrics.vw}px): ${JSON.stringify(metrics)}`);
  assert.equal(metrics.nameFits, true, `[${label}] #omni-voice-name must fit viewport`);
  assert.equal(metrics.cancelFits, true, `[${label}] Cancel button must fit viewport`);
  assert.equal(metrics.submitFits, true, `[${label}] Submit button must fit viewport`);
  for (const r of metrics.inputRects) {
    assert.ok(r.width > 60 && r.height > 10 && r.right <= metrics.vw + 2,
      `[${label}] File input ${r.emotion} must fit viewport: ${JSON.stringify(r)}`);
  }
}

async function run() {
  const wavs = cfg.wavFiles;

  await withBrowserSession(
    {
      chromeBin: cfg.chromeBin,
      viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
      reducedMotion: false,
      artifactDir: cfg.artifactDir || "",
      sessionLabel: "omni-preset-ui",
    },
    async (session) => {
      // ==================================================================
      // PART 1: Empty library / Settings entry (saved engine = vieneu,
      //         no project, no OmniVoice model installed)
      // ==================================================================
      await session.navigate(cfg.settingsBaseUrl);
      await waitForStudioReady(session, `!document.getElementById("reader-empty").hidden`, "empty library boots");
      await installFetchSpy(session);

      const bootCheck = await session.evalJs(`({
        headStyles: document.querySelectorAll("head style").length,
        bodyStyles: document.querySelectorAll("body style").length,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
        lang: document.documentElement.lang,
      })`);
      assert.equal(bootCheck.headStyles, 0, "Zero inline <style> in <head>");
      assert.equal(bootCheck.bodyStyles, 0, "Zero inline <style> in <body>");
      assert.ok(bootCheck.overflow <= 1, `No desktop overflow on boot: ${bootCheck.overflow}`);
      assert.ok(bootCheck.lang.toLowerCase().startsWith("vi"), `Expected default VI locale, got ${bootCheck.lang}`);

      // Open Settings, wait for hydration, edit an unsaved AI model draft, switch to Giọng đọc & FFmpeg
      await openSettings(session);
      await session.waitFor(
        `document.getElementById("settings-model")?.value === "initial-ai-model"`,
        { timeoutMs: 8000, label: "Settings initial values hydrated" },
      );
      await session.evalJs(`(() => {
        document.getElementById("settings-tab-ai").click();
        const modelEl = document.getElementById("settings-model");
        modelEl.value = "unsaved-ai-draft-omni-test";
        modelEl.dispatchEvent(new Event("input", { bubbles: true }));
        document.getElementById("settings-tab-tts").click();
      })()`);
      await session.waitFor(`!document.getElementById("settings-panel-tts").hidden`, {
        timeoutMs: 5000,
        label: "TTS settings tab opens",
      });

      // Hidden for VieNeu and Kokoro (both OmniVoice add block AND detail panel)
      const nonOmniHidden = await session.evalJs(`(() => {
        const eng = document.getElementById("settings-tts-engine");
        const vieneuHidden = Boolean(document.getElementById("settings-omni-voices-block")?.hidden)
          && Boolean(document.getElementById("settings-omni-voice-detail")?.hidden);
        eng.value = "kokoro";
        eng.dispatchEvent(new Event("change", { bubbles: true }));
        const kokoroHidden = Boolean(document.getElementById("settings-omni-voices-block")?.hidden)
          && Boolean(document.getElementById("settings-omni-voice-detail")?.hidden);
        return { vieneuHidden, kokoroHidden };
      })()`);
      assert.equal(nonOmniHidden.vieneuHidden, true, "OmniVoice controls & detail must be hidden for VieNeu");
      assert.equal(nonOmniHidden.kokoroHidden, true, "OmniVoice controls & detail must be hidden for Kokoro");

      // Switch draft engine to OmniVoice (do NOT save Settings!)
      await clearFetchSpy(session);
      await session.evalJs(`(() => {
        const eng = document.getElementById("settings-tts-engine");
        eng.value = "omnivoice";
        eng.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(
        `!document.getElementById("settings-omni-voices-block").hidden && !document.getElementById("settings-voice-library-count").hidden`,
        { timeoutMs: 8000, label: "Settings OmniVoice library block loads count" },
      );

      const settingsBefore = await session.evalJs(`({
        countText: document.getElementById("settings-voice-library-count").textContent.trim(),
        summaryText: document.getElementById("settings-voice-library-summary").textContent.trim(),
        btnText: document.getElementById("settings-omni-add-voice-btn").textContent.trim(),
        btnDisabled: Boolean(document.getElementById("settings-omni-add-voice-btn").disabled),
      })`);
      assert.equal(settingsBefore.countText, "0 giọng");
      assert.equal(settingsBefore.btnText, "Thêm giọng");
      assert.equal(settingsBefore.btnDisabled, false);

      let fetchLog = await readFetchSpy(session);
      assertNoForbiddenTraffic(fetchLog, "settings-switch-to-omni");
      assert.equal(
        fetchLog.filter((f) => f.method === "POST" && f.url.includes("/api/tts/omnivoice/voices")).length,
        0,
        "Switching engine to OmniVoice must NOT POST /api/tts/omnivoice/voices",
      );
      const getCalls = fetchLog.filter(
        (f) => f.method === "GET" && (f.url.includes("/api/tts/omnivoice/voices") || f.url.includes("/api/tts/voices")),
      );
      assert.ok(getCalls.length >= 1, "Expected read-only GET /api/tts/omnivoice/voices or /api/tts/voices");
      const directOmniBefore = await session.evalJs(`fetch("/api/tts/omnivoice/voices").then((r) => r.json())`);
      assert.deepEqual(directOmniBefore, { voices: [], count: 0 });

      // Open #omni-add-voice-dialog from Settings
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-add-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "OmniVoice add dialog opens from Settings",
      });

      // Verify dialog structure: neutral multiple+required, optional happy/sad/angry, NO transcript fields, VI labels
      const dialogShape = await session.evalJs(`(() => {
        const dlg = document.getElementById("omni-add-voice-dialog");
        const nameInput = document.getElementById("omni-voice-name");
        const textareas = dlg.querySelectorAll("textarea").length;
        const textInputs = Array.from(dlg.querySelectorAll('input[type="text"], input:not([type])')).map((i) => i.id || i.name);
        const fileInputs = Array.from(dlg.querySelectorAll('input[type="file"]')).map((i) => ({
          name: i.name,
          required: Boolean(i.required),
          multiple: Boolean(i.multiple),
          accept: i.getAttribute("accept") || "",
          label: document.querySelector('label[for="' + i.id + '"]')?.textContent?.trim() || "",
        }));
        return {
          mode: dlg.dataset.mode || "",
          focusedId: document.activeElement?.id || "",
          title: document.getElementById("omni-add-voice-title").textContent.trim(),
          desc: document.getElementById("omni-add-voice-desc").textContent.trim(),
          help: document.getElementById("omni-add-voice-help").textContent.trim(),
          nameLabel: document.querySelector('label[for="omni-voice-name"]')?.textContent?.trim() || "",
          nameRequired: Boolean(nameInput?.required),
          textareas,
          textInputs,
          fileInputs,
          cancelText: document.getElementById("omni-add-voice-cancel-btn").textContent.trim(),
          submitText: document.getElementById("omni-add-voice-submit-btn").textContent.trim(),
        };
      })()`);
      assert.equal(dialogShape.mode, "create");
      assert.equal(dialogShape.focusedId, "omni-voice-name", "Dialog should focus #omni-voice-name on open");
      assert.equal(dialogShape.title, "Thêm giọng OmniVoice");
      assert.equal(dialogShape.nameLabel, "Tên giọng đọc");
      assert.equal(dialogShape.nameRequired, true);
      assert.equal(dialogShape.textareas, 0, "New web form must NOT have transcript textareas");
      assert.deepEqual(dialogShape.textInputs, ["omni-voice-name"], "Only name text input allowed (no transcript fields)");
      assert.deepEqual(
        dialogShape.fileInputs.map((f) => [f.name, f.required, f.multiple, f.label]),
        [
          ["neutral", true, true, "Trung tính"],
          ["happy", false, false, "Vui"],
          ["sad", false, false, "Buồn"],
          ["angry", false, false, "Giận"],
        ],
      );
      assert.ok(
        dialogShape.desc.includes("Trung tính") && dialogShape.desc.includes("1–8") && dialogShape.desc.includes("tùy chọn"),
        `Create dialog desc should explain 1–8 primary Neutral & optional fallback: ${dialogShape.desc}`,
      );
      assert.equal(dialogShape.cancelText, "Hủy");
      assert.equal(dialogShape.submitText, "Thêm giọng");
      await verifyDialogFitsViewport(session, "desktop-1440-settings-dialog");

      // Cancel button test: browse one file + type name -> Cancel -> 0 POSTs & stale draft cleared
      await setVoiceName(session, "Huy Bo");
      await attachWavFiles(session, { neutral: wavs.namNeutral });
      await session.evalJs(`document.getElementById("omni-add-voice-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-add-voice-dialog").open`, {
        timeoutMs: 5000,
        label: "dialog closes on Cancel",
      });

      // Escape key test: reopen (verify cleared), type name -> press Escape -> 0 POSTs
      await session.evalJs(`document.getElementById("settings-omni-add-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog").open)`, {
        timeoutMs: 5000,
        label: "dialog reopens for Escape test",
      });
      const clearedOnReopen = await session.evalJs(`({
        nameVal: document.getElementById("omni-voice-name").value,
        neutralCount: document.getElementById("omni-voice-file-neutral").files.length,
      })`);
      assert.equal(clearedOnReopen.nameVal, "", "Cancelled name draft must be cleared on reopen");
      assert.equal(clearedOnReopen.neutralCount, 0, "Cancelled file draft must be cleared on reopen");

      await setVoiceName(session, "Esc Voice");
      await pressEscape(session);
      await session.waitFor(`!document.getElementById("omni-add-voice-dialog").open`, {
        timeoutMs: 5000,
        label: "dialog closes on Escape",
      });

      fetchLog = await readFetchSpy(session);
      assert.equal(
        fetchLog.filter((f) => f.method === "POST").length,
        0,
        `Cancel and Escape must emit 0 POSTs: ${JSON.stringify(fetchLog)}`,
      );

      // Reopen for client & server validation error tests
      await session.evalJs(`document.getElementById("settings-omni-add-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog").open)`, {
        timeoutMs: 5000,
        label: "dialog opens for validation tests",
      });

      // 1) Empty name validation -> client alert, 0 POSTs
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-add-voice-feedback").hidden`, {
        timeoutMs: 3000,
        label: "empty name alert shown",
      });
      const emptyNameMsg = await session.evalJs(`document.getElementById("omni-add-voice-feedback").textContent.trim()`);
      assert.ok(emptyNameMsg.length > 0, "Expected non-empty validation alert for empty name");

      // 2) No neutral file fails -> retains name & optional happy file, 0 POSTs
      await setVoiceName(session, "Nam");
      await selectSupportedLanguages(session, ["vi", "en"]);
      await attachWavFiles(session, { happy: wavs.namHappy });
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      const missingNeutralState = await session.evalJs(`({
        alertHidden: Boolean(document.getElementById("omni-add-voice-feedback").hidden),
        alertText: document.getElementById("omni-add-voice-feedback").textContent.trim(),
        nameVal: document.getElementById("omni-voice-name").value,
        neutralCount: document.getElementById("omni-voice-file-neutral").files.length,
        happyCount: document.getElementById("omni-voice-file-happy").files.length,
      })`);
      assert.equal(missingNeutralState.alertHidden, false);
      assert.ok(
        missingNeutralState.alertText.includes("Trung tính"),
        `Missing-neutral alert should mention Trung tính: ${missingNeutralState.alertText}`,
      );
      assert.equal(missingNeutralState.nameVal, "Nam", "Entered name must be retained after validation error");
      assert.equal(missingNeutralState.neutralCount, 0);
      assert.equal(missingNeutralState.happyCount, 1, "Selected happy file must be retained");

      fetchLog = await readFetchSpy(session);
      assert.equal(fetchLog.filter((f) => f.method === "POST").length, 0, "Client validation must not POST");

      // 2b) Selecting > 8 neutral files fails client-side -> retains name & files, 0 POSTs
      await attachWavFiles(session, {
        neutral: [
          wavs.namNeutral,
          wavs.namNeutral2,
          wavs.namNeutralReplace,
          wavs.namHappy,
          wavs.namSad,
          wavs.namAngry,
          wavs.binhNeutral,
          wavs.lanNeutral,
          wavs.lanHappy,
        ],
      });
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      const tooManyNeutralState = await session.evalJs(`({
        statusText: document.getElementById("omni-voice-file-status-neutral").textContent.trim(),
        statusInvalid: document.getElementById("omni-voice-file-status-neutral").classList.contains("is-invalid"),
        alertHidden: Boolean(document.getElementById("omni-add-voice-feedback").hidden),
        alertText: document.getElementById("omni-add-voice-feedback").textContent.trim(),
        nameVal: document.getElementById("omni-voice-name").value,
        neutralCount: document.getElementById("omni-voice-file-neutral").files.length,
        happyCount: document.getElementById("omni-voice-file-happy").files.length,
      })`);
      assert.equal(tooManyNeutralState.statusInvalid, true, "Neutral status must flag >8 files as invalid");
      assert.ok(
        tooManyNeutralState.statusText.includes("8") && tooManyNeutralState.statusText.includes("9"),
        `Neutral status should show max 8 and selected 9: ${tooManyNeutralState.statusText}`,
      );
      assert.equal(tooManyNeutralState.alertHidden, false);
      assert.ok(
        tooManyNeutralState.alertText.includes("8") && tooManyNeutralState.alertText.includes("9"),
        `Too-many-neutral alert should mention 8 and 9: ${tooManyNeutralState.alertText}`,
      );
      assert.equal(tooManyNeutralState.nameVal, "Nam", "Entered name must be retained after >8 neutral error");
      assert.equal(tooManyNeutralState.neutralCount, 9, "Selected neutral files must be retained after >8 error");
      assert.equal(tooManyNeutralState.happyCount, 1, "Selected happy file must be retained after >8 error");

      fetchLog = await readFetchSpy(session);
      assert.equal(fetchLog.filter((f) => f.method === "POST").length, 0, "Too-many-neutral client validation must not POST");

      // 3) Server-side invalid duration (< 1s WAV) on neutral -> returns 400, dialog stays open, name & files retained
      await clearFetchSpy(session);
      await attachWavFiles(session, { neutral: wavs.tooShort });
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(
        `!document.getElementById("omni-add-voice-feedback").hidden && !document.getElementById("omni-add-voice-submit-btn").disabled`,
        { timeoutMs: 8000, label: "server 400 validation error rendered" },
      );
      const shortWavErr = await session.evalJs(`({
        dialogOpen: Boolean(document.getElementById("omni-add-voice-dialog").open),
        alertText: document.getElementById("omni-add-voice-feedback").textContent.trim(),
        nameVal: document.getElementById("omni-voice-name").value,
        counts: ["neutral", "happy", "sad", "angry"].map((k) => document.querySelector('#omni-add-voice-dialog input[name="' + k + '"]').files.length),
      })`);
      assert.equal(shortWavErr.dialogOpen, true, "Dialog must stay open on server validation error");
      assert.ok(shortWavErr.alertText.length > 0, "Server validation error message must be shown");
      assert.equal(shortWavErr.nameVal, "Nam", "Entered name must be retained after server 400");
      assert.deepEqual(shortWavErr.counts, [1, 1, 0, 0], "Selected files must be retained after server 400");

      fetchLog = await readFetchSpy(session);
      const shortPosts = fetchLog.filter((f) => f.method === "POST" && f.url.includes("/api/tts/omnivoice/voices"));
      assert.equal(shortPosts.length, 1);
      assert.equal(shortPosts[0].status, 400);
      assert.equal(shortPosts[0].isFormData, true, "Upload must use multipart FormData");

      // A valid name/audio without any tags must be rejected locally, retaining files and name.
      await attachWavFiles(session, { neutral: wavs.namNeutral });
      await selectSupportedLanguages(session, []);
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      assert.equal((await readFetchSpy(session)).filter((f) => f.method === "POST").length, 0);
      assert.equal(await session.evalJs(`document.getElementById("omni-add-voice-feedback").hidden`), false);
      assert.equal(await session.evalJs(`document.getElementById("omni-voice-name").value`), "Nam");
      assert.equal(await session.evalJs(`document.getElementById("omni-voice-file-neutral").files.length`), 1);
      await selectSupportedLanguages(session, ["vi", "en"]);

      // 4) Select TWO neutral WAVs (multi-neutral) + optional happy (omitting sad/angry) -> double-click submit -> ONE 201 POST!
      await clearFetchSpy(session);
      await attachWavFiles(session, { neutral: [wavs.namNeutral, wavs.namNeutral2] });
      const multiStatusText = await session.evalJs(`document.getElementById("omni-voice-file-status-neutral").textContent.trim()`);
      assert.ok(multiStatusText.includes("2"), `Multi-neutral status should show 2 chosen files: ${multiStatusText}`);

      await session.evalJs(`(() => {
        const btn = document.getElementById("omni-add-voice-submit-btn");
        btn.click();
        btn.click();
      })()`);
      await session.waitFor(`!document.getElementById("omni-add-voice-dialog").open`, {
        timeoutMs: 10000,
        label: "OmniVoice add dialog closes after 201 create",
      });

      fetchLog = await readFetchSpy(session);
      assertNoForbiddenTraffic(fetchLog, "settings-create-nam");
      const namPosts = fetchLog.filter((f) => f.method === "POST" && f.url.includes("/api/tts/omnivoice/voices"));
      assert.equal(namPosts.length, 1, `Double-click submit must send exactly 1 POST: ${JSON.stringify(namPosts)}`);
      assert.equal(namPosts[0].status, 201, `Expected HTTP 201, got ${namPosts[0].status}`);
      assert.equal(namPosts[0].isFormData, true);
      assert.equal(namPosts[0].formKeys.filter((k) => k.startsWith("neutral:file:")).length, 2, `Expected 2 neutral parts: ${JSON.stringify(namPosts[0].formKeys)}`);
      assert.equal(namPosts[0].formKeys.filter((k) => k.startsWith("happy:file:")).length, 1);
      assert.equal(namPosts[0].formKeys.some((k) => k.startsWith("sad:") || k.startsWith("angry:")), false, "Omitted optional emotions must not be uploaded");
      assert.equal(namPosts[0].responseJson?.count, 1);
      assert.equal(namPosts[0].responseJson?.voice?.label, "Nam");
      assert.equal(namPosts[0].responseJson?.voice?.language, "vi");
      assertLanguagePart(namPosts[0].formKeys, ["vi", "en"]);
      assert.deepEqual(namPosts[0].responseJson?.voice?.supported_languages, ["vi", "en"]);
      const namVoiceId = namPosts[0].responseJson.voice.id;
      assert.ok(typeof namVoiceId === "string" && namVoiceId.length > 0, "201 response must include non-empty voice.id");
      const respStr = JSON.stringify(namPosts[0].responseJson);
      assert.equal(respStr.includes(":\\") || respStr.includes("omnivoice-voices"), false,
        `API response must never leak server paths: ${respStr}`);

      // Wait for global Settings OmniVoice detail panel to load Nam's sample counts!
      await session.waitFor(
        `!document.getElementById("settings-omni-voice-detail").hidden && !document.getElementById("settings-omni-edit-voice-btn").disabled && document.querySelector('#settings-omni-detail-samples [data-emotion="neutral"]')?.dataset?.count === "2"`,
        { timeoutMs: 8000, label: "Settings OmniVoice detail panel loads 2 neutral + 1 happy" },
      );

      const settingsAfterNam = await session.evalJs(`({
        countText: document.getElementById("settings-voice-library-count").textContent.trim(),
        feedbackText: document.getElementById("settings-omni-voices-feedback").textContent.trim(),
        engineVal: document.getElementById("settings-tts-engine").value,
        aiModelDraft: document.getElementById("settings-model").value,
        detailTitle: document.getElementById("settings-omni-detail-heading").textContent.trim(),
        samples: Object.fromEntries(
          Array.from(document.querySelectorAll("#settings-omni-detail-samples [data-emotion]")).map((el) => [el.dataset.emotion, Number(el.dataset.count)]),
        ),
      })`);
      assert.equal(settingsAfterNam.countText, "1 giọng", "Catalog count must increase by +1 once");
      assert.ok(settingsAfterNam.feedbackText.includes("Nam"), `Expected confirmation naming Nam: ${settingsAfterNam.feedbackText}`);
      assert.equal(settingsAfterNam.engineVal, "omnivoice", "Draft engine selection must stay omnivoice");
      assert.equal(settingsAfterNam.aiModelDraft, "unsaved-ai-draft-omni-test", "Unsaved AI draft must be preserved");
      assert.equal(settingsAfterNam.detailTitle, "Nam");
      assert.deepEqual(settingsAfterNam.samples, { neutral: 2, happy: 1, sad: 0, angry: 0 });

      // 5) Neutral-only creation ("Binh" with 1 neutral WAV, 0 optional emotions) -> 201, count=2
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-add-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog").open)`, {
        timeoutMs: 5000,
        label: "dialog opens for neutral-only Binh",
      });
      await setVoiceName(session, "Binh");
      await selectSupportedLanguages(session, ["vi"]);
      await attachWavFiles(session, { neutral: wavs.binhNeutral });
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(
        `!document.getElementById("omni-add-voice-dialog").open && document.getElementById("settings-voice-library-count").textContent.trim() === "2 giọng"`,
        { timeoutMs: 10000, label: "Neutral-only Binh created and count becomes 2" },
      );
      fetchLog = await readFetchSpy(session);
      const binhPosts = fetchLog.filter((f) => f.method === "POST" && f.url.includes("/api/tts/omnivoice/voices"));
      assert.equal(binhPosts.length, 1);
      assert.equal(binhPosts[0].status, 201);
      assert.equal(binhPosts[0].formKeys.filter((k) => k.startsWith("neutral:file:")).length, 1);
      assert.equal(binhPosts[0].formKeys.some((k) => /^(happy|sad|angry):/.test(k)), false, "Neutral-only create must only send name + neutral");
      await session.waitFor(
        `document.getElementById("settings-omni-detail-heading").textContent.trim() === "Binh" && document.querySelector('#settings-omni-detail-samples [data-emotion="neutral"]')?.dataset?.count === "1"`,
        { timeoutMs: 8000, label: "Binh detail loads with 1 neutral and 0 optionals" },
      );

      // Keyboard navigation in Settings voice list switches back to "Nam" and uses cached detail cleanly!
      await clearFetchSpy(session);
      await session.evalJs(`(() => {
        const list = document.getElementById("settings-voice-library-list");
        const active = list.querySelector('.settings-voice-item[aria-selected="true"]');
        active.focus();
        list.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true, cancelable: true }));
      })()`);
      await session.waitFor(
        `document.getElementById("settings-omni-detail-heading").textContent.trim() === "Nam"`,
        { timeoutMs: 5000, label: "Keyboard ArrowUp selects Nam and shows cached detail" },
      );
      fetchLog = await readFetchSpy(session);
      assert.equal(
        fetchLog.filter((f) => f.method === "GET" && f.url.includes(`/api/tts/omnivoice/voices/${encodeURIComponent(namVoiceId)}`)).length,
        0,
        "Cached Nam detail should not re-fetch on keyboard return",
      );

      // 6) Edit "Nam": verify existing counts & primary selector, no-op check, then rename -> "Nam Moi",
      //    promote secondary neutral (primary_neutral=2), remove happy, add sad -> ONE PATCH!
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-edit-voice-btn").click()`);
      await session.waitFor(
        `Boolean(document.getElementById("omni-add-voice-dialog").open) && document.getElementById("omni-add-voice-dialog").dataset.mode === "edit"`,
        { timeoutMs: 5000, label: "Edit dialog opens for Nam" },
      );
      const editInit = await session.evalJs(`({
        title: document.getElementById("omni-add-voice-title").textContent.trim(),
        existingNeutralText: document.getElementById("omni-voice-existing-neutral").textContent.trim(),
        nameVal: document.getElementById("omni-voice-name").value,
        neutralRequired: Boolean(document.getElementById("omni-voice-file-neutral").required),
        primaryHidden: Boolean(document.getElementById("omni-voice-primary-neutral-wrap").hidden),
        primaryOptions: Array.from(document.getElementById("omni-voice-primary-neutral").options).map((o) => o.value),
        happyRemoveHidden: Boolean(document.getElementById("omni-voice-remove-wrap-happy").hidden),
        sadRemoveHidden: Boolean(document.getElementById("omni-voice-remove-wrap-sad").hidden),
      })`);
      assert.equal(editInit.title, "Sửa giọng OmniVoice");
      assert.equal(
        editInit.existingNeutralText.includes("toàn bộ bộ"),
        false,
        `Awkward phrasing must be removed: ${editInit.existingNeutralText}`,
      );
      assert.ok(
        editInit.existingNeutralText.includes("1–8"),
        `Edit neutral hint should mention 1–8 max: ${editInit.existingNeutralText}`,
      );
      assert.equal(editInit.nameVal, "Nam");
      assert.deepEqual(await session.evalJs(`Array.from(document.querySelectorAll('#omni-supported-languages input:checked')).map((el) => el.value)`), ["vi", "en"]);
      assert.equal(editInit.neutralRequired, false, "Edit mode must NOT require re-uploading neutral");
      assert.equal(editInit.primaryHidden, false, "2 existing neutral clips must expose primary neutral selector");
      assert.deepEqual(editInit.primaryOptions, ["1", "2"]);
      assert.equal(editInit.happyRemoveHidden, false, "Existing happy clip must show remove checkbox");
      assert.equal(editInit.sadRemoveHidden, true, "Missing sad clip must hide remove checkbox");

      // Submit with no changes -> client alert, 0 PATCHes
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-add-voice-feedback").hidden`, {
        timeoutMs: 3000,
        label: "No-op edit shows client validation message",
      });
      assert.equal((await readFetchSpy(session)).filter((f) => f.method === "PATCH").length, 0);

      // Apply rename + primary_neutral=2 + remove happy + add sad
      await setVoiceName(session, "Nam Moi");
      await session.evalJs(`(() => {
        const prim = document.getElementById("omni-voice-primary-neutral");
        prim.value = "2";
        prim.dispatchEvent(new Event("change", { bubbles: true }));
        const rmHappy = document.getElementById("omni-voice-remove-happy");
        rmHappy.checked = true;
        rmHappy.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await attachWavFiles(session, { sad: wavs.namSad });
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(
        `!document.getElementById("omni-add-voice-dialog").open && document.getElementById("settings-omni-detail-heading").textContent.trim() === "Nam Moi"`,
        { timeoutMs: 10000, label: "PATCH updates Nam to Nam Moi and refreshes detail" },
      );

      fetchLog = await readFetchSpy(session);
      assertNoForbiddenTraffic(fetchLog, "settings-patch-nam-moi");
      const patchCalls1 = fetchLog.filter((f) => f.method === "PATCH" && f.url.includes(`/api/tts/omnivoice/voices/${encodeURIComponent(namVoiceId)}`));
      assert.equal(patchCalls1.length, 1);
      assert.equal(patchCalls1[0].status, 200);
      assert.ok(patchCalls1[0].formKeys.some((k) => k.startsWith("revision=")), "PATCH must send revision");
      assert.ok(patchCalls1[0].formKeys.includes("name=Nam Moi"));
      assert.ok(patchCalls1[0].formKeys.includes("primary_neutral=2"));
      assert.ok(patchCalls1[0].formKeys.includes("remove=happy"));
      assert.ok(patchCalls1[0].formKeys.some((k) => k.startsWith("sad:file:")));
      assert.equal(patchCalls1[0].formKeys.some((k) => k.startsWith("neutral:")), false, "Retaining neutrals must not re-upload neutral");

      const afterPatch1 = await session.evalJs(`({
        samples: Object.fromEntries(
          Array.from(document.querySelectorAll("#settings-omni-detail-samples [data-emotion]")).map((el) => [el.dataset.emotion, Number(el.dataset.count)]),
        ),
        listLabels: Array.from(document.querySelectorAll("#settings-voice-library-list .settings-voice-item-name")).map((el) => el.textContent.trim()),
      })`);
      assert.deepEqual(afterPatch1.samples, { neutral: 2, happy: 0, sad: 1, angry: 0 });
      assert.ok(afterPatch1.listLabels.includes("Nam Moi"));

      // Tags-only edit: remove the reference language from capability tags without changing ID/audio/name.
      await session.evalJs(`document.getElementById("settings-omni-edit-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog").open)`, { label: "Tags-only editor opens" });
      await selectSupportedLanguages(session, []);
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      assert.equal((await readFetchSpy(session)).filter((f) => f.method === "PATCH").length, 0);
      assert.equal(await session.evalJs(`document.getElementById("omni-add-voice-feedback").hidden`), false);
      await selectSupportedLanguages(session, ["en", "ja"]);
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-add-voice-dialog").open`, { label: "Tags-only edit saves" });
      const tagPatches = (await readFetchSpy(session)).filter((f) => f.method === "PATCH");
      assert.equal(tagPatches.length, 1);
      assert.equal(tagPatches[0].status, 200);
      assertLanguagePart(tagPatches[0].formKeys, ["en", "ja"]);
      assert.equal(tagPatches[0].formKeys.some((key) => key.includes(":file:") || key.startsWith("name=")), false);
      assert.equal(tagPatches[0].responseJson?.voice?.id, namVoiceId);
      assert.equal(tagPatches[0].responseJson?.voice?.language, "vi");
      assert.deepEqual(tagPatches[0].responseJson?.voice?.samples, afterPatch1.samples);
      const displayedTags = await session.evalJs(`({
        list: Array.from(document.querySelectorAll('#settings-voice-library-list .settings-voice-item[data-voice-id=' + CSS.escape(${JSON.stringify(namVoiceId)}) + '] [data-lang]')).map((el) => el.dataset.lang),
        detail: Array.from(document.querySelectorAll('#settings-omni-detail-lang [data-lang]')).map((el) => el.dataset.lang),
      })`);
      assert.deepEqual(displayedTags, { list: ["en", "ja"], detail: ["en", "ja"] }, "List/detail show declared capabilities after removing reference-language tag");

      // 7) Second Edit on "Nam Moi": replace whole neutral set with 1 new WAV (disables primary selector while file picked)
      await session.evalJs(`document.getElementById("settings-omni-edit-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog").open)`, {
        timeoutMs: 5000,
        label: "Edit dialog reopens for neutral replacement",
      });
      await attachWavFiles(session, { neutral: wavs.namNeutralReplace });
      const primaryDisabledWhenReplacing = await session.evalJs(`Boolean(document.getElementById("omni-voice-primary-neutral").disabled)`);
      assert.equal(primaryDisabledWhenReplacing, true, "Primary neutral select must disable when replacing neutral set");
      await renameInAnotherEditor(session, namVoiceId, "Nam Thu Hai");
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(`document.getElementById("omni-voice-name").value === "Nam Thu Hai" && !document.getElementById("omni-add-voice-feedback").hidden`, { label: "Conflicting edit shows the current saved name" });
      assert.equal(await session.evalJs(`document.getElementById("omni-voice-file-neutral").files.length`), 1);
      assert.equal((await readFetchSpy(session)).filter(f => f.method === "PATCH").at(-1).status, 409);
      await setVoiceName(session, "Nam Moi");
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(
        `!document.getElementById("omni-add-voice-dialog").open && document.querySelector('#settings-omni-detail-samples [data-emotion="neutral"]')?.dataset?.count === "1"`,
        { timeoutMs: 10000, label: "Neutral replacement PATCH updates count 2 -> 1" },
      );
      fetchLog = await readFetchSpy(session);
      const patchCalls2 = fetchLog.filter((f) => f.method === "PATCH");
      assert.equal(patchCalls2.length, 1);
      assert.equal(patchCalls2[0].status, 200);
      assert.equal(patchCalls2[0].formKeys.some((k) => k.startsWith("primary_neutral=")), false, "Must not send primary_neutral when uploading new neutral");

      // 8) Delete unused voice "Binh": Cancel + Escape emit 0 DELETEs, Confirm deletes cleanly (count 2 -> 1)
      await session.evalJs(`(() => {
        const rows = Array.from(document.querySelectorAll("#settings-voice-library-list .settings-voice-item"));
        const binhRow = rows.find((r) => r.textContent.includes("Binh"));
        binhRow.click();
      })()`);
      await session.waitFor(
        `document.getElementById("settings-omni-detail-heading").textContent.trim() === "Binh" && !document.getElementById("settings-omni-delete-voice-btn").disabled`,
        { timeoutMs: 5000, label: "Binh selected for delete flow" },
      );
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-delete-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-delete-voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "Delete confirmation dialog opens for Binh",
      });
      const delDialogCheck = await session.evalJs(`({
        targetName: document.getElementById("omni-delete-voice-name").textContent.trim(),
        focusedId: document.activeElement?.id || "",
      })`);
      assert.equal(delDialogCheck.targetName, "Binh", "Delete confirmation must clearly identify Binh");
      assert.equal(delDialogCheck.focusedId, "omni-delete-voice-cancel-btn", "Destructive dialog should focus Cancel by default");

      // Cancel -> 0 DELETEs
      await session.evalJs(`document.getElementById("omni-delete-voice-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-delete-voice-dialog").open`, { timeoutMs: 5000, label: "Delete dialog closes on Cancel" });

      // Escape -> 0 DELETEs
      await session.evalJs(`document.getElementById("settings-omni-delete-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-delete-voice-dialog").open)`, { timeoutMs: 5000, label: "Delete dialog reopens for Escape" });
      await pressEscape(session);
      await session.waitFor(`!document.getElementById("omni-delete-voice-dialog").open`, { timeoutMs: 5000, label: "Delete dialog closes on Escape" });
      assert.equal((await readFetchSpy(session)).filter((f) => f.method === "DELETE").length, 0);

      // Confirm delete with double-click guard -> exactly ONE DELETE -> count 2 -> 1
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-delete-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-delete-voice-dialog").open)`, { timeoutMs: 5000, label: "Delete dialog opens for Confirm" });
      await renameInAnotherEditor(session, binhPosts[0].responseJson.voice.id, "Binh Thu Hai");
      await session.evalJs(`document.getElementById("omni-delete-voice-confirm-btn").click()`);
      await session.waitFor(`document.getElementById("omni-delete-voice-name").textContent === "Binh Thu Hai" && !document.getElementById("omni-delete-voice-feedback").hidden`, { label: "Delete confirmation displays the concurrent rename" });
      assert.equal((await readFetchSpy(session)).filter(f => f.method === "DELETE").at(-1).status, 409);
      await clearFetchSpy(session);
      await session.evalJs(`(() => {
        const btn = document.getElementById("omni-delete-voice-confirm-btn");
        btn.click();
        btn.click();
      })()`);
      await session.waitFor(
        `!document.getElementById("omni-delete-voice-dialog").open && document.getElementById("settings-voice-library-count").textContent.trim() === "1 giọng"`,
        { timeoutMs: 10000, label: "Delete removes Binh and drops count to 1" },
      );
      fetchLog = await readFetchSpy(session);
      const delCalls = fetchLog.filter((f) => f.method === "DELETE" && f.url.includes("/api/tts/omnivoice/voices/"));
      assert.equal(delCalls.length, 1, `Double-click delete must emit exactly 1 DELETE: ${JSON.stringify(delCalls)}`);
      assert.equal(delCalls[0].status, 200);
      assert.ok(JSON.parse(delCalls[0].bodyText || "{}").revision, "DELETE must send JSON {revision}");
      assert.equal(
        await session.evalJs(`document.getElementById("settings-omni-detail-heading").textContent.trim()`),
        "Nam Moi",
        "After deleting Binh, remaining Nam Moi should be selected automatically",
      );

      // 9) Duplicate name (case-insensitive "nam moi") -> 409 conflict, count stays 1
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-add-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog").open)`, {
        timeoutMs: 5000,
        label: "dialog opens for duplicate check",
      });
      await setVoiceName(session, "nam moi");
      await selectSupportedLanguages(session, ["vi"]);
      await attachWavFiles(session, { neutral: wavs.namNeutral });
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(
        `!document.getElementById("omni-add-voice-feedback").hidden && !document.getElementById("omni-add-voice-submit-btn").disabled`,
        { timeoutMs: 8000, label: "409 duplicate error displayed" },
      );
      fetchLog = await readFetchSpy(session);
      const dupPosts = fetchLog.filter((f) => f.method === "POST" && f.url.includes("/api/tts/omnivoice/voices"));
      assert.equal(dupPosts.length, 1);
      assert.equal(dupPosts[0].status, 409, `Duplicate name must return HTTP 409, got ${dupPosts[0].status}`);
      const dupErrText = await session.evalJs(`document.getElementById("omni-add-voice-feedback").textContent.trim()`);
      assert.ok(dupErrText.length > 0, "Duplicate error alert must be non-empty");
      assert.equal(
        await session.evalJs(`document.getElementById("settings-voice-library-count").textContent.trim()`),
        "1 giọng",
        "Duplicate rejection must leave count at 1",
      );

      await session.evalJs(`document.getElementById("omni-add-voice-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-add-voice-dialog").open`, {
        timeoutMs: 5000,
        label: "close dialog after duplicate check",
      });
      await closeSettings(session);

      // ==================================================================
      // PART 2: Active OmniVoice Studio project (seeded legacy UUID voice
      //         with 4 emotion variants = 1 public voice, character:1
      //         assigned & locked=true) -> Role Chooser flow, reload,
      //         VI/EN native labels, and mobile 390/320 responsiveness
      // ==================================================================
      await session.navigate(cfg.studioBaseUrl);
      await waitForStudioReady(
        session,
        `document.querySelectorAll("#voice-list .voice-row").length >= 2`,
        "OmniVoice Studio project loads with voice list",
      );
      await installFetchSpy(session);

      // Verify sidebar OmniVoice add button is visible and initial catalog count is 1 (legacy speaker)
      const studioInitial = await session.evalJs(`({
        sidebarWrapHidden: Boolean(document.getElementById("sidebar-omni-add-voice-wrap")?.hidden),
        sidebarBtnText: document.getElementById("sidebar-omni-add-voice-btn")?.textContent?.trim() || "",
        heroAssigned: document.querySelector('#voice-list .voice-row[data-role="character:1"] .voice-assigned')?.textContent?.trim() || "",
      })`);
      assert.equal(studioInitial.sidebarWrapHidden, false, "Sidebar Add voice trigger should be visible for OmniVoice project");
      assert.equal(studioInitial.sidebarBtnText, "Thêm giọng");
      assert.ok(
        studioInitial.heroAssigned.includes(cfg.legacyVoiceLabel),
        `Expected initial character:1 assigned to legacy voice "${cfg.legacyVoiceLabel}", got: ${studioInitial.heroAssigned}`,
      );

      // Open Role Chooser (#voice-dialog) for character:1 (currently assigned to legacy voice & locked=true)
      await session.evalJs(`document.querySelector('#voice-list .voice-row[data-role="character:1"] button').click()`);
      await session.waitFor(`Boolean(document.getElementById("voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "Role chooser dialog opens for character:1",
      });

      const beforeRoleAdd = await session.evalJs(`(() => {
        const sel = document.getElementById("voice-dialog-select");
        const opts = Array.from(sel.querySelectorAll("option")).filter((o) => o.value).map((o) => ({ value: o.value, label: o.textContent.trim() }));
        return {
          omniRowHidden: Boolean(document.getElementById("voice-dialog-omni-row")?.hidden),
          omniBtnDisabled: Boolean(document.getElementById("voice-dialog-omni-add-voice-btn")?.disabled),
          omniBtnText: document.getElementById("voice-dialog-omni-add-voice-btn")?.textContent?.trim() || "",
          selectedValue: sel.value,
          voiceOptions: opts,
          lockChecked: Boolean(document.getElementById("voice-dialog-lock")?.checked),
        };
      })()`);
      assert.equal(beforeRoleAdd.omniRowHidden, false, "Role chooser must show OmniVoice add row");
      assert.equal(beforeRoleAdd.omniBtnDisabled, false);
      assert.equal(beforeRoleAdd.omniBtnText, "Thêm giọng");
      assert.equal(beforeRoleAdd.voiceOptions.length, 1, `Legacy base + 4 variants must count as 1 public voice: ${JSON.stringify(beforeRoleAdd.voiceOptions)}`);
      assert.equal(beforeRoleAdd.voiceOptions[0].value, cfg.legacyVoiceId);
      assert.equal(beforeRoleAdd.selectedValue, cfg.legacyVoiceId);
      assert.equal(beforeRoleAdd.lockChecked, true, "character:1 starts locked=true");

      // Click Thêm giọng from inside Role Chooser -> create neutral-only "Lan"
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("voice-dialog-omni-add-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "OmniVoice add dialog opens from role chooser",
      });
      await setVoiceName(session, "Lan");
      await selectSupportedLanguages(session, ["vi", "en", "ja"]);
      await attachWavFiles(session, { neutral: wavs.lanNeutral });
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-add-voice-dialog").open`, {
        timeoutMs: 10000,
        label: "OmniVoice add dialog closes after creating Lan",
      });

      // Wait for #voice-dialog-select to include and select newly created Lan!
      await session.waitFor(
        `(() => {
          const sel = document.getElementById("voice-dialog-select");
          const opts = Array.from(sel.querySelectorAll("option")).filter((o) => o.value);
          return opts.length === 2 && opts.some((o) => o.textContent.includes("Lan")) && sel.value !== ${JSON.stringify(cfg.legacyVoiceId)};
        })()`,
        { timeoutMs: 8000, label: "Role picker immediately lists and selects newly added Lan voice" },
      );

      fetchLog = await readFetchSpy(session);
      assertNoForbiddenTraffic(fetchLog, "role-dialog-create-lan");
      const lanPosts = fetchLog.filter((f) => f.method === "POST" && f.url.includes("/api/tts/omnivoice/voices"));
      assert.equal(lanPosts.length, 1);
      assert.equal(lanPosts[0].status, 201);
      assert.equal(lanPosts[0].responseJson?.count, 2, "Count must increment +1 once (1 -> 2)");
      assert.equal(lanPosts[0].responseJson?.voice?.label, "Lan");
      assert.equal(lanPosts[0].responseJson?.voice?.language, "vi");
      assertLanguagePart(lanPosts[0].formKeys, ["vi", "en", "ja"]);
      const lanVoiceId = lanPosts[0].responseJson.voice.id;
      assert.equal(
        fetchLog.filter((f) => f.url.includes("/voices/assign")).length,
        0,
        "Adding voice from role chooser must NEVER implicitly POST /voices/assign",
      );

      const afterRoleAdd = await session.evalJs(`(() => {
        const sel = document.getElementById("voice-dialog-select");
        const opts = Array.from(sel.querySelectorAll("option")).filter((o) => o.value).map((o) => ({ value: o.value, label: o.textContent.trim() }));
        return {
          voiceDialogOpen: Boolean(document.getElementById("voice-dialog").open),
          selectedValue: sel.value,
          voiceOptions: opts,
          lockChecked: Boolean(document.getElementById("voice-dialog-lock").checked),
          sidebarHeroText: document.querySelector('#voice-list .voice-row[data-role="character:1"] .voice-assigned')?.textContent?.trim() || "",
        };
      })()`);
      assert.equal(afterRoleAdd.voiceDialogOpen, true, "Originating role dialog must remain open");
      assert.equal(afterRoleAdd.voiceOptions.length, 2, "Catalog options must be exactly 2 (legacy + Lan)");
      assert.equal(afterRoleAdd.selectedValue, lanVoiceId, "Picker must immediately select newly added Lan voice");
      assert.equal(afterRoleAdd.lockChecked, true, "Lock state must remain unchanged (true)");
      assert.ok(
        afterRoleAdd.sidebarHeroText.includes(cfg.legacyVoiceLabel),
        `Persisted assigned voice must remain "${cfg.legacyVoiceLabel}" until explicit role save, got: ${afterRoleAdd.sidebarHeroText}`,
      );

      // Verify server still reports original assigned voice & lock=true BEFORE role save
      const serverVoicesBeforeSave = await session.evalJs(`(async () => {
        const res = await fetch("/api/projects/" + encodeURIComponent(${JSON.stringify(cfg.studioProjectId)}) + "/voices");
        return res.json();
      })()`);
      const heroRoleBeforeSave = serverVoicesBeforeSave.roles.find((r) => r.role === "character:1");
      assert.equal(heroRoleBeforeSave.voice_id, cfg.legacyVoiceId, "Server assigned voice must stay unchanged before role save");
      assert.equal(heroRoleBeforeSave.locked, true, "Server lock must stay true before role save");
      assert.equal(serverVoicesBeforeSave.catalog_count, 2, "Server catalog_count must be 2");

      // Cancel role dialog WITHOUT saving -> assignment remains unchanged!
      await session.evalJs(`document.getElementById("voice-dialog-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("voice-dialog").open`, {
        timeoutMs: 5000,
        label: "Role dialog closes on cancel without saving",
      });

      // Reload (F5) -> verify readiness, catalog count (2), and persistence across reload
      await session.reload();
      await waitForStudioReady(
        session,
        `document.querySelectorAll("#voice-list .voice-row").length >= 2`,
        "OmniVoice Studio reloads cleanly",
      );
      await installFetchSpy(session);

      const postReload = await session.evalJs(`(async () => {
        const [voicesRes, omniRes, statusRes] = await Promise.all([
          fetch("/api/projects/" + encodeURIComponent(${JSON.stringify(cfg.studioProjectId)}) + "/voices").then((r) => r.json()),
          fetch("/api/tts/omnivoice/voices").then((r) => r.json()),
          fetch("/api/status").then((r) => r.json()),
        ]);
        return { voicesRes, omniRes, statusRes };
      })()`);
      assert.equal(postReload.omniRes.count, 2, "GET /api/tts/omnivoice/voices must persist count=2 after reload");
      assert.deepEqual(postReload.omniRes.voices.find((v) => v.id === lanVoiceId)?.supported_languages, ["vi", "en", "ja"]);
      assert.equal(postReload.voicesRes.catalog_count, 2, "Project catalog_count must persist 2 after reload");
      assert.equal(postReload.voicesRes.tts_ready, true, "OmniVoice tts_ready must be true after reload");
      const ttsComp = postReload.statusRes.readiness.components.find((c) => c.key === "tts");
      assert.notEqual(ttsComp?.state, "missing", `Readiness TTS component should not be missing: ${JSON.stringify(ttsComp)}`);
      const heroAfterReload = postReload.voicesRes.roles.find((r) => r.role === "character:1");
      assert.equal(heroAfterReload.voice_id, cfg.legacyVoiceId, "Unconfirmed picker selection must not persist across reload");
      assert.equal(heroAfterReload.locked, true);

      // Now explicitly assign "Lan" to character:1 and click Save!
      await session.evalJs(`document.querySelector('#voice-list .voice-row[data-role="character:1"] button').click()`);
      await session.waitFor(`Boolean(document.getElementById("voice-dialog")?.open)`, {
        timeoutMs: 5000,
        label: "Role dialog reopens for explicit save",
      });
      await session.evalJs(`(() => {
        const sel = document.getElementById("voice-dialog-select");
        sel.value = ${JSON.stringify(lanVoiceId)};
        sel.dispatchEvent(new Event("change", { bubbles: true }));
        document.getElementById("voice-dialog-save-btn").click();
      })()`);
      await session.waitFor(
        `!document.getElementById("voice-dialog").open && document.querySelector('#voice-list .voice-row[data-role="character:1"] .voice-assigned')?.textContent?.includes("Lan")`,
        { timeoutMs: 8000, label: "Explicit role save persists Lan assignment" },
      );

      // ==================================================================
      // PART 2B: Protected delete (409 voice_in_use) & Rename cache sync
      //          back to Studio sidebar + role chooser + reload
      // ==================================================================
      await openSettings(session);
      await session.evalJs(`document.getElementById("settings-tab-tts").click()`);
      await session.waitFor(
        `!document.getElementById("settings-omni-voices-block").hidden && document.querySelectorAll("#settings-voice-library-list .settings-voice-item").length === 2`,
        { timeoutMs: 8000, label: "Settings TTS opens with 2 OmniVoice presets" },
      );
      await session.evalJs(`(() => {
        const rows = Array.from(document.querySelectorAll("#settings-voice-library-list .settings-voice-item"));
        const lanRow = rows.find((r) => r.dataset.voiceId === ${JSON.stringify(lanVoiceId)});
        lanRow.click();
      })()`);
      await session.waitFor(
        `document.getElementById("settings-omni-detail-heading").textContent.trim() === "Lan" && !document.getElementById("settings-omni-delete-voice-btn").disabled`,
        { timeoutMs: 8000, label: "Lan detail loaded in Settings" },
      );

      // Attempt to delete assigned voice "Lan" -> 409 voice_in_use, dialog stays open, count stays 2!
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-delete-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-delete-voice-dialog").open)`, {
        timeoutMs: 5000,
        label: "Delete dialog opens for in-use Lan",
      });
      await session.evalJs(`document.getElementById("omni-delete-voice-confirm-btn").click()`);
      await session.waitFor(
        `!document.getElementById("omni-delete-voice-feedback").hidden && !document.getElementById("omni-delete-voice-confirm-btn").disabled`,
        { timeoutMs: 8000, label: "409 voice_in_use error displayed in delete dialog" },
      );
      fetchLog = await readFetchSpy(session);
      const inUseDel = fetchLog.filter((f) => f.method === "DELETE" && f.url.includes(`/api/tts/omnivoice/voices/${encodeURIComponent(lanVoiceId)}`));
      assert.equal(inUseDel.length, 1);
      assert.equal(inUseDel[0].status, 409, `In-use voice delete must return 409, got ${inUseDel[0].status}`);
      assert.equal(inUseDel[0].responseJson?.code, "voice_in_use");
      assert.equal(await session.evalJs(`Boolean(document.getElementById("omni-delete-voice-dialog").open)`), true);
      assert.equal(await session.evalJs(`document.getElementById("settings-voice-library-count").textContent.trim()`), "2 giọng");
      await session.evalJs(`document.getElementById("omni-delete-voice-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-delete-voice-dialog").open`, { timeoutMs: 5000, label: "Close delete dialog after 409" });

      // Rename "Lan" -> "Lan Moi" (name-only edit, no file upload) -> sidebar & role picker update immediately!
      await clearFetchSpy(session);
      await session.evalJs(`document.getElementById("settings-omni-edit-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog").open)`, { timeoutMs: 5000, label: "Edit dialog opens for Lan" });
      await setVoiceName(session, "Lan Moi");
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(
        `!document.getElementById("omni-add-voice-dialog").open && document.getElementById("settings-omni-detail-heading").textContent.trim() === "Lan Moi"`,
        { timeoutMs: 8000, label: "Lan renamed to Lan Moi without re-uploading files" },
      );
      await closeSettings(session);
      await session.waitFor(
        `document.querySelector('#voice-list .voice-row[data-role="character:1"] .voice-assigned')?.textContent?.includes("Lan Moi")`,
        { timeoutMs: 8000, label: "Studio sidebar refreshes immediately to show renamed Lan Moi" },
      );

      // Reload (F5) -> renamed "Lan Moi" persists in Studio sidebar & Settings!
      await session.reload();
      await waitForStudioReady(
        session,
        `document.querySelector('#voice-list .voice-row[data-role="character:1"] .voice-assigned')?.textContent?.includes("Lan Moi")`,
        "Renamed Lan Moi persists across reload",
      );
      await installFetchSpy(session);

      // ==================================================================
      // PART 3: VI / EN native labels + retaining name & files on locale
      //         switch + server-localized EN 409 error
      // ==================================================================
      await openSettings(session);
      await session.evalJs(`(() => {
        const sel = document.getElementById("ui-language-select");
        sel.value = "en";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
        document.getElementById("settings-tab-tts").click();
      })()`);
      await session.waitFor(
        `document.documentElement.lang.toLowerCase().startsWith("en") && !document.getElementById("settings-omni-voices-block").hidden && !document.getElementById("settings-voice-library-count").hidden && !document.getElementById("settings-omni-voice-detail").hidden && !document.getElementById("settings-omni-edit-voice-btn").disabled`,
        { timeoutMs: 8000, label: "Settings switches to EN with OmniVoice detail and count loaded" },
      );

      const enSettingsLabels = await session.evalJs(`({
        heading: document.querySelector("#settings-voice-library-heading").textContent.trim(),
        summary: document.getElementById("settings-voice-library-summary").textContent.trim(),
        count: document.getElementById("settings-voice-library-count").textContent.trim(),
        btn: document.getElementById("settings-omni-add-voice-btn").textContent.trim(),
        editBtn: document.getElementById("settings-omni-edit-voice-btn").textContent.trim(),
        deleteBtn: document.getElementById("settings-omni-delete-voice-btn").textContent.trim(),
        detailNote: document.getElementById("settings-omni-detail-note").textContent.trim(),
      })`);
      assert.equal(enSettingsLabels.btn, "Add voice");
      assert.equal(enSettingsLabels.editBtn, "Edit voice");
      assert.equal(enSettingsLabels.deleteBtn, "Delete voice");
      for (const [k, v] of Object.entries(enSettingsLabels)) {
        assert.ok(v.length > 0, `EN Settings label ${k} must be non-empty`);
        assert.equal(hasViDiacritics(v), false, `EN Settings label ${k} must have no Vietnamese diacritics: ${v}`);
      }

      // Open Add Voice dialog in EN and verify native EN labels
      await session.evalJs(`document.getElementById("settings-omni-add-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog").open)`, {
        timeoutMs: 5000,
        label: "OmniVoice dialog opens in EN",
      });
      const enDialogLabels = await session.evalJs(`({
        title: document.getElementById("omni-add-voice-title").textContent.trim(),
        desc: document.getElementById("omni-add-voice-desc").textContent.trim(),
        help: document.getElementById("omni-add-voice-help").textContent.trim(),
        nameLabel: document.querySelector('label[for="omni-voice-name"]').textContent.trim(),
        neutral: document.querySelector('label[for="omni-voice-file-neutral"]').textContent.trim(),
        happy: document.querySelector('label[for="omni-voice-file-happy"]').textContent.trim(),
        sad: document.querySelector('label[for="omni-voice-file-sad"]').textContent.trim(),
        angry: document.querySelector('label[for="omni-voice-file-angry"]').textContent.trim(),
        cancel: document.getElementById("omni-add-voice-cancel-btn").textContent.trim(),
        submit: document.getElementById("omni-add-voice-submit-btn").textContent.trim(),
      })`);
      assert.equal(enDialogLabels.neutral, "Neutral");
      assert.equal(enDialogLabels.happy, "Happy");
      assert.equal(enDialogLabels.sad, "Sad");
      assert.equal(enDialogLabels.angry, "Angry");
      assert.equal(enDialogLabels.submit, "Add voice");
      assert.ok(enDialogLabels.desc.includes("1–8"), `EN create desc should mention 1–8: ${enDialogLabels.desc}`);
      for (const [k, v] of Object.entries(enDialogLabels)) {
        assert.ok(v.length > 0, `EN dialog label ${k} must be non-empty`);
        assert.equal(hasViDiacritics(v), false, `EN dialog label ${k} must have no Vietnamese diacritics: ${v}`);
      }

      // Trigger server-localized EN 409 error (duplicate "Lan Moi") and verify name + files retained
      await setVoiceName(session, "Lan Moi");
      await selectSupportedLanguages(session, ["vi", "en", "ja"]);
      await attachWavFiles(session, { neutral: wavs.lanNeutral, happy: wavs.lanHappy });
      await session.evalJs(`document.getElementById("omni-add-voice-submit-btn").click()`);
      await session.waitFor(
        `!document.getElementById("omni-add-voice-feedback").hidden && !document.getElementById("omni-add-voice-submit-btn").disabled`,
        { timeoutMs: 8000, label: "EN 409 duplicate error renders" },
      );
      const enDupText = await session.evalJs(`document.getElementById("omni-add-voice-feedback").textContent.trim()`);
      assert.ok(enDupText.length > 0 && !hasViDiacritics(enDupText), `Expected English 409 error, got: ${enDupText}`);

      // Switch locale EN -> VI while dialog is open: native labels update back to VI, name & files retained!
      await session.evalJs(`(() => {
        const sel = document.getElementById("ui-language-select");
        sel.value = "vi";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(`document.documentElement.lang.toLowerCase().startsWith("vi")`, {
        timeoutMs: 5000,
        label: "Locale switches back to VI while dialog stays open",
      });
      const viRetained = await session.evalJs(`({
        open: Boolean(document.getElementById("omni-add-voice-dialog").open),
        title: document.getElementById("omni-add-voice-title").textContent.trim(),
        neutral: document.querySelector('label[for="omni-voice-file-neutral"]').textContent.trim(),
        happy: document.querySelector('label[for="omni-voice-file-happy"]').textContent.trim(),
        sad: document.querySelector('label[for="omni-voice-file-sad"]').textContent.trim(),
        angry: document.querySelector('label[for="omni-voice-file-angry"]').textContent.trim(),
        nameVal: document.getElementById("omni-voice-name").value,
        fileCounts: ["neutral", "happy", "sad", "angry"].map((k) => document.querySelector('#omni-add-voice-dialog input[name="' + k + '"]').files.length),
      })`);
      assert.equal(viRetained.open, true);
      assert.equal(viRetained.title, "Thêm giọng OmniVoice");
      assert.deepEqual([viRetained.neutral, viRetained.happy, viRetained.sad, viRetained.angry], ["Trung tính", "Vui", "Buồn", "Giận"]);
      assert.equal(viRetained.nameVal, "Lan Moi", "Name must be retained across locale switch while dialog is open");
      assert.deepEqual(viRetained.fileCounts, [1, 1, 0, 0], "Selected files must be retained across locale switch");
      assert.deepEqual(await session.evalJs(`Array.from(document.querySelectorAll('#omni-supported-languages input:checked')).map((el) => el.value)`), ["vi", "en", "ja"]);

      await session.evalJs(`document.getElementById("omni-add-voice-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-add-voice-dialog").open`, {
        timeoutMs: 5000,
        label: "Close dialog after i18n check",
      });
      await closeSettings(session);

      // ==================================================================
      // PART 4: Mobile 390x844 and Compact Mobile 320x844 responsive checks
      // ==================================================================
      for (const vp of [
        { width: 390, height: 844, mobile: true, label: "mobile-390" },
        { width: 320, height: 844, mobile: true, label: "mobile-320" },
      ]) {
        await session.setViewport({ width: vp.width, height: vp.height, deviceScaleFactor: 1, mobile: vp.mobile });
        await new Promise((r) => setTimeout(r, 120));

        // Open Settings on mobile -> TTS tab -> open #omni-add-voice-dialog -> verify 0px overflow & fit
        await openSettings(session, { mobile: true });
        await session.evalJs(`document.getElementById("settings-tab-tts").click()`);
        await session.waitFor(`!document.getElementById("settings-omni-voices-block").hidden`, {
          timeoutMs: 5000,
          label: `${vp.label} settings OmniVoice block visible`,
        });
        const settingsOverflow = await session.evalJs(`document.documentElement.scrollWidth - window.innerWidth`);
        assert.ok(settingsOverflow <= 1, `[${vp.label}] Settings horizontal overflow: ${settingsOverflow}px`);

        await session.evalJs(`document.getElementById("settings-omni-add-voice-btn").click()`);
        await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog").open)`, {
          timeoutMs: 5000,
          label: `${vp.label} OmniVoice dialog opens`,
        });
        await verifyDialogFitsViewport(session, `${vp.label}-omni-dialog`);
        await session.evalJs(`document.getElementById("omni-add-voice-cancel-btn").click()`);
        await session.waitFor(`!document.getElementById("omni-add-voice-dialog").open`, {
          timeoutMs: 5000,
          label: `${vp.label} OmniVoice dialog closes`,
        });

        await session.evalJs(`document.getElementById("settings-omni-delete-voice-btn").click()`);
        await session.waitFor(`Boolean(document.getElementById("omni-delete-voice-dialog").open)`, {
          timeoutMs: 5000,
          label: `${vp.label} Delete dialog opens`,
        });
        const delMetrics = await session.evalJs(`(() => {
          const dlg = document.getElementById("omni-delete-voice-dialog");
          const r = dlg.getBoundingClientRect();
          const cancelR = document.getElementById("omni-delete-voice-cancel-btn").getBoundingClientRect();
          const confirmR = document.getElementById("omni-delete-voice-confirm-btn").getBoundingClientRect();
          return {
            overflow: document.documentElement.scrollWidth - window.innerWidth,
            vw: window.innerWidth,
            dlgFits: r.width > 0 && r.left >= -2 && r.right <= window.innerWidth + 2,
            cancelFits: cancelR.width > 30 && cancelR.right <= window.innerWidth + 2,
            confirmFits: confirmR.width > 40 && confirmR.right <= window.innerWidth + 2,
          };
        })()`);
        assert.ok(delMetrics.overflow <= 1, `[${vp.label}] Delete dialog horizontal overflow: ${delMetrics.overflow}px`);
        assert.equal(delMetrics.dlgFits, true, `[${vp.label}] Delete dialog must fit viewport`);
        assert.equal(delMetrics.cancelFits, true, `[${vp.label}] Delete cancel button must fit viewport`);
        assert.equal(delMetrics.confirmFits, true, `[${vp.label}] Delete confirm button must fit viewport`);
        await session.evalJs(`document.getElementById("omni-delete-voice-cancel-btn").click()`);
        await session.waitFor(`!document.getElementById("omni-delete-voice-dialog").open`, {
          timeoutMs: 5000,
          label: `${vp.label} Delete dialog closes`,
        });
        await closeSettings(session);
      }

      // Strict error/CSP check: allow ONLY the intentional negative HTTP 400/409 tests on /api/tts/omnivoice/voices*.
      const allErrors = session.getErrors();
      const intentionalHttpLogRe =
        /^LOG\[error\]: Failed to load resource: the server responded with a status of (400 \(Bad Request\)|409 \(Conflict\)) \(http:\/\/127\.0\.0\.1:\d+\/api\/tts\/omnivoice\/voices(?:\/[^)]+)?\)$/;
      const unexpectedErrors = allErrors.filter((entry) => !intentionalHttpLogRe.test(entry));
      assert.deepEqual(
        unexpectedErrors,
        [],
        `Unexpected console/CSP/runtime errors (omni-preset-ui-complete): ${unexpectedErrors.join(" | ")}`,
      );
      console.log("OMNI_PRESET_UI_E2E_OK");
    },
  );
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
