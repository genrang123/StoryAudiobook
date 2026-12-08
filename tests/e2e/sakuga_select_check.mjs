// Real Chromium/Edge CDP E2E verification for all 9 Studio <sakuga-select> dropdown consumers:
// #volume-select, #run-select, #voice-dialog-select, #playback-speed-select, #auto-scroll-select,
// #settings-mode, #settings-reasoning, #settings-tts-engine, #settings-tts-device.

import assert from "node:assert/strict";
import { withBrowserSession } from "./cdp_harness.mjs";

const [chromeBin, baseUrl, artifactDir = ""] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const ALL_SELECT_IDS = [
  "volume-select",
  "run-select",
  "voice-dialog-select",
  "playback-speed-select",
  "auto-scroll-select",
  "settings-mode",
  "settings-reasoning",
  "settings-tts-engine",
  "settings-tts-device",
];

async function clickCenter(session, expr) {
  const pt = await session.evalJs(`(() => {
    const el = ${expr};
    el.scrollIntoView({ block: 'center', inline: 'nearest' });
    const r = el.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height };
  })()`);
  assert.ok(pt.w > 0 && pt.h > 0, `Target element must be visible before click: ${expr}`);
  await session.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: pt.x, y: pt.y, button: "none", buttons: 0 });
  await session.send("Input.dispatchMouseEvent", { type: "mousePressed", x: pt.x, y: pt.y, button: "left", buttons: 1, clickCount: 1 });
  await sleep(30);
  await session.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: pt.x, y: pt.y, button: "left", buttons: 0, clickCount: 1 });
  await sleep(120);
  return pt;
}

async function touchTapCenter(session, expr) {
  const pt = await session.evalJs(`(() => {
    const el = ${expr};
    el.scrollIntoView({ block: 'center', inline: 'nearest' });
    const r = el.getBoundingClientRect();
    return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2), w: r.width, h: r.height };
  })()`);
  assert.ok(pt.w > 0 && pt.h > 0, `Target element must be visible before touch tap: ${expr}`);
  await session.send("Input.dispatchTouchEvent", {
    type: "touchStart",
    touchPoints: [{ x: pt.x, y: pt.y, id: 1, radiusX: 6, radiusY: 6, force: 1 }],
  });
  await sleep(35);
  await session.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await sleep(140);
  return pt;
}

async function pressKey(session, key, code, keyCode) {
  await session.send("Input.dispatchKeyEvent", {
    type: "keyDown",
    key,
    code,
    windowsVirtualKeyCode: keyCode,
    nativeVirtualKeyCode: keyCode,
  });
  await session.send("Input.dispatchKeyEvent", {
    type: "keyUp",
    key,
    code,
    windowsVirtualKeyCode: keyCode,
    nativeVirtualKeyCode: keyCode,
  });
  await sleep(70);
}

