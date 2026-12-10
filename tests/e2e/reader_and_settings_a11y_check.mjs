// Real Chromium/Edge CDP regression suite for:
// - RC-02: Reader contiguous bounded windowing (sequential, wheel, far, reverse scroll, jumpToOrdinal, cue jump, focus retention, responsive resize)
// - RC-03: Settings accessible input names in Chromium AXTree (VI & EN, #settings-api-key, #settings-bundle-folder, all settings inputs)
// - RC-07: Reduced-motion immediate cue scroll & autoScroll=false scroll preservation

import assert from "node:assert/strict";
import { withBrowserSession } from "./cdp_harness.mjs";

const [configArg] = process.argv.slice(2);
if (!configArg) {
  throw new Error("Expected JSON config argument");
}
const cfg = JSON.parse(configArg);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function assertContiguousBounded(snap, context) {
  assert.ok(Array.isArray(snap.mountedPages) && snap.mountedPages.length >= 1 && snap.mountedPages.length <= 3,
    `[${context}] Expected 1..3 mounted pages, got ${JSON.stringify(snap.mountedPages)}`);
  for (let i = 1; i < snap.mountedPages.length; i += 1) {
    assert.equal(snap.mountedPages[i], snap.mountedPages[i - 1] + 1,
      `[${context}] mountedPages must be contiguous, got ${JSON.stringify(snap.mountedPages)}`);
  }
  assert.deepEqual(snap.domGroups, snap.mountedPages,
    `[${context}] DOM .reader-page-group list must match mountedPages`);
  assert.ok(snap.domCards > 0 && snap.domCards <= 150,
    `[${context}] DOM .reader-card count must stay within 1..150, got ${snap.domCards}`);
  assert.ok(snap.cachedPagesCount <= 6,
    `[${context}] Cached page count must stay <= 6, got ${snap.cachedPagesCount}`);
  assert.ok(snap.visibleCount >= 1,
    `[${context}] Viewport must show non-blank cards (got visibleCount=${snap.visibleCount}, scrollTop=${snap.scrollTop}, mounted=${JSON.stringify(snap.mountedPages)})`);
}

async function inspectReader(session) {
  return session.evalJs(`(() => {
    const sc = document.getElementById("reader-scroll");
    const sr = sc.getBoundingClientRect();
    const cards = Array.from(document.querySelectorAll("#reader-cards .reader-card"));
    const visible = [];
    for (const c of cards) {
      const r = c.getBoundingClientRect();
      if (r.bottom > sr.top + 4 && r.top < sr.bottom - 4) {
        visible.push({
          ordinal: Number(c.dataset.ordinal),
          spanId: Number(c.dataset.spanId),
          text: (c.querySelector(".reader-card-text")?.textContent || "").trim(),
        });
      }
    }
    const groups = Array.from(document.querySelectorAll("#reader-cards .reader-page-group"))
      .map((g) => Number(g.dataset.page));
    const rs = window.StoryAudiobookReader.getState();
    return {
      scrollTop: Math.round(sc.scrollTop),
      clientHeight: Math.round(sc.clientHeight),
      scrollHeight: Math.round(sc.scrollHeight),
      domCards: cards.length,
      domGroups: groups,
      mountedPages: rs.mountedPages,
      cachedPagesCount: rs.cachedPagesCount,
      visibleCount: visible.length,
      visibleFirst: visible.length ? visible[0].ordinal : null,
      visibleLast: visible.length ? visible[visible.length - 1].ordinal : null,
      visibleFirstText: visible.length ? visible[0].text : "",
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    };
  })()`);
}

async function scrollAndWaitNonBlank(session, targetY, label) {
  await session.evalJs(`(() => {
    const sc = document.getElementById("reader-scroll");
    sc.scrollTop = ${Math.round(targetY)};
    sc.dispatchEvent(new Event("scroll"));
  })()`);
  await session.waitFor(
    `(() => {
      const sc = document.getElementById("reader-scroll");
      const sr = sc.getBoundingClientRect();
      const cards = document.querySelectorAll("#reader-cards .reader-card");
      for (const c of cards) {
        const r = c.getBoundingClientRect();
        if (r.bottom > sr.top + 4 && r.top < sr.bottom - 4) return true;
      }
      return false;
    })()`,
    { timeoutMs: 8000, label },
  );
  await sleep(120);
  return inspectReader(session);
}

