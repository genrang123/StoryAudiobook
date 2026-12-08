// Real Chromium/Edge CDP E2E regression suite for dedicated Settings (#settings-page)
// voice library preload, 3-engine browsing, explicit user-initiated preview,
// read-only "Kiểm tra bộ đọc", Add Voice format alignment, VI/EN relabeling,
// Studio project player preservation, offline/empty states, and 320px/1440px responsive layout.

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

async function installNetworkSpy(session) {
  await session.evalJs(`(() => {
    if (window.__voicePreloadSpyInstalled) {
      window.__voiceFetchLog = [];
      window.__voiceFailNextEngine = null;
      return true;
    }
    const origFetch = window.fetch;
    window.__voiceFetchLog = [];
    window.__voiceFailNextEngine = null;
    window.__voicePreloadSpyInstalled = true;
    window.fetch = async function(input, init) {
      const url = typeof input === "string" ? input : (input && input.url ? String(input.url) : String(input));
      const method = String((init && init.method) || (input && typeof input === "object" && input.method) || "GET").toUpperCase();
      const entry = { method, url, status: null, body: null };
      if (init && typeof init.body === "string") {
        entry.body = init.body;
      }
      window.__voiceFetchLog.push(entry);

      if (
        method === "GET" &&
        window.__voiceFailNextEngine &&
        url.includes("/api/tts/voices?engine=" + encodeURIComponent(window.__voiceFailNextEngine))
      ) {
        window.__voiceFailNextEngine = null;
        entry.status = 503;
        return new Response(JSON.stringify({ error: "Simulated offline catalog failure", code: "offline" }), {
          status: 503,
          headers: { "Content-Type": "application/json" },
        });
      }

      const resp = await origFetch.apply(this, arguments);
      entry.status = resp.status;
      return resp;
    };
    return true;
  })()`);
}

async function clearFetchLog(session) {
  await session.evalJs(`window.__voiceFetchLog = []; true`);
}

async function readFetchLog(session) {
  return session.evalJs(`Array.isArray(window.__voiceFetchLog) ? window.__voiceFetchLog.slice() : []`);
}

function assertNoSpeculativeOrForbiddenRequests(fetchLog, label, { allowPreview = false } = {}) {
  const forbidden = fetchLog.filter((item) => {
    if (/\/api\/settings\/probe\/tts/i.test(item.url)) return true;
    if (/\/api\/settings$/i.test(item.url) && item.method === "POST") return true;
    if (/\/api\/tts\/omnivoice\/voices(?:\?|$)/i.test(item.url) && item.method === "GET") return true;
    if (!allowPreview && /\/api\/tts\/voices\/preview/i.test(item.url)) return true;
    if (/\/api\/tts\/install/i.test(item.url) && item.method === "POST") return true;
    return false;
  });
  assert.deepEqual(
    forbidden,
    [],
    `[${label}] Unexpected forbidden/speculative requests: ${JSON.stringify(forbidden)}`,
  );
}

async function openSettingsTtsTab(session) {
  const isOpen = await session.evalJs(`Boolean(document.getElementById("settings-page") && !document.getElementById("settings-page").hidden)`);
  if (!isOpen) {
    await session.evalJs(`document.getElementById("open-setup-btn").click()`);
    await session.waitFor(
      `Boolean(document.getElementById("settings-page") && !document.getElementById("settings-page").hidden)`,
      { timeoutMs: 8000, label: "#settings-page opens" },
    );
  }
  await session.evalJs(`document.getElementById("settings-tab-tts").click()`);
  await session.waitFor(
    `!document.getElementById("settings-panel-tts").hidden`,
    { timeoutMs: 5000, label: "TTS settings tab visible" },
  );
}

async function assertSingleVisibleVoiceCount(session, expectedText, label) {
  const header = await session.evalJs(`(() => {
    const head = document.querySelector(".settings-voice-library-head");
    const badges = Array.from(head.querySelectorAll(".field-badge"))
      .filter((badge) => badge.getClientRects().length > 0)
      .map((badge) => badge.innerText.trim());
    return { badges, text: head.innerText };
  })()`);
  assert.deepEqual(header.badges, [expectedText], `[${label}] Expected one visible voice count badge`);
  assert.equal(header.text.split(expectedText).length, 2, `[${label}] The count should appear once in the header`);
}