async function run() {
  const studioUrl = `${baseUrl.replace(/\/+$/, "")}/`;

  await withBrowserSession(
    {
      chromeBin,
      viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
      reducedMotion: false,
      artifactDir,
      sessionLabel: "sakuga-select-studio",
    },
    async (session) => {
      await session.navigate(studioUrl);
      await session.waitFor(
        `document.readyState === 'complete' && Boolean(customElements.get('sakuga-select')) && document.querySelectorAll('#volume-select option').length >= 2 && !document.getElementById('run-picker-wrap').hidden && !document.getElementById('listening-dock').hidden`,
        { timeoutMs: 12000, label: "Studio bootstrap with volumes, runs, and listening dock" },
      );
      await sleep(150);

      // Instrument fetch to prove changing #volume-select fires ZERO POST /runs/select requests
      await session.evalJs(`(() => {
        window.__runSelectPosts = 0;
        const origFetch = window.fetch.bind(window);
        window.fetch = function(input, init) {
          const url = typeof input === 'string' ? input : (input && input.url ? input.url : '');
          const method = String((init && init.method) || 'GET').toUpperCase();
          if (method === 'POST' && url.includes('/runs/select')) {
            window.__runSelectPosts += 1;
          }
          return origFetch(input, init);
        };
      })()`);

      // 1) All 9 consumers exist, use Nunito, strict CSP (0 inline <style>), single chevron, 0px overflow
      const audit9 = await session.evalJs(`(() => {
        const ids = ${JSON.stringify(ALL_SELECT_IDS)};
        const supportsBase = CSS.supports('appearance', 'base-select');
        const rows = {};
        for (const id of ids) {
          const host = document.getElementById(id);
          const sel = host?.shadowRoot?.querySelector('select') || null;
          const chev = host?.shadowRoot?.querySelector('.sel-chev') || null;
          const stSel = sel ? getComputedStyle(sel) : null;
          rows[id] = {
            exists: Boolean(host && sel),
            appearance: stSel ? stSel.appearance : null,
            font: stSel ? stSel.fontFamily : null,
            chevDisplay: chev ? getComputedStyle(chev).display : null,
            scrollW: sel ? sel.scrollWidth : 0,
            clientW: sel ? sel.clientWidth : 0,
          };
        }
        return {
          supportsBase,
          headStyles: document.querySelectorAll('head style').length,
          overflow: document.documentElement.scrollWidth - window.innerWidth,
          rows,
        };
      })()`);
      assert.equal(audit9.headStyles, 0, "Zero inline <style> allowed");
      assert.ok(audit9.overflow <= 0, `Desktop 1440px must have 0px overflow, got ${audit9.overflow}`);
      for (const id of ALL_SELECT_IDS) {
        assert.equal(audit9.rows[id].exists, true, `Consumer #${id} must exist with native shadow <select>`);
        assert.ok(String(audit9.rows[id].font).startsWith("Nunito"), `#${id} must use Nunito font, got ${audit9.rows[id].font}`);
        if (audit9.supportsBase) {
          assert.equal(audit9.rows[id].appearance, "base-select", `#${id} must opt into appearance: base-select`);
          assert.equal(audit9.rows[id].chevDisplay, "none", `#${id} must hide fallback chevron when ::picker-icon is active`);
        }
      }
      assert.ok(
        audit9.rows["volume-select"].scrollW <= audit9.rows["volume-select"].clientW + 1,
        "Long Vietnamese volume title must truncate cleanly inside #volume-select",
      );
      await session.captureScreenshot("desktop-closed");

      // 2) Open #volume-select and survive multiple refresh cycles without losing open menu or value
      const volBefore = await session.evalJs(`document.getElementById('volume-select').value`);
      await clickCenter(session, `document.getElementById('volume-select').shadowRoot.querySelector('select')`);
      await session.captureScreenshot("desktop-volume-open");
      const refreshSurvival = await session.evalJs(`(async () => {
        const host = document.getElementById('volume-select');
        const sel = host.shadowRoot.querySelector('select');
        const initialOpen = sel.matches(':open');
        const initialVal = host.value;
        const snapshot = Array.from(host.children).map((o) => ({ v: o.value, t: o.textContent }));
        const results = [];
        for (let cycle = 0; cycle < 3; cycle += 1) {
          // Exact renderVolumeAndChapters() refresh pattern: clear light DOM, re-append identical options, set .value & .disabled
          host.textContent = '';
          for (const item of snapshot) {
            const opt = document.createElement('option');
            opt.value = item.v;
            opt.textContent = item.t;
            host.appendChild(opt);
          }
          host.value = initialVal;
          host.disabled = false;
          await new Promise((r) => setTimeout(r, 40));
          results.push({ open: sel.matches(':open'), val: host.value });
        }
        return { initialOpen, initialVal, results };
      })()`);
      assert.equal(refreshSurvival.initialOpen, true, "#volume-select must open native picker on click");
      for (const [idx, step] of refreshSurvival.results.entries()) {
        assert.equal(step.open, true, `#volume-select must stay open on refresh cycle ${idx + 1}`);
        assert.equal(step.val, volBefore, `#volume-select must keep value on refresh cycle ${idx + 1}`);
      }

      // Actually change volume via keyboard ArrowUp + Enter -> switches volume with 0 POST /runs/select
      await pressKey(session, "ArrowUp", "ArrowUp", 38);
      await pressKey(session, "Enter", "Enter", 13);
      await session.waitFor(`document.getElementById('volume-select').value === '1'`, {
        timeoutMs: 8000,
        label: "volume switch to volume 1",
      });
      await sleep(180);
      const afterVolSwitch = await session.evalJs(`({
        vol: document.getElementById('volume-select').value,
        runPosts: window.__runSelectPosts,
      })`);
      assert.equal(afterVolSwitch.vol, "1");
      assert.equal(afterVolSwitch.runPosts, 0, "Changing #volume-select must trigger 0 POST /runs/select calls");

      // 3) Open #run-select in #chapter-pane
      await clickCenter(session, `document.getElementById('run-select').shadowRoot.querySelector('select')`);
      const runOpen = await session.evalJs(`({
        isOpen: document.getElementById('run-select').shadowRoot.querySelector('select').matches(':open'),
        count: document.getElementById('run-select').options.length,
      })`);
      assert.equal(runOpen.isOpen, true, "#run-select must open native picker");
      assert.ok(runOpen.count >= 2, "#run-select must show multiple runs");
      await pressKey(session, "Escape", "Escape", 27);

      // 4) Open #playback-speed-select & #auto-scroll-select in #listening-dock -> flip upward & update player state
      await clickCenter(session, `document.getElementById('playback-speed-select').shadowRoot.querySelector('select')`);
      const speedOpen = await session.evalJs(`(() => {
        const sel = document.getElementById('playback-speed-select').shadowRoot.querySelector('select');
        const sr = sel.getBoundingClientRect();
        const optBottoms = Array.from(sel.options).map((o) => o.getBoundingClientRect().bottom);
        return { isOpen: sel.matches(':open'), selTop: sr.top, maxOptBottom: Math.max(...optBottoms) };
      })()`);
      assert.equal(speedOpen.isOpen, true, "#playback-speed-select must open native picker");
      assert.ok(speedOpen.maxOptBottom <= speedOpen.selTop + 2, "#playback-speed-select popup must flip upward above dock");
      await session.captureScreenshot("desktop-dock-speed-open");
      await pressKey(session, "ArrowDown", "ArrowDown", 40);
      await pressKey(session, "Enter", "Enter", 13);
      assert.equal(await session.evalJs(`document.getElementById('playback-speed-select').value`), "1.25");

      await clickCenter(session, `document.getElementById('auto-scroll-select').shadowRoot.querySelector('select')`);
      assert.equal(
        await session.evalJs(`document.getElementById('auto-scroll-select').shadowRoot.querySelector('select').matches(':open')`),
        true,
        "#auto-scroll-select must open native picker",
      );
      await pressKey(session, "ArrowDown", "ArrowDown", 40);
      await pressKey(session, "Enter", "Enter", 13);
      assert.equal(await session.evalJs(`document.getElementById('auto-scroll-select').value`), "off");

      // 5) Open #voice-dialog-select inside top-layer <dialog id="voice-dialog"> with scrollable Vietnamese voice catalog
      await session.evalJs(`document.querySelector('#voice-list button')?.click()`);
      await session.waitFor(`document.getElementById('voice-dialog').open && document.getElementById('voice-dialog-select').options.length >= 10`, {
        timeoutMs: 8000,
        label: "voice dialog open with populated Vietnamese voice catalog",
      });
      await sleep(100);
      await clickCenter(session, `document.getElementById('voice-dialog-select').shadowRoot.querySelector('select')`);
      const voiceOpen = await session.evalJs(`(() => {
        const sel = document.getElementById('voice-dialog-select').shadowRoot.querySelector('select');
        const firstOpt = sel.options[0].getBoundingClientRect();
        return {
          isOpen: sel.matches(':open'),
          count: sel.options.length,
          optVisible: firstOpt.width > 0 && firstOpt.height > 0,
          withinViewport: firstOpt.left >= 0 && firstOpt.right <= window.innerWidth,
        };
      })()`);
      assert.equal(voiceOpen.isOpen, true, "#voice-dialog-select must open inside <dialog> top layer");
      assert.equal(voiceOpen.optVisible, true, "#voice-dialog-select options must be visible above <dialog>");
      assert.equal(voiceOpen.withinViewport, true);
      await session.captureScreenshot("desktop-voice-dialog-open");
      await pressKey(session, "Escape", "Escape", 27);
      await session.evalJs(`document.getElementById('voice-dialog').close()`);
      await sleep(80);

      // 6) Open all 4 settings selects inside dedicated full-page #settings-page
      await session.evalJs(`document.getElementById('open-setup-btn').click()`);
      await session.waitFor(
        `(() => {
          const page = document.getElementById('settings-page');
          const studio = document.getElementById('studio');
          return Boolean(page && !page.hidden && getComputedStyle(page).display !== 'none' && page.getBoundingClientRect().width > 0)
            && Boolean(!studio || studio.hidden)
            && /^#settings(?:\\/(ai|tts|overview))?$/.test(window.location.hash || '');
        })()`,
        { timeoutMs: 5000, label: "settings page opens for select checks" },
      );
      await session.evalJs(`document.getElementById('settings-ai-advanced').open = true`);
      await sleep(80);
      for (const id of ["settings-mode", "settings-reasoning"]) {
        await session.evalJs(`document.getElementById('${id}').scrollIntoView({ block: 'center' })`);
        await sleep(40);
        await clickCenter(session, `document.getElementById('${id}').shadowRoot.querySelector('select')`);
        assert.equal(
          await session.evalJs(`document.getElementById('${id}').shadowRoot.querySelector('select').matches(':open')`),
          true,
          `#${id} must open inside #settings-page`,
        );
        await pressKey(session, "Escape", "Escape", 27);
      }
      await session.evalJs(`document.getElementById('settings-tab-tts').click()`);
      await sleep(80);
      await session.evalJs(`document.getElementById('settings-tts-advanced').open = true`);
      await sleep(80);
      for (const id of ["settings-tts-engine", "settings-tts-device"]) {
        await session.evalJs(`document.getElementById('${id}').scrollIntoView({ block: 'center' })`);
        await sleep(40);
        await clickCenter(session, `document.getElementById('${id}').shadowRoot.querySelector('select')`);
        assert.equal(
          await session.evalJs(`document.getElementById('${id}').shadowRoot.querySelector('select').matches(':open')`),
          true,
          `#${id} must open inside #settings-page TTS tab`,
        );
        if (id === "settings-tts-engine") await session.captureScreenshot("desktop-settings-tts-open");
        await pressKey(session, "Escape", "Escape", 27);
      }
      await session.evalJs(`document.getElementById('setup-close-btn').click()`);
      await session.waitFor(
        `Boolean(document.getElementById('settings-page')?.hidden) && !document.getElementById('studio')?.hidden && !(window.location.hash || '').startsWith('#settings')`,
        { timeoutMs: 5000, label: "settings page closes back to Studio" },
      );
      await sleep(80);

      // 7) Mobile 390x844 and 320x844: 0px horizontal overflow, dock select opens cleanly inside viewport,
      //    and trusted-touch drawer + native select + dialog Escape layering.
      await session.send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 1 });
      for (const vp of [
        { width: 390, height: 844, tag: "390" },
        { width: 320, height: 844, tag: "320" },
      ]) {
        await session.setViewport({ width: vp.width, height: vp.height, deviceScaleFactor: 2, mobile: true });
        await sleep(120);
        const mobClosedOverflow = await session.evalJs(`document.documentElement.scrollWidth - window.innerWidth`);
        assert.ok(mobClosedOverflow <= 0, `Mobile ${vp.tag}px closed must have 0px overflow, got ${mobClosedOverflow}`);
        await clickCenter(session, `document.getElementById('playback-speed-select').shadowRoot.querySelector('select')`);
        const mobOpen = await session.evalJs(`(() => {
          const sel = document.getElementById('playback-speed-select').shadowRoot.querySelector('select');
          const rects = Array.from(sel.options).map((o) => o.getBoundingClientRect());
          return {
            isOpen: sel.matches(':open'),
            overflow: document.documentElement.scrollWidth - window.innerWidth,
            minLeft: Math.min(...rects.map((r) => r.left)),
            maxRight: Math.max(...rects.map((r) => r.right)),
            maxBottom: Math.max(...rects.map((r) => r.bottom)),
            innerW: window.innerWidth,
            innerH: window.innerHeight,
          };
        })()`);
        assert.equal(mobOpen.isOpen, true, `Mobile ${vp.tag}px dock select must open`);
        assert.ok(mobOpen.overflow <= 0, `Mobile ${vp.tag}px open picker must have 0px overflow`);
        assert.ok(mobOpen.minLeft >= 0 && mobOpen.maxRight <= mobOpen.innerW + 1, `Mobile ${vp.tag}px popup must stay within horizontal viewport`);
        await session.captureScreenshot(`mobile-${vp.tag}-speed-open`);
        await pressKey(session, "Escape", "Escape", 27);
      }

      // 8) 320x844 trusted touch Escape regression:
      //    a) Library drawer -> touch #volume-select (:open) -> 1st Escape closes picker only; 2nd Escape closes drawer & restores focus.
      await touchTapCenter(session, `document.getElementById('rail-toggle-btn')`);
      await session.waitFor(`document.getElementById('library-drawer').classList.contains('is-drawer-open')`, {
        timeoutMs: 4000,
        label: "library drawer opens on trusted touch at 320x844",
      });
      await sleep(220);
      await touchTapCenter(session, `document.getElementById('volume-select').shadowRoot.querySelector('select')`);
      const drawerSelOpened = await session.evalJs(`({
        drawerOpen: document.getElementById('library-drawer').classList.contains('is-drawer-open'),
        selOpen: document.getElementById('volume-select').shadowRoot.querySelector('select').matches(':open'),
      })`);
      assert.equal(drawerSelOpened.drawerOpen, true);
      assert.equal(drawerSelOpened.selOpen, true, "Trusted touch on #volume-select inside drawer must open native picker");

      await pressKey(session, "Escape", "Escape", 27);
      const afterFirstEsc = await session.evalJs(`({
        drawerOpen: document.getElementById('library-drawer').classList.contains('is-drawer-open'),
        selOpen: document.getElementById('volume-select').shadowRoot.querySelector('select').matches(':open'),
        activeId: document.activeElement ? document.activeElement.id : null,
      })`);
      assert.equal(afterFirstEsc.selOpen, false, "1st Escape must close native #volume-select picker");
      assert.equal(afterFirstEsc.drawerOpen, true, "1st Escape must keep #library-drawer open");
      assert.equal(afterFirstEsc.activeId, "volume-select", "1st Escape must keep focus on #volume-select (not jump to Thư viện)");

      await pressKey(session, "Escape", "Escape", 27);
      const afterSecondEsc = await session.evalJs(`({
        drawerOpen: document.getElementById('library-drawer').classList.contains('is-drawer-open'),
        activeId: document.activeElement ? document.activeElement.id : null,
      })`);
      assert.equal(afterSecondEsc.drawerOpen, false, "2nd Escape must close #library-drawer");
      assert.equal(afterSecondEsc.activeId, "rail-toggle-btn", "2nd Escape must restore focus to #rail-toggle-btn");

      //    b) Output drawer -> voice dialog -> #voice-dialog-select (:open) -> 1st Escape closes picker,
      //       2nd Escape closes dialog (native cancel first), 3rd Escape closes output drawer.
      await touchTapCenter(session, `document.getElementById('mobile-output-btn')`);
      await session.waitFor(`document.getElementById('output-pane').classList.contains('is-drawer-open')`, {
        timeoutMs: 4000,
        label: "output drawer opens on trusted touch at 320x844",
      });
      await sleep(220);
      await touchTapCenter(session, `document.querySelector('#voice-list button')`);
      await session.waitFor(`document.getElementById('voice-dialog').open`, {
        timeoutMs: 4000,
        label: "voice dialog opens over output drawer",
      });
      await sleep(100);
      await touchTapCenter(session, `document.getElementById('voice-dialog-select').shadowRoot.querySelector('select')`);
      assert.equal(
        await session.evalJs(`document.getElementById('voice-dialog-select').shadowRoot.querySelector('select').matches(':open')`),
        true,
        "#voice-dialog-select must open on trusted touch inside layered voice dialog",
      );

      await pressKey(session, "Escape", "Escape", 27);
      const layerEsc1 = await session.evalJs(`({
        selOpen: document.getElementById('voice-dialog-select').shadowRoot.querySelector('select').matches(':open'),
        dialogOpen: document.getElementById('voice-dialog').open,
        drawerOpen: document.getElementById('output-pane').classList.contains('is-drawer-open'),
      })`);
      assert.equal(layerEsc1.selOpen, false, "1st Escape must close #voice-dialog-select picker");
      assert.equal(layerEsc1.dialogOpen, true, "1st Escape must keep #voice-dialog open");
      assert.equal(layerEsc1.drawerOpen, true, "1st Escape must keep #output-pane drawer open");

      await pressKey(session, "Escape", "Escape", 27);
      const layerEsc2 = await session.evalJs(`({
        dialogOpen: document.getElementById('voice-dialog').open,
        drawerOpen: document.getElementById('output-pane').classList.contains('is-drawer-open'),
      })`);
      assert.equal(layerEsc2.dialogOpen, false, "2nd Escape must cancel/close #voice-dialog first");
      assert.equal(layerEsc2.drawerOpen, true, "2nd Escape must keep underlying #output-pane drawer open");

      await pressKey(session, "Escape", "Escape", 27);
      const layerEsc3 = await session.evalJs(`({
        drawerOpen: document.getElementById('output-pane').classList.contains('is-drawer-open'),
      })`);
      assert.equal(layerEsc3.drawerOpen, false, "3rd Escape must close #output-pane drawer");

      // Reduced motion: selection still changes cleanly with 0 running canvas/RAF
      await session.setReducedMotion(true);
      await sleep(50);
      await clickCenter(session, `document.getElementById('auto-scroll-select').shadowRoot.querySelector('select')`);
      await pressKey(session, "ArrowUp", "ArrowUp", 38);
      await pressKey(session, "Enter", "Enter", 13);
      const rmState = await session.evalJs(`({
        val: document.getElementById('auto-scroll-select').value,
        calm: window.SakugaFX.calm,
        isRunning: window.SakugaFX.isRunning,
        canvas: window.SakugaFX.canvas,
      })`);
      assert.equal(rmState.val, "on", "Selection must still update under prefers-reduced-motion: reduce");
      assert.equal(rmState.calm, true);
      assert.equal(rmState.isRunning, false);
      assert.equal(rmState.canvas, null);

      session.assertNoErrors("sakuga-select-studio");
    },
  );
}

run()
  .then(() => console.log("SELECT_STUDIO_E2E_OK"))
  .catch((err) => {
    console.error(err);
    process.exit(1);
  });