async function getSettingsInputAxNodes(session) {
  await session.send("Accessibility.enable");
  const { nodes } = await session.send("Accessibility.getFullAXTree");
  return nodes
    .filter((n) => !n.ignored && n.role && ["textbox", "searchbox", "spinbutton", "combobox"].includes(n.role.value))
    .map((n) => ({
      role: n.role.value,
      name: (n.name?.value || "").trim(),
    }));
}

async function run() {
  await withBrowserSession(
    {
      chromeBin: cfg.chromeBin,
      viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
      reducedMotion: false,
      artifactDir: cfg.artifactDir || "",
      sessionLabel: "reader-and-settings-a11y",
    },
    async (session) => {
      await session.navigate(cfg.baseUrl);
      await session.waitFor(
        `document.querySelectorAll("#reader-cards .reader-card").length === 50 && Boolean(window.StoryAudiobookReader)`,
        { timeoutMs: 12000, label: "long chapter initial 50 cards loaded" },
      );

      // 1) Initial load state
      const initSnap = await inspectReader(session);
      assertContiguousBounded(initSnap, "initial");
      assert.deepEqual(initSnap.mountedPages, [0]);
      assert.equal(initSnap.visibleFirst, 0);
      assert.ok(initSnap.visibleFirstText.includes("#001"), `Expected card #001 text, got: ${initSnap.visibleFirstText}`);

      // 2) Real wheel scroll across boundary of page 0 into page 1
      const readerCenter = await session.evalJs(`(() => {
        const r = document.getElementById("reader-scroll").getBoundingClientRect();
        return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) };
      })()`);
      for (let i = 0; i < 8; i += 1) {
        await session.send("Input.dispatchMouseEvent", {
          type: "mouseWheel",
          x: readerCenter.x,
          y: readerCenter.y,
          deltaX: 0,
          deltaY: 600,
        });
        await sleep(40);
      }
      await sleep(220);
      const afterWheel = await inspectReader(session);
      assertContiguousBounded(afterWheel, "after-wheel-page1");
      assert.ok(afterWheel.mountedPages.includes(1), `Wheel scroll past page 0 must mount page 1, got ${JSON.stringify(afterWheel.mountedPages)}`);
      assert.ok(afterWheel.visibleFirst >= 50, `Wheel scroll must show page 1+ cards, got visibleFirst=${afterWheel.visibleFirst}`);

      // 3) Focus preservation across adjacent window expansion (focus card on page 1, mount page 2)
      const focusState = await session.evalJs(`(async () => {
        const btn = document.querySelector('.reader-card[data-ordinal="60"] .card-play-btn');
        if (!btn) return { found: false };
        btn.focus();
        const beforeActive = document.activeElement === btn;
        const sc = document.getElementById("reader-scroll");
        sc.scrollTop = 7600;
        sc.dispatchEvent(new Event("scroll"));
        await new Promise((r) => setTimeout(r, 250));
        return {
          found: true,
          beforeActive,
          afterActiveSameNode: document.activeElement === btn,
          mountedPages: window.StoryAudiobookReader.getState().mountedPages,
        };
      })()`);
      assert.equal(focusState.found, true, "Expected card ordinal 60 play button");
      assert.equal(focusState.beforeActive, true, "Card play button must accept focus");
      assert.ok(focusState.mountedPages.includes(2), `Scrolling to bottom of page 1 must mount page 2, got ${JSON.stringify(focusState.mountedPages)}`);
      assert.equal(focusState.afterActiveSameNode, true, "Mounting an adjacent page must preserve DOM node & focus on retained page 1");

      // 4) Sequential forward scroll across >3 pages (pages 1 -> 2 -> 3 -> 4 -> 5), then reverse back (5 -> 3 -> 1 -> 0)
      const forwardStops = [
        { y: 9400, minOrd: 100, maxOrd: 149, label: "page-2" },
        { y: 14100, minOrd: 150, maxOrd: 199, label: "page-3" },
        { y: 18800, minOrd: 200, maxOrd: 249, label: "page-4" },
        { y: 22000, minOrd: 250, maxOrd: 259, label: "page-5-end" },
      ];
      for (const stop of forwardStops) {
        const snap = await scrollAndWaitNonBlank(session, stop.y, `forward ${stop.label}`);
        assertContiguousBounded(snap, `forward-${stop.label}`);
        assert.ok(
          snap.visibleLast >= stop.minOrd && snap.visibleFirst <= stop.maxOrd,
          `[forward-${stop.label}] Expected visible cards in ${stop.minOrd}..${stop.maxOrd}, got ${snap.visibleFirst}..${snap.visibleLast}`,
        );
      }

      const reverseStops = [
        { y: 14100, minOrd: 150, maxOrd: 199, label: "rev-page-3" },
        { y: 4700, minOrd: 50, maxOrd: 99, label: "rev-page-1" },
        { y: 0, minOrd: 0, maxOrd: 15, label: "rev-page-0" },
      ];
      for (const stop of reverseStops) {
        const snap = await scrollAndWaitNonBlank(session, stop.y, `reverse ${stop.label}`);
        assertContiguousBounded(snap, `reverse-${stop.label}`);
        assert.ok(
          snap.visibleLast >= stop.minOrd && snap.visibleFirst <= stop.maxOrd,
          `[reverse-${stop.label}] Expected visible cards in ${stop.minOrd}..${stop.maxOrd}, got ${snap.visibleFirst}..${snap.visibleLast}`,
        );
      }

      // 5) Far jump via jumpToOrdinal(225) and setActiveCue(ordinal=252) -> strictly contiguous, target visible
      const jumped225 = await session.evalJs(`(async () => {
        const el = await window.StoryAudiobookReader.jumpToOrdinal(225);
        const expected = document.querySelector('#reader-cards .reader-card[data-ordinal="225"]');
        return {
          isElement: el instanceof HTMLElement,
          isReaderCard: Boolean(el && el.classList && el.classList.contains("reader-card")),
          sameNode: el === expected,
          ordinal: el ? Number(el.dataset.ordinal) : null,
          isConnected: Boolean(el && el.isConnected),
        };
      })()`);
      assert.deepEqual(
        jumped225,
        { isElement: true, isReaderCard: true, sameNode: true, ordinal: 225, isConnected: true },
        `jumpToOrdinal(225) must return the connected .reader-card DOM element for ordinal 225, got ${JSON.stringify(jumped225)}`,
      );
      await sleep(150);
      const afterJump225 = await inspectReader(session);
      assertContiguousBounded(afterJump225, "jumpToOrdinal-225");
      assert.ok(
        afterJump225.visibleFirst <= 225 && afterJump225.visibleLast >= 225,
        `jumpToOrdinal(225) must center card 225 in viewport, got ${afterJump225.visibleFirst}..${afterJump225.visibleLast}`,
      );

      // Jump back to ordinal 10, then test setActiveCue with autoScroll: false on far unmounted cue (ordinal 252)
      const jumped10 = await session.evalJs(`(async () => {
        const el = await window.StoryAudiobookReader.jumpToOrdinal(10);
        const expected = document.querySelector('#reader-cards .reader-card[data-ordinal="10"]');
        return {
          isElement: el instanceof HTMLElement,
          isReaderCard: Boolean(el && el.classList && el.classList.contains("reader-card")),
          sameNode: el === expected,
          ordinal: el ? Number(el.dataset.ordinal) : null,
          isConnected: Boolean(el && el.isConnected),
        };
      })()`);
      assert.deepEqual(
        jumped10,
        { isElement: true, isReaderCard: true, sameNode: true, ordinal: 10, isConnected: true },
        `jumpToOrdinal(10) must return the connected .reader-card DOM element for ordinal 10, got ${JSON.stringify(jumped10)}`,
      );
      await sleep(150);
      const beforeCueOff = await inspectReader(session);
      await session.evalJs(`(async () => {
        const tl = await (await fetch("/api/projects/${cfg.projectId}/chapters/${cfg.chLongId}/audio/timeline")).json();
        const cue252 = tl.cues.find((c) => c.ordinal === 252);
        await window.StoryAudiobookReader.setActiveCue(cue252, { autoScroll: false });
      })()`);
      await sleep(120);
      const afterCueOff = await inspectReader(session);
      assert.equal(afterCueOff.scrollTop, beforeCueOff.scrollTop, "setActiveCue(autoScroll=false) on unmounted page must preserve scrollTop");
      assert.deepEqual(afterCueOff.mountedPages, beforeCueOff.mountedPages, "setActiveCue(autoScroll=false) must not hijack mountedPages");

      // Now setActiveCue(ordinal=252, { autoScroll: true }) -> contiguous [3,4,5], card 252 visible & active
      await session.evalJs(`(async () => {
        const tl = await (await fetch("/api/projects/${cfg.projectId}/chapters/${cfg.chLongId}/audio/timeline")).json();
        const cue252 = tl.cues.find((c) => c.ordinal === 252);
        await window.StoryAudiobookReader.setActiveCue(cue252, { autoScroll: true });
      })()`);
      await sleep(180);
      const afterCueOn = await inspectReader(session);
      assertContiguousBounded(afterCueOn, "setActiveCue-252");
      assert.ok(
        afterCueOn.visibleFirst <= 252 && afterCueOn.visibleLast >= 252,
        `setActiveCue(252, autoScroll=true) must show card 252, got ${afterCueOn.visibleFirst}..${afterCueOn.visibleLast}`,
      );
      const activeOrdLong = await session.evalJs(`Number(document.querySelector(".reader-card.is-active-cue")?.dataset.ordinal ?? -1)`);
      assert.equal(activeOrdLong, 252);

      // 6) Responsive mobile viewport (390x844): scroll still non-blank, bounded, 0px horizontal overflow
      await session.setViewport({ width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
      await sleep(150);
      const mobileSnap = await scrollAndWaitNonBlank(session, 12000, "mobile mid-chapter scroll");
      assertContiguousBounded(mobileSnap, "mobile-390");
      assert.ok(mobileSnap.overflow <= 0, `Mobile 390px reader must have 0px horizontal overflow, got ${mobileSnap.overflow}`);

      // Restore desktop viewport for RC-07 & RC-03
      await session.setViewport({ width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
      await sleep(100);

      // 7) RC-07: Switch to 45-cue chapter under prefers-reduced-motion: reduce
      await session.setReducedMotion(true);
      await session.evalJs(`(() => {
        const items = Array.from(document.querySelectorAll("#chapter-list .chapter-item"));
        const ch2 = items.find((b) => b.textContent.includes("Reduced Motion 45"));
        if (!ch2) throw new Error("Chapter 2 button not found");
        ch2.click();
      })()`);
      await session.waitFor(
        `document.querySelectorAll("#reader-cards .reader-card").length === 45`,
        { timeoutMs: 10000, label: "45-cue chapter loaded" },
      );
      await sleep(120);

      const rc07Reduced = await session.evalJs(`(async () => {
        const sc = document.getElementById("reader-scroll");
        sc.scrollTop = 0;
        const tl = await (await fetch("/api/projects/${cfg.projectId}/chapters/${cfg.chShortId}/audio/timeline")).json();
        const lastCue = tl.cues[tl.cues.length - 1];
        await window.StoryAudiobookReader.setActiveCue(lastCue, { autoScroll: true });
        const immediateTop = Math.round(sc.scrollTop);
        const card = document.querySelector('.reader-card[data-ordinal="44"]');
        const cr = card.getBoundingClientRect();
        const sr = sc.getBoundingClientRect();
        const visibleImmediate = cr.bottom > sr.top + 4 && cr.top < sr.bottom - 4;
        const isActive = card.classList.contains("is-active-cue");
        await new Promise((r) => setTimeout(r, 600));
        const settledTop = Math.round(sc.scrollTop);
        return { immediateTop, settledTop, visibleImmediate, isActive, scrollHeight: Math.round(sc.scrollHeight) };
      })()`);
      assert.equal(rc07Reduced.visibleImmediate, true, "Reduced-motion cue jump must bring last cue into view immediately");
      assert.equal(rc07Reduced.isActive, true, "Last cue card must receive .is-active-cue");
      assert.ok(rc07Reduced.immediateTop > 1500, `Expected immediate jump scrollTop > 1500, got ${rc07Reduced.immediateTop}`);
      assert.ok(
        Math.abs(rc07Reduced.settledTop - rc07Reduced.immediateTop) <= 2,
        `Reduced-motion jump must not animate over time (immediate=${rc07Reduced.immediateTop}, settled=${rc07Reduced.settledTop})`,
      );

      // RC-07 part 2: autoScroll: false preserves scroll position while updating active cue highlight
      const rc07Off = await session.evalJs(`(async () => {
        const sc = document.getElementById("reader-scroll");
        sc.scrollTop = 120;
        const tl = await (await fetch("/api/projects/${cfg.projectId}/chapters/${cfg.chShortId}/audio/timeline")).json();
        const cue30 = tl.cues[30];
        await window.StoryAudiobookReader.setActiveCue(cue30, { autoScroll: false });
        await new Promise((r) => setTimeout(r, 200));
        return {
          scrollTopAfter: Math.round(sc.scrollTop),
          activeOrdinal: Number(document.querySelector(".reader-card.is-active-cue")?.dataset.ordinal ?? -1),
        };
      })()`);
      assert.equal(rc07Off.scrollTopAfter, 120, "setActiveCue(autoScroll=false) must preserve scrollTop=120");
      assert.equal(rc07Off.activeOrdinal, 30, "setActiveCue(autoScroll=false) must still highlight active cue 30");

      // 8) RC-03: Settings inputs accessibility in VI and EN (including expanded Advanced sections)
      await session.evalJs(`document.getElementById("open-setup-btn").click()`);
      await session.waitFor(`!document.getElementById("settings-page").hidden`, { timeoutMs: 8000, label: "Settings page opens" });
      await sleep(120);

      const expectedByLocale = {
        vi: { apiKey: "Khóa API", bundle: "Thư mục bộ giọng (tự nhận diện)" },
        en: { apiKey: "API key", bundle: "Voice bundle folder (auto-detect)" },
      };

      for (const locale of ["vi", "en"]) {
        await session.evalJs(`window.StudioI18n.setLocale(${JSON.stringify(locale)})`);
        await sleep(80);

        // AI tab (with Advanced expanded)
        await session.evalJs(`(() => {
          document.getElementById("settings-tab-ai").click();
          document.getElementById("settings-ai-advanced").open = true;
        })()`);
        await sleep(80);
        const aiNodes = await getSettingsInputAxNodes(session);
        const aiUnnamed = aiNodes.filter((n) => !n.name);
        assert.deepEqual(aiUnnamed, [], `[RC-03 ${locale} AI tab] Found unnamed input(s): ${JSON.stringify(aiNodes)}`);
        assert.ok(
          aiNodes.some((n) => n.role === "textbox" && n.name === expectedByLocale[locale].apiKey),
          `[RC-03 ${locale}] Expected API key textbox named ${JSON.stringify(expectedByLocale[locale].apiKey)}, got ${JSON.stringify(aiNodes)}`,
        );

        // Verify password behavior, zero duplicate visible label, and <label for> click delegation
        const apiKeyCheck = await session.evalJs(`(() => {
          const host = document.getElementById("settings-api-key");
          const inner = host.shadowRoot.querySelector("input");
          const shadowLbl = host.shadowRoot.querySelector(".in-label");
          const extLbl = document.querySelector('label[for="settings-api-key"]');
          extLbl.click();
          const focusedHost = document.activeElement === host;
          host.value = "sk-test-mask-123";
          return {
            type: inner.type,
            autocomplete: inner.getAttribute("autocomplete"),
            ariaLabel: inner.getAttribute("aria-label"),
            shadowLabelText: shadowLbl.textContent,
            shadowLabelDisplay: getComputedStyle(shadowLbl).display,
            extLabelText: extLbl.textContent.trim(),
            focusedHost,
            value: host.value,
          };
        })()`);
        assert.equal(apiKeyCheck.type, "password", "API key input must preserve type=password");
        assert.equal(apiKeyCheck.autocomplete, "new-password", "API key input must preserve autocomplete=new-password");
        assert.equal(apiKeyCheck.ariaLabel, expectedByLocale[locale].apiKey);
        assert.equal(apiKeyCheck.shadowLabelText, "", "Shadow .in-label must remain empty (no duplicate visible label)");
        assert.equal(apiKeyCheck.shadowLabelDisplay, "none", "Empty shadow .in-label must be display:none");
        assert.equal(apiKeyCheck.extLabelText, expectedByLocale[locale].apiKey);
        assert.equal(apiKeyCheck.focusedHost, true, "Clicking <label for='settings-api-key'> must delegate focus to #settings-api-key");
        assert.equal(apiKeyCheck.value, "sk-test-mask-123");

        // Clear typed secret before next step
        await session.evalJs(`document.getElementById("settings-api-key").value = ""`);

        // TTS tab (with Advanced expanded)
        await session.evalJs(`(() => {
          document.getElementById("settings-tab-tts").click();
          document.getElementById("settings-tts-advanced").open = true;
        })()`);
        await sleep(80);
        const ttsNodes = await getSettingsInputAxNodes(session);
        const ttsUnnamed = ttsNodes.filter((n) => !n.name);
        assert.deepEqual(ttsUnnamed, [], `[RC-03 ${locale} TTS tab] Found unnamed input(s): ${JSON.stringify(ttsNodes)}`);
        assert.ok(
          ttsNodes.some((n) => n.role === "textbox" && n.name === expectedByLocale[locale].bundle),
          `[RC-03 ${locale}] Expected bundle folder textbox named ${JSON.stringify(expectedByLocale[locale].bundle)}, got ${JSON.stringify(ttsNodes)}`,
        );

        const bundleCheck = await session.evalJs(`(() => {
          const host = document.getElementById("settings-bundle-folder");
          const inner = host.shadowRoot.querySelector("input");
          const shadowLbl = host.shadowRoot.querySelector(".in-label");
          const extLbl = document.querySelector('label[for="settings-bundle-folder"]');
          extLbl.click();
          return {
            ariaLabel: inner.getAttribute("aria-label"),
            shadowLabelText: shadowLbl.textContent,
            shadowLabelDisplay: getComputedStyle(shadowLbl).display,
            extLabelText: extLbl.textContent.trim(),
            focusedHost: document.activeElement === host,
          };
        })()`);
        assert.equal(bundleCheck.ariaLabel, expectedByLocale[locale].bundle);
        assert.equal(bundleCheck.shadowLabelText, "", "Shadow .in-label must remain empty on #settings-bundle-folder");
        assert.equal(bundleCheck.shadowLabelDisplay, "none");
        assert.equal(bundleCheck.extLabelText, expectedByLocale[locale].bundle);
        assert.equal(bundleCheck.focusedHost, true, "Clicking <label for='settings-bundle-folder'> must delegate focus");
      }

      session.assertNoErrors("reader-and-settings-a11y");
    },
  );
}

run()
  .then(() => console.log("READER_AND_SETTINGS_A11Y_OK"))
  .catch((err) => {
    console.error(err);
    process.exit(1);
  });