async function assertResponsiveFits(session, viewport, label) {
  await session.setViewport({ width: viewport.width, height: viewport.height });
  await session.waitFor(`window.innerWidth === ${viewport.width}`, {
    timeoutMs: 3000,
    label: `viewport ${label}`,
  });
  const metrics = await session.evalJs(`(() => {
    const docOverflow = document.documentElement.scrollWidth - window.innerWidth;
    const block = document.getElementById("settings-voice-library-block");
    const list = document.getElementById("settings-voice-library-list");
    const previewBtn = document.getElementById("settings-voice-preview-btn");
    const addBtn = document.getElementById("settings-omni-add-voice-btn");
    const detailPanel = document.getElementById("settings-omni-voice-detail");
    const editBtn = document.getElementById("settings-omni-edit-voice-btn");
    const deleteBtn = document.getElementById("settings-omni-delete-voice-btn");
    const rectInfo = (el) => {
      if (!el || el.hidden || el.closest("[hidden]")) return null;
      const r = el.getBoundingClientRect();
      return { left: Math.round(r.left), right: Math.round(r.right), width: Math.round(r.width), height: Math.round(r.height) };
    };
    return {
      innerWidth: window.innerWidth,
      docOverflow,
      block: rectInfo(block),
      list: rectInfo(list),
      previewBtn: rectInfo(previewBtn),
      addBtn: rectInfo(addBtn),
      detailPanel: rectInfo(detailPanel),
      editBtn: rectInfo(editBtn),
      deleteBtn: rectInfo(deleteBtn),
    };
  })()`);
  assert.ok(
    metrics.docOverflow <= 1,
    `[${label}] Horizontal overflow detected: ${JSON.stringify(metrics)}`,
  );
  assert.ok(metrics.block && metrics.block.right <= metrics.innerWidth + 1, `[${label}] Voice library block clipped: ${JSON.stringify(metrics)}`);
  assert.ok(metrics.previewBtn && metrics.previewBtn.right <= metrics.innerWidth + 1, `[${label}] Preview button clipped: ${JSON.stringify(metrics)}`);
  if (metrics.addBtn) {
    assert.ok(metrics.addBtn.right <= metrics.innerWidth + 1, `[${label}] Add button clipped: ${JSON.stringify(metrics)}`);
  }
  if (metrics.detailPanel) {
    assert.ok(metrics.detailPanel.right <= metrics.innerWidth + 1, `[${label}] OmniVoice detail panel clipped: ${JSON.stringify(metrics)}`);
  }
  if (metrics.editBtn) {
    assert.ok(metrics.editBtn.right <= metrics.innerWidth + 1, `[${label}] Edit button clipped: ${JSON.stringify(metrics)}`);
  }
  if (metrics.deleteBtn) {
    assert.ok(metrics.deleteBtn.right <= metrics.innerWidth + 1, `[${label}] Delete button clipped: ${JSON.stringify(metrics)}`);
  }
}

async function main() {
  const unexpectedErrors = [];

  // ======================================================================
  // PART A: No-project Studio boot preload, 3 engines (36 VieNeu, 3 Kokoro,
  //         1 OmniVoice), keyboard nav, read-only check, explicit preview,
  //         duplicate-click guard, VI/EN preservation, offline retry, 320px
  // ======================================================================
  await withBrowserSession(
    { chromeBin: cfg.chromeBin, viewport: { width: 1440, height: 900 } },
    async (session) => {
      // Install early spy via Page.addScriptToEvaluateOnNewDocument so we capture boot preload GETs!
      await session.send("Page.addScriptToEvaluateOnNewDocument", {
        source: `(() => {
          const origFetch = window.fetch;
          window.__bootFetchLog = [];
          window.fetch = async function(input, init) {
            const url = typeof input === "string" ? input : (input && input.url ? String(input.url) : String(input));
            const method = String((init && init.method) || (input && typeof input === "object" && input.method) || "GET").toUpperCase();
            const entry = { method, url, status: null };
            window.__bootFetchLog.push(entry);
            const resp = await origFetch.apply(this, arguments);
            entry.status = resp.status;
            return resp;
          };
        })();`,
      });

      await session.navigate(cfg.serverAUrl);
      await waitForStudioReady(
        session,
        `Array.isArray(window.__bootFetchLog) && window.__bootFetchLog.some((f) => f.method === "GET" && f.url.includes("/api/tts/voices") && f.status === 200)`,
        "Initial Studio boot (no project) preloads saved active engine voice catalog",
      );

      // Verify zero speculative previews, zero saves, zero legacy probes, zero <audio> in Settings
      const bootLog = await session.evalJs(`window.__bootFetchLog.slice()`);
      assertNoSpeculativeOrForbiddenRequests(bootLog, "initial-studio-boot-no-project");
      const bootVoiceGets = bootLog.filter((f) => f.method === "GET" && f.url.includes("/api/tts/voices"));
      assert.equal(bootVoiceGets.length, 1, `Expected exactly 1 preloaded GET /api/tts/voices on boot: ${JSON.stringify(bootVoiceGets)}`);

      const initialAudioCount = await session.evalJs(
        `document.querySelectorAll("#settings-voice-library-block audio").length`,
      );
      assert.equal(initialAudioCount, 0, "Must have ZERO speculative <audio> elements before clicking Preview");

      // Install controllable fetch spy for interactive steps
      await installNetworkSpy(session);
      await clearFetchLog(session);

      // Open #settings-page -> Giọng đọc & FFmpeg
      await openSettingsTtsTab(session);
      await session.waitFor(
        `document.querySelectorAll("#settings-voice-library-list .settings-voice-item").length === ${cfg.expectedVieNeuCount}`,
        { timeoutMs: 6000, label: "Preloaded 36 VieNeu voices render immediately" },
      );

      // Opening Settings for the already-preloaded active engine must NOT duplicate GET /api/tts/voices!
      let fetchLog = await readFetchLog(session);
      assertNoSpeculativeOrForbiddenRequests(fetchLog, "open-settings-preloaded-vieneu");
      const extraVieNeuGets = fetchLog.filter((f) => f.method === "GET" && f.url.includes("/api/tts/voices"));
      assert.equal(
        extraVieNeuGets.length,
        0,
        `Expected warm cache hit with 0 extra GET /api/tts/voices on opening Settings: ${JSON.stringify(extraVieNeuGets)}`,
      );

      await assertSingleVisibleVoiceCount(session, `${cfg.expectedVieNeuCount} giọng`, "vieneu-36-count");

      // Verify compact scrollable list handles 36 rows & keyboard navigation reaches row + Preview button
      const listState = await session.evalJs(`(() => {
        const list = document.getElementById("settings-voice-library-list");
        const rows = Array.from(list.querySelectorAll(".settings-voice-item"));
        const first = rows[0];
        first.focus();
        list.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
        const selectedAfterDown = list.querySelector('.settings-voice-item[aria-selected="true"]');
        const previewBtn = document.getElementById("settings-voice-preview-btn");
        return {
          rowCount: rows.length,
          clientHeight: list.clientHeight,
          scrollHeight: list.scrollHeight,
          selectedId: selectedAfterDown ? selectedAfterDown.dataset.voiceId : "",
          secondRowId: rows[1] ? rows[1].dataset.voiceId : "",
          activeFocusedId: document.activeElement?.dataset?.voiceId || "",
          previewText: previewBtn ? previewBtn.textContent.trim() : "",
          previewDisabled: Boolean(previewBtn && previewBtn.disabled),
          audioTags: document.querySelectorAll("#settings-voice-library-block audio").length,
        };
      })()`);
      assert.equal(listState.rowCount, cfg.expectedVieNeuCount);
      assert.ok(listState.scrollHeight > listState.clientHeight, "36-row voice list should scroll inside compact container");
      assert.equal(listState.selectedId, listState.secondRowId, "ArrowDown should move selection to second voice");
      assert.equal(listState.activeFocusedId, listState.secondRowId, "ArrowDown should move keyboard focus to second voice");
      assert.equal(listState.previewText, "Nghe thử");
      assert.equal(listState.previewDisabled, false);
      assert.equal(listState.audioTags, 0, "Browsing voice rows must create 0 <audio> tags");

      // Test Read-only "Kiểm tra bộ đọc" (#settings-probe-tts-btn) -> NO POST /api/settings/probe/tts!
      await clearFetchLog(session);
      await session.evalJs(`document.getElementById("settings-probe-tts-btn").click()`);
      await session.waitFor(
        `!document.getElementById("settings-probe-tts-result").hidden && document.getElementById("settings-probe-tts-result").textContent.includes("${cfg.expectedVieNeuCount}")`,
        { timeoutMs: 6000, label: "Read-only TTS check reports voice count metadata" },
      );
      fetchLog = await readFetchLog(session);
      assertNoSpeculativeOrForbiddenRequests(fetchLog, "read-only-check-tts-btn");

      // Switch draft engine -> Kokoro (3 voices), then OmniVoice (1 voice, single visible count + Add button), then back to VieNeu (cached!)
      await clearFetchLog(session);
      await session.evalJs(`(() => {
        const eng = document.getElementById("settings-tts-engine");
        eng.value = "kokoro";
        eng.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(
        `document.querySelectorAll("#settings-voice-library-list .settings-voice-item").length === ${cfg.expectedKokoroCount}`,
        { timeoutMs: 6000, label: "Kokoro 3 voices populate on draft engine change" },
      );
      await assertSingleVisibleVoiceCount(session, `${cfg.expectedKokoroCount} giọng`, "kokoro-count");
      fetchLog = await readFetchLog(session);
      assertNoSpeculativeOrForbiddenRequests(fetchLog, "switch-draft-kokoro");
      assert.equal(
        fetchLog.filter((f) => f.method === "GET" && f.url.includes("/api/tts/voices?engine=kokoro")).length,
        1,
        "Switching to Kokoro should perform exactly 1 GET /api/tts/voices?engine=kokoro",
      );

      // Switch draft engine -> OmniVoice
      await clearFetchLog(session);
      await session.evalJs(`(() => {
        const eng = document.getElementById("settings-tts-engine");
        eng.value = "omnivoice";
        eng.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(
        `document.querySelectorAll("#settings-voice-library-list .settings-voice-item").length === 1 && !document.getElementById("settings-omni-voices-block").hidden && !document.getElementById("settings-omni-voice-detail").hidden && !document.getElementById("settings-omni-edit-voice-btn").disabled`,
        { timeoutMs: 6000, label: "OmniVoice library populates with single count, detail panel, and contextual actions" },
      );
      await assertSingleVisibleVoiceCount(session, "1 giọng", "omnivoice-single-count");
      fetchLog = await readFetchLog(session);
      assertNoSpeculativeOrForbiddenRequests(fetchLog, "switch-draft-omnivoice");
      assert.equal(
        fetchLog.filter((f) => f.method === "GET" && f.url.includes("/api/tts/voices?engine=omnivoice")).length,
        1,
        "Switching to OmniVoice should use common GET /api/tts/voices?engine=omnivoice",
      );

      // Verify OmniVoice Add Voice dialog file pickers & help copy align with WAV/MP3/M4A/FLAC/OGG, 1-20s
      await session.evalJs(`document.getElementById("settings-omni-add-voice-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("omni-add-voice-dialog")?.open)`, {
        timeoutMs: 4000,
        label: "Add Voice dialog opens",
      });
      const addDialogInfo = await session.evalJs(`(() => {
        const dlg = document.getElementById("omni-add-voice-dialog");
        const accepts = Array.from(dlg.querySelectorAll('input[type="file"]')).map((i) => i.getAttribute("accept") || "");
        const desc = document.getElementById("omni-add-voice-desc")?.textContent?.trim() || "";
        const help = document.getElementById("omni-add-voice-help")?.textContent?.trim() || "";
        return { accepts, desc, help };
      })()`);
      assert.equal(addDialogInfo.accepts.length, 4);
      for (const acc of addDialogInfo.accepts) {
        for (const ext of [".wav", ".mp3", ".m4a", ".flac", ".ogg"]) {
          assert.ok(acc.includes(ext), `File picker accept missing ${ext}: ${acc}`);
        }
      }
      const combinedCopy = `${addDialogInfo.desc} ${addDialogInfo.help}`;
      assert.ok(
        /WAV/i.test(combinedCopy) &&
        /MP3/i.test(combinedCopy) &&
        /M4A/i.test(combinedCopy) &&
        /FLAC/i.test(combinedCopy) &&
        /OGG/i.test(combinedCopy) &&
        /FFmpeg/i.test(combinedCopy) &&
        /1–20|1-20/.test(combinedCopy),
        `Dialog copy must mention WAV, MP3, M4A, FLAC, OGG, FFmpeg, and 1-20s: ${combinedCopy}`,
      );
      await session.evalJs(`document.getElementById("omni-add-voice-cancel-btn").click()`);
      await session.waitFor(`!document.getElementById("omni-add-voice-dialog").open`, {
        timeoutMs: 4000,
        label: "Add Voice dialog closes",
      });

      // Responsive layout check (desktop 1440px & compact mobile 320px) on OmniVoice (count + Add + Preview)
      await assertResponsiveFits(session, { width: 1440, height: 900 }, "omnivoice-1440");
      await assertResponsiveFits(session, { width: 320, height: 844 }, "omnivoice-320");
      await session.setViewport({ width: 1440, height: 900 });

      // Intentional Preview click on OmniVoice -> streams local reference WAV (source: catalog_preview, playable audio!)
      await clearFetchLog(session);
      await session.evalJs(`document.getElementById("settings-voice-preview-btn").click()`);
      await session.waitFor(
        `(() => {
          const a = document.getElementById("settings-voice-preview-audio");
          return Boolean(a && a.src && a.src.includes("/api/tts/voices/preview/") && a.readyState >= 1 && !a.error);
        })()`,
        { timeoutMs: 8000, label: "OmniVoice preview mounts playable local <audio>" },
      );
      const omniAudioInfo = await session.evalJs(`(() => {
        const a = document.getElementById("settings-voice-preview-audio");
        return {
          src: a.getAttribute("src") || "",
          readyState: a.readyState,
          duration: a.duration,
          hasError: Boolean(a.error),
          controls: Boolean(a.controls),
          selectedId: document.querySelector('#settings-voice-library-list .settings-voice-item[aria-selected="true"]')?.dataset?.voiceId || "",
        };
      })()`);
      assert.ok(omniAudioInfo.src.startsWith("/api/tts/voices/preview/"), `Expected same-origin preview URL: ${omniAudioInfo.src}`);
      assert.equal(omniAudioInfo.hasError, false);
      assert.equal(omniAudioInfo.controls, true);
      assert.ok(Number.isFinite(omniAudioInfo.duration) && omniAudioInfo.duration > 0.5, `Expected playable duration > 0.5s: ${omniAudioInfo.duration}`);

      // Switch UI language VI -> EN while OmniVoice voice is selected & preview player is mounted:
      // Must relabel UI cleanly WITHOUT resetting selected voice or destroying <audio>!
      await session.evalJs(`(() => {
        const sel = document.getElementById("ui-language-select");
        sel.value = "en";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(
        `document.documentElement.lang.toLowerCase().startsWith("en") && document.getElementById("settings-voice-library-count").textContent.trim() === "1 voice"`,
        { timeoutMs: 6000, label: "Locale switches to EN preserving selection and preview audio" },
      );
      const enPreserved = await session.evalJs(`(() => {
        const a = document.getElementById("settings-voice-preview-audio");
        return {
          heading: document.getElementById("settings-voice-library-heading").textContent.trim(),
          summary: document.getElementById("settings-voice-library-summary").textContent.trim(),
          count: document.getElementById("settings-voice-library-count").textContent.trim(),
          nowText: document.getElementById("settings-voice-preview-now").textContent.trim(),
          previewBtn: document.getElementById("settings-voice-preview-btn").textContent.trim(),
          selectedId: document.querySelector('#settings-voice-library-list .settings-voice-item[aria-selected="true"]')?.dataset?.voiceId || "",
          audioSrc: a ? (a.getAttribute("src") || "") : "",
        };
      })()`);
      assert.equal(enPreserved.selectedId, omniAudioInfo.selectedId, "Locale switch must preserve selected voice");
      assert.equal(enPreserved.audioSrc, omniAudioInfo.src, "Locale switch must preserve mounted preview <audio>");
      for (const [k, v] of Object.entries({
        heading: enPreserved.heading,
        summary: enPreserved.summary,
        count: enPreserved.count,
        nowText: enPreserved.nowText,
        previewBtn: enPreserved.previewBtn,
      })) {
        assert.ok(v.length > 0, `EN label ${k} must be non-empty`);
        assert.equal(hasViDiacritics(v), false, `EN label ${k} must have no Vietnamese diacritics: ${v}`);
      }

      // Switch language back to VI
      await session.evalJs(`(() => {
        const sel = document.getElementById("ui-language-select");
        sel.value = "vi";
        sel.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(`document.documentElement.lang.toLowerCase().startsWith("vi")`, {
        timeoutMs: 5000,
        label: "Locale restores to VI",
      });

      // Switch back to VieNeu: must release old OmniVoice preview <audio> AND hit VieNeu cache (0 new GETs)!
      await clearFetchLog(session);
      await session.evalJs(`(() => {
        const eng = document.getElementById("settings-tts-engine");
        eng.value = "vieneu";
        eng.dispatchEvent(new Event("change", { bubbles: true }));
      })()`);
      await session.waitFor(
        `document.querySelectorAll("#settings-voice-library-list .settings-voice-item").length === ${cfg.expectedVieNeuCount}`,
        { timeoutMs: 5000, label: "Switching back to VieNeu uses cache" },
      );
      const afterSwitchBack = await session.evalJs(`({
        audioTags: document.querySelectorAll("#settings-voice-library-block audio").length,
      })`);
      assert.equal(afterSwitchBack.audioTags, 0, "Engine switch must release previous preview <audio>");
      fetchLog = await readFetchLog(session);
      assert.equal(
        fetchLog.filter((f) => f.method === "GET" && f.url.includes("/api/tts/voices")).length,
        0,
        "Switching back to cached VieNeu must emit 0 new GET /api/tts/voices",
      );

      // Double-click Preview on VieNeu -> duplicate-click guard emits EXACTLY ONE POST /api/tts/voices/preview -> playable audio!
      await clearFetchLog(session);
      await session.evalJs(`(() => {
        const btn = document.getElementById("settings-voice-preview-btn");
        btn.click();
        btn.click();
      })()`);
      await session.waitFor(
        `(() => {
          const a = document.getElementById("settings-voice-preview-audio");
          return Boolean(a && a.src && a.src.includes("/api/tts/voices/preview/") && a.readyState >= 1 && !a.error);
        })()`,
        { timeoutMs: 8000, label: "VieNeu synthesized preview mounts playable <audio>" },
      );
      fetchLog = await readFetchLog(session);
      const previewPosts = fetchLog.filter((f) => f.method === "POST" && f.url.includes("/api/tts/voices/preview"));
      assert.equal(previewPosts.length, 1, `Double-clicking Preview must send exactly 1 POST: ${JSON.stringify(previewPosts)}`);
      const vieAudioDur = await session.evalJs(`document.getElementById("settings-voice-preview-audio").duration`);
      assert.ok(Number.isFinite(vieAudioDur) && vieAudioDur > 0.5, `Expected playable VieNeu audio duration: ${vieAudioDur}`);

      // Test offline/error catalog state + Retry recovery on Kokoro (forced refresh)
      await session.evalJs(`(() => {
        window.__voiceFailNextEngine = "kokoro";
        const eng = document.getElementById("settings-tts-engine");
        eng.value = "kokoro";
        eng.dispatchEvent(new Event("change", { bubbles: true }));
        document.getElementById("setup-refresh-btn").click();
      })()`);
      await session.waitFor(
        `Boolean(document.getElementById("settings-voice-library-retry-btn"))`,
        { timeoutMs: 6000, label: "Offline catalog error renders retry button" },
      );
      await session.evalJs(`document.getElementById("settings-voice-library-retry-btn").click()`);
      await session.waitFor(
        `document.querySelectorAll("#settings-voice-library-list .settings-voice-item").length === ${cfg.expectedKokoroCount}`,
        { timeoutMs: 6000, label: "Retry recovers Kokoro voice list" },
      );

      // Navigate back to Studio -> releases any preview audio cleanly
      await session.evalJs(`document.getElementById("setup-close-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("settings-page").hidden)`, {
        timeoutMs: 5000,
        label: "Return to Studio hides #settings-page",
      });
      const audioAfterLeave = await session.evalJs(
        `document.querySelectorAll("#settings-voice-library-block audio").length`,
      );
      assert.equal(audioAfterLeave, 0, "Leaving #settings-page must release preview <audio>");

      // Verify strict CSP: 0 inline <style>
      const inlineStyles = await session.evalJs(`document.querySelectorAll("style").length`);
      assert.equal(inlineStyles, 0, "Strict CSP: expected 0 inline <style> elements");

      const partAErrors = session.getErrors().filter((msg) => !/503|offline/i.test(msg));
      unexpectedErrors.push(...partAErrors);
    },
  );

  // ======================================================================
  // PART B: Studio project player preservation + empty OmniVoice state
  // ======================================================================
  await withBrowserSession(
    { chromeBin: cfg.chromeBin, viewport: { width: 1440, height: 900 } },
    async (session) => {
      await session.navigate(cfg.serverBUrl);
      await waitForStudioReady(
        session,
        `Boolean(document.getElementById("audio-player")?.getAttribute("src"))`,
        "Studio project loads chapter MP3 into #audio-player",
      );

      const playerSrcBefore = await session.evalJs(
        `document.getElementById("audio-player").getAttribute("src") || ""`,
      );
      assert.ok(playerSrcBefore.includes("/audio"), `Expected chapter audio src loaded: ${playerSrcBefore}`);

      // Open Settings -> TTS tab -> empty OmniVoice (0 voices)
      await openSettingsTtsTab(session);
      await session.waitFor(
        `!document.getElementById("settings-omni-voices-block").hidden && !document.getElementById("settings-voice-library-state").hidden`,
        { timeoutMs: 6000, label: "Empty OmniVoice state renders" },
      );
      await assertSingleVisibleVoiceCount(session, "0 giọng", "serverB-empty-omni-count");
      const emptyState = await session.evalJs(`({
        listHidden: Boolean(document.getElementById("settings-voice-library-list").hidden),
        previewDisabled: Boolean(document.getElementById("settings-voice-preview-btn").disabled),
        stateText: document.getElementById("settings-voice-library-state").textContent.trim(),
      })`);
      assert.equal(emptyState.listHidden, true);
      assert.equal(emptyState.previewDisabled, true);
      assert.ok(emptyState.stateText.length > 0);

      // Return to Studio -> #audio-player src MUST still be intact!
      await session.evalJs(`document.getElementById("setup-close-btn").click()`);
      await session.waitFor(`Boolean(document.getElementById("settings-page").hidden)`, {
        timeoutMs: 5000,
        label: "Return to Studio from empty OmniVoice",
      });
      const playerSrcAfter = await session.evalJs(
        `document.getElementById("audio-player").getAttribute("src") || ""`,
      );
      assert.equal(playerSrcAfter, playerSrcBefore, "Settings voice library/preview must preserve Studio #audio-player");

      session.assertNoErrors("part-b-player-preservation");
    },
  );

  assert.deepEqual(unexpectedErrors, [], `Unexpected console/CSP/runtime errors: ${JSON.stringify(unexpectedErrors)}`);

  console.log("SETTINGS_VOICE_PRELOAD_E2E_OK");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
