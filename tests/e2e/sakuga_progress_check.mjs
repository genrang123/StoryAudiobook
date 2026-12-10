// Real Chromium/Edge CDP check for upstream <sakuga-progress> (/assets/progress.js)
// on StoryAudiobook's shared SakugaFX core under strict `style-src 'self'` CSP.

import assert from "node:assert/strict";
import { withBrowserSession } from "./cdp_harness.mjs";

const [chromeBin, baseUrl, artifactDir = ""] = process.argv.slice(2);
if (!chromeBin || !baseUrl) {
  throw new Error("Usage: node sakuga_progress_check.mjs <chromeBin> <baseUrl> [artifactDir]");
}

async function runProgressBrowserCheck({ reducedMotion }) {
  const modeLabel = reducedMotion ? "sakuga-progress-reduced" : "sakuga-progress-normal";
  await withBrowserSession(
    {
      chromeBin,
      viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
      reducedMotion,
      artifactDir,
      sessionLabel: modeLabel,
    },
    async (session) => {
      await session.navigate(baseUrl);
      await session.waitFor(
        `Boolean(window.SakugaFX && customElements.get('sakuga-progress') && document.getElementById('phase-progress') && document.getElementById('phase-progress-wrap') && !document.getElementById('phase-progress-wrap').hidden && document.querySelectorAll('#project-list button').length >= 1)`,
        { timeoutMs: 10000, label: "Studio bootstrap with upstream sakuga-progress" },
      );

      // 1) Quiet idle startup + strict CSP + compact inline host in #reader-header/#phase-strip-row (never inside #reader-scroll)
      const idle = await session.evalJs(`(async () => {
        await document.fonts.ready;
        const header = document.getElementById('reader-header');
        const stripRow = document.getElementById('phase-strip-row');
        const statusBar = document.getElementById('phase-status-bar');
        const panels = document.getElementById('phase-panels');
        const activePanel = Array.from(document.querySelectorAll('#phase-panels .phase-panel')).find((el) => !el.hidden) || null;
        const rerunBtn = activePanel?.querySelector('.phase-panel-rerun-btn') || null;
        const scroll = document.getElementById('reader-scroll');
        const strip = document.getElementById('phase-strip');
        const prog = document.getElementById('phase-progress');
        const wrap = document.getElementById('phase-progress-wrap');
        const box = prog.shadowRoot?.querySelector('.prog') || null;
        const bar = prog.shadowRoot?.querySelector('.bar') || null;
        const pct = prog.shadowRoot?.querySelector('.pct') || null;
        const pickRect = (el) => {
          if (!el) return null;
          const r = el.getBoundingClientRect();
          return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
        };
        const pctCs = pct ? getComputedStyle(pct) : null;
        const snapState = (ratio) => {
          window.SakugaFX.setProgressSnapshot(prog, ratio);
          return {
            pctText: pct?.textContent?.trim() || '',
            pctScrollW: pct ? pct.scrollWidth : 0,
            pctClientW: pct ? pct.clientWidth : 0,
            headerRect: pickRect(header),
            statusBarRect: pickRect(statusBar),
            panelsRect: pickRect(panels),
            rerunRect: pickRect(rerunBtn),
            stripRect: pickRect(strip),
            scrollRect: pickRect(scroll),
            wrapRect: pickRect(wrap),
            hostRect: pickRect(prog),
            barRect: pickRect(bar),
            pctRect: pickRect(pct),
          };
        };
        const initialSnap = {
          pctText: pct?.textContent?.trim() || '',
          wrapRect: pickRect(wrap),
          hostRect: pickRect(prog),
          barRect: pickRect(bar),
          pctRect: pickRect(pct),
        };
        const at0 = snapState(0);
        const at45 = snapState(0.45);
        const atDone = snapState(1);
        window.SakugaFX.setProgressSnapshot(prog, 0);
        return {
          tagName: prog.tagName,
          wrapHidden: wrap.hidden,
          inHeader: Boolean(header && header.contains(wrap)),
          inStripRow: Boolean(stripRow && stripRow.contains(wrap)),
          inStatusBar: Boolean(statusBar && statusBar.contains(wrap)),
          inScroll: Boolean(scroll && scroll.contains(wrap)),
          hasDemo: prog.hasAttribute('demo'),
          ariaLabel: box?.getAttribute('aria-label') || '',
          ariaValueNow: box?.getAttribute('aria-valuenow') || '',
          pctText: initialSnap.pctText,
          pctFontFamily: pctCs?.fontFamily || '',
          pctFontStyle: pctCs?.fontStyle || '',
          pctFontWeight: pctCs?.fontWeight || '',
          shadowStyles: prog.shadowRoot?.querySelectorAll('style').length ?? -1,
          adoptedSheets: prog.shadowRoot?.adoptedStyleSheets?.length ?? 0,
          headStyles: document.querySelectorAll('head style').length,
          running: window.SakugaFX.isRunning,
          activeFrames: window.SakugaFX.activeFrames,
          canvases: document.querySelectorAll('canvas.sakuga-fx').length,
          hostWidth: initialSnap.hostRect.width,
          barWidth: initialSnap.barRect ? initialSnap.barRect.width : 0,
          overflow: document.documentElement.scrollWidth - window.innerWidth,
          calm: window.SakugaFX.calm,
          at0,
          at45,
          atDone,
        };
      })()`);

      const rectsOverlap = (a, b, tol = 0.5) => (
        Boolean(a && b) &&
        a.left < b.right - tol &&
        a.right > b.left + tol &&
        a.top < b.bottom - tol &&
        a.bottom > b.top + tol
      );
      const assertCompactInlineGeometry = (snap, label, { expectSameRow, expectExact280 }) => {
        if (expectSameRow) {
          assert.ok(snap.wrapRect.height > 0 && snap.wrapRect.height <= Math.max(40, snap.panelsRect.height + 1), `${label}: same-row #phase-progress-wrap (${snap.wrapRect.height}px) must not expand status bar beyond #phase-panels (${snap.panelsRect.height}px)`);
        } else {
          assert.ok(snap.wrapRect.height > 0 && snap.wrapRect.height <= 40, `${label}: wrapped #phase-progress-wrap height must be compact <=40px, got ${snap.wrapRect.height}`);
        }
        assert.ok(snap.hostRect.height > 0 && snap.hostRect.height <= 32, `${label}: #phase-progress host height must be <=32px, got ${snap.hostRect.height}`);
        if (expectExact280) {
          assert.ok(Math.abs(snap.hostRect.width - 280) <= 2, `${label}: expected default 280px host width, got ${snap.hostRect.width}`);
        } else {
          assert.ok(snap.hostRect.width <= 280 + 1 && snap.hostRect.width >= 200, `${label}: host width must cap to space (<=280px), got ${snap.hostRect.width}`);
        }
        // Bar and label side by side on a single horizontal row without overlap or text clipping
        const barMidY = snap.barRect.top + snap.barRect.height / 2;
        const pctMidY = snap.pctRect.top + snap.pctRect.height / 2;
        assert.ok(Math.abs(barMidY - pctMidY) <= 4, `${label}: bar (${barMidY}) and label (${pctMidY}) must sit on the same row`);
        assert.ok(snap.pctRect.left >= snap.barRect.right - 0.5, `${label}: label must sit to the right of bar`);
        assert.ok(snap.barRect.width >= 100, `${label}: bar width must stay legible (>=100px), got ${snap.barRect.width}`);
        assert.equal(rectsOverlap(snap.barRect, snap.pctRect), false, `${label}: bar and label must not overlap`);
        assert.ok(snap.pctScrollW <= snap.pctClientW + 1, `${label}: label '${snap.pctText}' must not clip (${snap.pctScrollW} vs ${snap.pctClientW})`);
        // Containment and non-overlap with status content, rerun button, tabs, and reader scroll
        assert.ok(snap.wrapRect.left >= snap.statusBarRect.left - 1 && snap.wrapRect.right <= snap.statusBarRect.right + 1, `${label}: progress wrap must fit inside #phase-status-bar`);
        assert.equal(rectsOverlap(snap.wrapRect, snap.panelsRect), false, `${label}: progress wrap must not overlap #phase-panels`);
        assert.equal(rectsOverlap(snap.wrapRect, snap.rerunRect), false, `${label}: progress wrap must not overlap rerun button`);
        assert.equal(rectsOverlap(snap.wrapRect, snap.stripRect), false, `${label}: progress wrap must not overlap #phase-strip`);
        assert.equal(rectsOverlap(snap.wrapRect, snap.scrollRect), false, `${label}: progress wrap must not overlap #reader-scroll`);
        assert.ok(snap.rerunRect && snap.rerunRect.width >= 24 && snap.rerunRect.height >= 24, `${label}: rerun button must stay usable`);
        if (expectSameRow) {
          assert.ok(snap.wrapRect.left >= snap.panelsRect.right - 1, `${label}: progress wrap must sit alongside #phase-panels on wide viewport`);
          assert.ok(snap.wrapRect.top < snap.panelsRect.bottom && snap.wrapRect.bottom > snap.panelsRect.top, `${label}: progress wrap must share vertical row with #phase-panels`);
        } else {
          assert.ok(snap.wrapRect.top >= snap.panelsRect.bottom - 1, `${label}: progress wrap must sit cleanly below #phase-panels on narrow viewport`);
          assert.ok(Math.abs(snap.wrapRect.left - snap.panelsRect.left) <= 2, `${label}: wrapped progress rail must sit flush-left with status content`);
        }
      };

      assert.equal(idle.tagName, "SAKUGA-PROGRESS");
      assert.equal(idle.wrapHidden, false, "#phase-progress-wrap must be visible for loaded project");
      assert.equal(idle.inHeader, true, "#phase-progress-wrap must live inside #reader-header");
      assert.equal(idle.inStripRow, true, "#phase-progress-wrap must live inside #phase-strip-row");
      assert.equal(idle.inStatusBar, true, "#phase-progress-wrap must share #phase-status-bar with phase status");
      assert.equal(idle.inScroll, false, "#phase-progress-wrap must NOT live inside #reader-scroll");
      assert.equal(idle.hasDemo, false, "#phase-progress must never have demo attribute");
      assert.ok(idle.ariaLabel.startsWith("Tiến độ bước "), `Expected Vietnamese screen-reader label, got: ${idle.ariaLabel}`);
      assert.ok(idle.pctFontFamily.split(",")[0].trim().replace(/^['"]|['"]$/g, "") === "Nunito", `Expected Nunito font on progress label, got ${idle.pctFontFamily}`);
      assert.equal(idle.pctFontStyle, "italic");
      assert.equal(idle.pctFontWeight, "900");
      assert.equal(idle.shadowStyles, 0, "Zero inline <style> inside sakuga-progress shadowRoot");
      assert.equal(idle.adoptedSheets, 1, "Upstream sakuga-progress must use adoptedStyleSheets");
      assert.equal(idle.headStyles, 0, "Zero inline <style> in <head>");
      assert.equal(idle.running, false, "Idle startup must have 0 RAF loops");
      assert.equal(idle.activeFrames, 0, "Idle startup must have 0 active frames");
      assert.equal(idle.canvases, 0, "Idle startup must create 0 overlay canvases");
      assert.ok(Math.abs(idle.hostWidth - 280) <= 2, `Expected default 280px width on desktop, got ${idle.hostWidth}`);
      assert.ok(idle.overflow <= 1, `Desktop overflow must be <= 1px, got ${idle.overflow}`);
      assert.equal(idle.calm, reducedMotion);
      assert.equal(idle.at0.pctText, "0%");
      assert.equal(idle.at45.pctText, "45%");
      assert.equal(idle.atDone.pctText, "Hoàn tất ✓");
      assertCompactInlineGeometry(idle.at0, "desktop-1440-0%", { expectSameRow: true, expectExact280: true });
      assertCompactInlineGeometry(idle.at45, "desktop-1440-45%", { expectSameRow: true, expectExact280: true });
      assertCompactInlineGeometry(idle.atDone, "desktop-1440-done", { expectSameRow: true, expectExact280: true });
      // Zero layout jump across 0%, 45%, and long 'Hoàn tất ✓'
      for (const [label, cmp] of [["45%", idle.at45], ["Hoàn tất ✓", idle.atDone]]) {
        assert.ok(Math.abs(cmp.headerRect.height - idle.at0.headerRect.height) <= 1, `Header height jumped on ${label}`);
        assert.ok(Math.abs(cmp.statusBarRect.height - idle.at0.statusBarRect.height) <= 1, `Status bar height jumped on ${label}`);
        assert.ok(Math.abs(cmp.wrapRect.height - idle.at0.wrapRect.height) <= 1, `Wrap height jumped on ${label}`);
        assert.ok(Math.abs(cmp.hostRect.width - idle.at0.hostRect.width) <= 1, `Host width jumped on ${label}`);
        assert.ok(Math.abs(cmp.barRect.width - idle.at0.barRect.width) <= 1, `Bar width jumped on ${label}`);
        assert.ok(Math.abs(cmp.pctRect.width - idle.at0.pctRect.width) <= 1, `Label width jumped on ${label}`);
      }

      // 1b) Switching across all 5 phase tabs keeps the SINGLE persistent #phase-progress node intact (no reparent/recreate)
      const tabStability = await session.evalJs(`(() => {
        const strip = document.getElementById('phase-strip');
        const initialProg = document.getElementById('phase-progress');
        const initialWrap = document.getElementById('phase-progress-wrap');
        const seenLabels = [];
        let sameNodes = true;
        for (let i = 0; i < 5; i++) {
          strip.selected = i;
          strip.dispatchEvent(new CustomEvent('change', { bubbles: true, detail: { index: i, value: strip.value } }));
          if (document.getElementById('phase-progress') !== initialProg || document.getElementById('phase-progress-wrap') !== initialWrap) {
            sameNodes = false;
          }
          seenLabels.push(initialProg.getAttribute('label') || '');
        }
        strip.selected = 0;
        strip.dispatchEvent(new CustomEvent('change', { bubbles: true, detail: { index: 0, value: strip.value } }));
        return { sameNodes, count: document.querySelectorAll('#phase-progress').length, seenLabels };
      })()`);
      assert.equal(tabStability.sameNodes, true, "#phase-progress and #phase-progress-wrap must remain stable single DOM nodes across all 5 phases");
      assert.equal(tabStability.count, 1, "Must keep exactly one #phase-progress host");
      assert.equal(new Set(tabStability.seenLabels).size, 5, `Expected 5 distinct Vietnamese phase progress labels, got ${JSON.stringify(tabStability.seenLabels)}`);

      // 2) Public native semantics: .reset() + .set(1, true) repeated delivers EXACTLY 1 sakuga:done per cycle
      const instantProbe = await session.evalJs(`(() => {
        const prog = document.getElementById('phase-progress');
        let doneCount = 0;
        const onDone = () => { doneCount += 1; };
        prog.addEventListener('sakuga:done', onDone);

        const prevPaused = window.SakugaFX.paused;
        window.SakugaFX.paused = true;

        // Cycle 1: reset -> set(1, true) -> advance 1 frame -> duplicate set(1, true)
        prog.reset();
        prog.set(1, true);
        if (!window.SakugaFX.calm) window.SakugaFX.advance(1 / 60);
        const afterCycle1 = doneCount;
        const doneProp1 = prog.done;
        // Repeated set(1, true) without reset must NOT re-emit
        prog.set(1, true);
        if (!window.SakugaFX.calm) window.SakugaFX.advance(1 / 60);
        const afterDup = doneCount;

        // Cycle 2: reset -> set(1, true) -> delivers 1 more sakuga:done
        prog.reset();
        prog.set(1, true);
        if (!window.SakugaFX.calm) window.SakugaFX.advance(1 / 60);
        const afterCycle2 = doneCount;
        const doneProp2 = prog.done;

        // Quiet historical snapshot via private helper emits 0 sakuga:done and leaves 0 RAF
        prog.reset();
        window.SakugaFX.setProgressSnapshot(prog, 1);
        if (!window.SakugaFX.calm) window.SakugaFX.advance(1 / 60);
        const afterQuiet = doneCount;
        const quietDone = prog.done;
        const quietValueNow = prog.shadowRoot.querySelector('.prog').getAttribute('aria-valuenow');
        const quietActiveFrames = window.SakugaFX.activeFrames;

        prog.removeEventListener('sakuga:done', onDone);
        prog.reset();
        window.SakugaFX.paused = prevPaused;

        return {
          afterCycle1,
          doneProp1,
          afterDup,
          afterCycle2,
          doneProp2,
          afterQuiet,
          quietDone,
          quietValueNow,
          quietActiveFrames,
        };
      })()`);

      assert.equal(instantProbe.afterCycle1, 1, "reset() + set(1, true) must deliver exactly 1 sakuga:done");
      assert.equal(instantProbe.doneProp1, true);
      assert.equal(instantProbe.afterDup, 1, "Repeated set(1, true) without reset must not fire duplicate sakuga:done");
      assert.equal(instantProbe.afterCycle2, 2, "Second reset() + set(1, true) must deliver exactly 1 more sakuga:done");
      assert.equal(instantProbe.doneProp2, true);
      assert.equal(instantProbe.afterQuiet, 2, "Quiet historical snapshot must NOT emit sakuga:done");
      assert.equal(instantProbe.quietDone, true);
      assert.equal(instantProbe.quietValueNow, "100");
      assert.equal(instantProbe.quietActiveFrames, 0);

      // 3) Re-entrant sakuga:done listener switching phase & calling reset() must NOT let old frame overwrite new tab with 100%
      const reentrant = await session.evalJs(`(() => {
        const prog = document.getElementById('phase-progress');
        let fired = 0;
        const onDone = () => {
          fired += 1;
          prog.reset();
        };
        prog.addEventListener('sakuga:done', onDone);
        window.SakugaFX.paused = true;
        prog.reset();
        prog.set(1, true);
        if (!window.SakugaFX.calm) window.SakugaFX.advance(1 / 60);
        const box = prog.shadowRoot.querySelector('.prog');
        const pct = prog.shadowRoot.querySelector('.pct');
        const res = {
          fired,
          done: prog.done,
          value: prog.value,
          ariaValueNow: box.getAttribute('aria-valuenow'),
          vVar: box.style.getPropertyValue('--v'),
          pctText: pct.textContent.trim(),
          activeFrames: window.SakugaFX.activeFrames,
        };
        prog.removeEventListener('sakuga:done', onDone);
        window.SakugaFX.paused = false;
        return res;
      })()`);

      assert.equal(reentrant.fired, 1, "Re-entrant sakuga:done must fire once");
      assert.equal(reentrant.done, false, "Reset inside sakuga:done must clear done");
      assert.equal(reentrant.value, 0, "Reset inside sakuga:done must keep value at 0");
      assert.equal(reentrant.ariaValueNow, "0", "Old frame must NOT overwrite new tab aria-valuenow with 100");
      assert.equal(reentrant.vVar, "0", "Old frame must NOT overwrite new tab --v with 1");
      assert.equal(reentrant.pctText, "0%", "Old frame must NOT overwrite new tab badge with 100%");
      assert.equal(reentrant.activeFrames, 0, "Reset inside sakuga:done must sleep cleanly");

      if (!reducedMotion) {
        // 4) Live ride (0 -> 0.4 -> 1) paints real pixels on single shared fixed canvas, fires sakuga:done once, settles to sleep
        const liveRide = await session.evalJs(`(() => {
          const prog = document.getElementById('phase-progress');
          let doneCount = 0;
          const onDone = () => { doneCount += 1; };
          prog.addEventListener('sakuga:done', onDone);
          window.SakugaFX.paused = true;

          prog.reset();
          prog.set(0.4);
          let peakMidPixels = 0;
          for (let i = 0; i < 40; i++) {
            window.SakugaFX.advance(1 / 60);
            const c = window.SakugaFX.canvas;
            if (c && c.width > 0 && c.height > 0) {
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              let nz = 0;
              for (let k = 3; k < d.length; k += 4) if (d[k] > 0) nz += 1;
              if (nz > peakMidPixels) peakMidPixels = nz;
            }
          }
          const doneAtMid = doneCount;

          prog.set(1);
          let peakEndPixels = 0;
          let peakBackCanvases = 0;
          for (let i = 0; i < 240; i++) {
            window.SakugaFX.advance(1 / 60);
            peakBackCanvases = Math.max(peakBackCanvases, prog.shadowRoot.querySelectorAll('canvas.back').length);
            const c = window.SakugaFX.canvas;
            if (c && c.width > 0 && c.height > 0 && i < 90) {
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              let nz = 0;
              for (let k = 3; k < d.length; k += 4) if (d[k] > 0) nz += 1;
              if (nz > peakEndPixels) peakEndPixels = nz;
            }
          }
          const canvasesAfter = document.querySelectorAll('canvas.sakuga-fx').length;
          const backAfter = prog.shadowRoot.querySelectorAll('canvas.back').length;
          const framesAfter = window.SakugaFX.activeFrames;
          const activeAfter = window.SakugaFX.activeCount;
          prog.removeEventListener('sakuga:done', onDone);
          window.SakugaFX.paused = false;
          return {
            doneAtMid,
            doneCount,
            peakMidPixels,
            peakEndPixels,
            peakBackCanvases,
            canvasesAfter,
            backAfter,
            framesAfter,
            activeAfter,
            isRunningAfter: window.SakugaFX.isRunning,
          };
        })()`);

        assert.equal(liveRide.doneAtMid, 0, "Mid-progress 0.4 must not emit sakuga:done");
        assert.equal(liveRide.doneCount, 1, "Live ride to 1.0 must emit sakuga:done exactly once");
        assert.ok(liveRide.peakMidPixels > 100, `Expected painted storm cloud/ground pixels at 0.4, got ${liveRide.peakMidPixels}`);
        assert.ok(liveRide.peakEndPixels > 100, `Expected painted burst/don/check pixels at 1.0, got ${liveRide.peakEndPixels}`);
        assert.equal(liveRide.peakBackCanvases, 1, "Back layer canvas should appear lazily for completion burst");
        assert.equal(liveRide.canvasesAfter, 1, "Must keep exactly one shared fixed overlay canvas");
        assert.equal(liveRide.backAfter, 0, "Back layer canvas must be removed after burst settles");
        assert.equal(liveRide.framesAfter, 0, "Must sleep (0 active frames) after completion settles");
        assert.equal(liveRide.activeAfter, 0, "Must have 0 active persistent entries after completion settles");
        assert.equal(liveRide.isRunningAfter, false, "Engine must not stay running after settle");

        // 5) Deterministic real-pixel containment check during live movement (50% gogo+cloud AND 100% don+burst+check)
        //    plus sustained mid-run check + modal <dialog> & hidden wrapper occlusion
        const measureCompactFxContainment = () => session.evalJs(`(() => {
          const prog = document.getElementById('phase-progress');
          const wrap = document.getElementById('phase-progress-wrap');
          const bar = prog.shadowRoot.querySelector('.bar');
          const pct = prog.shadowRoot.querySelector('.pct');
          const strip = document.getElementById('phase-strip');
          const panels = document.getElementById('phase-panels');
          const scroll = document.getElementById('reader-scroll');
          const sampleRegions = () => {
            // The percentage label moves during the completion animation.
            const wr = wrap.getBoundingClientRect();
            const br = bar.getBoundingClientRect();
            const pr = pct.getBoundingClientRect();
            const lane = {
              left: Math.max(wr.left, br.left - 2),
              top: Math.min(wr.top, br.top),
              right: Math.min(wr.right, pr.left - 2),
              bottom: Math.max(wr.bottom, br.bottom),
            };
            const c = window.SakugaFX.canvas;
            const countInRect = (rect) => {
              if (!c || c.width <= 0 || c.height <= 0 || !rect) return 0;
              const sx = c.width / Math.max(1, window.innerWidth);
              const sy = c.height / Math.max(1, window.innerHeight);
              const x0 = Math.max(0, Math.floor(rect.left * sx));
              const y0 = Math.max(0, Math.floor(rect.top * sy));
              const x1 = Math.min(c.width, Math.ceil(rect.right * sx));
              const y1 = Math.min(c.height, Math.ceil(rect.bottom * sy));
              if (x1 <= x0 || y1 <= y0) return 0;
              const d = c.getContext('2d').getImageData(x0, y0, x1 - x0, y1 - y0).data;
              let nz = 0;
              for (let k = 3; k < d.length; k += 4) if (d[k] > 0) nz += 1;
              return nz;
            };
            let total = 0;
            let inLane = 0;
            let outsideLane = 0;
            if (c && c.width > 0 && c.height > 0) {
              const sx = c.width / Math.max(1, window.innerWidth);
              const sy = c.height / Math.max(1, window.innerHeight);
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              for (let y = 0; y < c.height; y++) {
                const cy = y / sy;
                for (let x = 0; x < c.width; x++) {
                  if (d[(y * c.width + x) * 4 + 3] > 0) {
                    const cx = x / sx;
                    total += 1;
                    if (cx >= lane.left - 1 && cx <= lane.right + 1 && cy >= lane.top - 1 && cy <= lane.bottom + 1) {
                      inLane += 1;
                    } else {
                      outsideLane += 1;
                    }
                  }
                }
              }
            }
            return {
              total,
              inLane,
              outsideLane,
              inTabs: countInRect(strip.getBoundingClientRect()),
              inPanels: countInRect(panels.getBoundingClientRect()),
              inPct: countInRect(pct.getBoundingClientRect()),
              inReader: countInRect(scroll.getBoundingClientRect()),
            };
          };

          window.SakugaFX.clear();
          window.SakugaFX.paused = true;
          prog.reset();
          prog.set(0.5);
          // Intermediate movement hit: gogo + rolling storm cloud + puffs/lines active
          for (let i = 0; i < 42; i++) window.SakugaFX.advance(1 / 60);
          const midActive = sampleRegions();

          // Sustained stall at 50% after transient gogo/puffs expire
          for (let i = 0; i < 220; i++) window.SakugaFX.advance(1 / 60);
          const midSustained = sampleRegions();

          // Completion hit: burst + shards + puffs + don + check active
          prog.set(1);
          for (let i = 0; i < 180 && !prog.done; i++) window.SakugaFX.advance(1 / 60);
          for (let i = 0; i < 10; i++) window.SakugaFX.advance(1 / 60);
          const doneHit = sampleRegions();

          // Settle cleanly
          for (let i = 0; i < 180; i++) window.SakugaFX.advance(1 / 60);
          const afterSettle = sampleRegions();
          prog.reset();
          window.SakugaFX.paused = false;
          return { midActive, midSustained, doneHit, afterSettle };
        })()`);

        const assertContainedFx = (probe, label) => {
          for (const [phase, snap, minInk] of [
            ["mid-active (50% gogo+cloud)", probe.midActive, 500],
            ["mid-sustained (50% cloud)", probe.midSustained, 150],
            ["completion-hit (100% don+burst+check)", probe.doneHit, 500],
          ]) {
            assert.ok(snap.inLane >= minInk, `${label} ${phase}: expected >=${minInk} visible in-lane pixels, got ${snap.inLane}`);
            assert.equal(snap.outsideLane, 0, `${label} ${phase}: progress FX must paint 0 pixels outside its compact lane, got ${snap.outsideLane}`);
            assert.equal(snap.inTabs, 0, `${label} ${phase}: progress FX must paint 0 pixels over #phase-strip tabs`);
            assert.equal(snap.inPanels, 0, `${label} ${phase}: progress FX must paint 0 pixels over #phase-panels status/rerun`);
            assert.equal(snap.inPct, 0, `${label} ${phase}: progress FX must paint 0 pixels over percentage/done badge`);
            assert.equal(snap.inReader, 0, `${label} ${phase}: progress FX must paint 0 pixels over #reader-scroll`);
          }
          assert.equal(probe.afterSettle.total, 0, `${label}: canvas must clear to 0 pixels after settle`);
        };

        const desktopFxContainment = await measureCompactFxContainment();
        assertContainedFx(desktopFxContainment, "desktop-1440");

        const occlusion = await session.evalJs(`(() => {
          const prog = document.getElementById('phase-progress');
          const wrap = document.getElementById('phase-progress-wrap');
          const dlg = document.getElementById('create-dialog');
          const studio = document.getElementById('studio');
          const settingsPage = document.getElementById('settings-page');
          const sampleFullVp = () => {
            const c = window.SakugaFX.canvas;
            if (!c || c.width <= 0 || c.height <= 0) return 0;
            const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
            let nz = 0;
            for (let k = 3; k < d.length; k += 4) if (d[k] > 0) nz += 1;
            return nz;
          };

          window.SakugaFX.clear();
          window.SakugaFX.paused = true;
          prog.reset();
          prog.set(0.5);
          dlg.showModal();
          for (let i = 0; i < 10; i++) window.SakugaFX.advance(1 / 60);
          const paintedOverDialog = sampleFullVp();
          dlg.close();

          prog.reset();
          if (studio) studio.hidden = true;
          if (settingsPage) settingsPage.hidden = false;
          prog.set(0.5);
          for (let i = 0; i < 10; i++) window.SakugaFX.advance(1 / 60);
          const paintedBehindSettingsPage = sampleFullVp();
          if (settingsPage) settingsPage.hidden = true;
          if (studio) studio.hidden = false;

          prog.reset();
          wrap.hidden = true;
          prog.set(0.5);
          for (let i = 0; i < 10; i++) window.SakugaFX.advance(1 / 60);
          const paintedWhileHidden = sampleFullVp();
          wrap.hidden = false;

          prog.reset();
          window.SakugaFX.paused = false;
          return {
            dialogTag: dlg ? dlg.tagName : null,
            paintedOverDialog,
            paintedBehindSettingsPage,
            paintedWhileHidden,
          };
        })()`);
        assert.equal(occlusion.dialogTag, "DIALOG", "Modal occlusion check must target a real <dialog>");
        assert.equal(occlusion.paintedOverDialog, 0, "Occluded progress behind open <dialog> must paint 0 pixels");
        assert.equal(occlusion.paintedBehindSettingsPage, 0, "Hidden studio progress behind dedicated #settings-page must paint 0 pixels");
        assert.equal(occlusion.paintedWhileHidden, 0, "Hidden progress wrapper must paint 0 pixels (never at 0,0)");
      }

      // 6) Responsive compact geometry + long Vietnamese phase detail + 'Hoàn tất ✓' + drawer occlusion
      //    across Tablet 960px, Phone 390px, and Small Phone 320px
      await session.evalJs(`(() => {
        const prog = document.getElementById('phase-progress');
        window.SakugaFX.setProgressSnapshot(prog, 1);
        const activePanel = Array.from(document.querySelectorAll('#phase-panels .phase-panel')).find((el) => !el.hidden);
        const detail = activePanel?.querySelector('.phase-panel-detail');
        if (detail) {
          detail.textContent = 'Cần hoàn tất bước dịch kịch bản cho toàn bộ chương đã chọn trước khi tự động gán giọng đọc cục bộ cho từng nhân vật.';
        }
      })()`);

      const measureViewportState = () => session.evalJs(`(() => {
        const statusBar = document.getElementById('phase-status-bar');
        const panels = document.getElementById('phase-panels');
        const activePanel = Array.from(document.querySelectorAll('#phase-panels .phase-panel')).find((el) => !el.hidden) || null;
        const rerunBtn = activePanel?.querySelector('.phase-panel-rerun-btn') || null;
        const strip = document.getElementById('phase-strip');
        const scroll = document.getElementById('reader-scroll');
        const dock = document.getElementById('listening-dock');
        const wrap = document.getElementById('phase-progress-wrap');
        const prog = document.getElementById('phase-progress');
        const bar = prog.shadowRoot.querySelector('.bar');
        const pct = prog.shadowRoot.querySelector('.pct');
        const pickRect = (el) => {
          if (!el) return null;
          const r = el.getBoundingClientRect();
          return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
        };
        return {
          statusBarRect: pickRect(statusBar),
          panelsRect: pickRect(panels),
          rerunRect: pickRect(rerunBtn),
          stripRect: pickRect(strip),
          scrollRect: pickRect(scroll),
          wrapRect: pickRect(wrap),
          hostRect: pickRect(prog),
          barRect: pickRect(bar),
          pctRect: pickRect(pct),
          pctText: pct.textContent.trim(),
          pctScrollW: pct.scrollWidth,
          pctClientW: pct.clientWidth,
          stripHeight: strip.getBoundingClientRect().height,
          dockHeight: dock.getBoundingClientRect().height,
          overflow: document.documentElement.scrollWidth - window.innerWidth,
        };
      })()`);

      const probeDrawerOcclusion = (triggerId, drawerId) => session.evalJs(`(() => {
        const prog = document.getElementById('phase-progress');
        const trigger = document.getElementById(${JSON.stringify(triggerId)});
        const drawer = document.getElementById(${JSON.stringify(drawerId)});
        trigger.click();
        const drawerOpened = drawer.classList.contains('is-drawer-open');
        let painted = 0;
        if (!window.SakugaFX.calm) {
          // Clear the opener <sakuga-action>'s own click burst so we isolate #phase-progress pixels
          window.SakugaFX.clear();
          window.SakugaFX.paused = true;
          prog.reset();
          prog.set(0.5);
          for (let i = 0; i < 45; i++) window.SakugaFX.advance(1 / 60);
          const c = window.SakugaFX.canvas;
          if (c && c.width > 0 && c.height > 0) {
            const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
            for (let k = 3; k < d.length; k += 4) if (d[k] > 0) painted += 1;
          }
          prog.reset();
          window.SakugaFX.paused = false;
        }
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
        const drawerClosed = !drawer.classList.contains('is-drawer-open');
        window.SakugaFX.setProgressSnapshot(prog, 1);
        return { drawerOpened, drawerClosed, painted };
      })()`);

      // Tablet 960x600: same row, 280px host, 0px overflow, output drawer occludes live progress
      await session.setViewport({ width: 960, height: 600, deviceScaleFactor: 1, mobile: false });
      await session.waitFor(`window.innerWidth === 960 && document.getElementById('output-toggle-btn').getBoundingClientRect().width > 0`, { timeoutMs: 5000, label: "tablet 960px layout" });
      const tablet960 = await measureViewportState();
      assert.equal(tablet960.pctText, "Hoàn tất ✓");
      assertCompactInlineGeometry(tablet960, "tablet-960-done", { expectSameRow: true, expectExact280: true });
      assert.ok(tablet960.overflow <= 1, `Tablet 960px overflow must be <= 1px, got ${tablet960.overflow}`);
      const tabletDrawer = await probeDrawerOcclusion("output-toggle-btn", "output-pane");
      assert.equal(tabletDrawer.drawerOpened, true, "Tablet output drawer must open");
      assert.equal(tabletDrawer.drawerClosed, true, "Tablet output drawer must close on Escape");
      assert.equal(tabletDrawer.painted, 0, "Open tablet output drawer must suppress progress canvas overlay");

      // Phone 390x844: slim wrapped line flush to status content, 280px host, 0px overflow, library drawer occludes live progress
      await session.setViewport({ width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
      await session.waitFor(`window.innerWidth === 390 && document.getElementById('rail-toggle-btn').getBoundingClientRect().width > 0`, { timeoutMs: 5000, label: "phone 390px layout" });
      const mobile = await measureViewportState();
      assert.equal(mobile.pctText, "Hoàn tất ✓");
      assertCompactInlineGeometry(mobile, "phone-390-done", { expectSameRow: false, expectExact280: true });
      assert.ok(mobile.stripHeight > 0, "Phase tabs must stay visible on 390px viewport");
      assert.ok(mobile.dockHeight > 0, "Listening dock must stay visible on 390px viewport");
      assert.ok(mobile.overflow <= 1, `390px viewport overflow must be <= 1px, got ${mobile.overflow}`);
      if (!reducedMotion) {
        // Real-pixel in-lane containment check on phone 390px at intermediate 50% (gogo+cloud) & 100% completion (don+burst+check)
        const phoneFxContainment = await session.evalJs(`(() => {
          const prog = document.getElementById('phase-progress');
          const wrap = document.getElementById('phase-progress-wrap');
          const bar = prog.shadowRoot.querySelector('.bar');
          const pct = prog.shadowRoot.querySelector('.pct');
          const strip = document.getElementById('phase-strip');
          const panels = document.getElementById('phase-panels');
          const scroll = document.getElementById('reader-scroll');
          const sampleRegions = () => {
            // The percentage label moves during the completion animation.
            const wr = wrap.getBoundingClientRect();
            const br = bar.getBoundingClientRect();
            const pr = pct.getBoundingClientRect();
            const lane = {
              left: Math.max(wr.left, br.left - 2),
              top: Math.min(wr.top, br.top),
              right: Math.min(wr.right, pr.left - 2),
              bottom: Math.max(wr.bottom, br.bottom),
            };
            const c = window.SakugaFX.canvas;
            const countInRect = (rect) => {
              if (!c || c.width <= 0 || c.height <= 0 || !rect) return 0;
              const sx = c.width / Math.max(1, window.innerWidth);
              const sy = c.height / Math.max(1, window.innerHeight);
              const x0 = Math.max(0, Math.floor(rect.left * sx));
              const y0 = Math.max(0, Math.floor(rect.top * sy));
              const x1 = Math.min(c.width, Math.ceil(rect.right * sx));
              const y1 = Math.min(c.height, Math.ceil(rect.bottom * sy));
              if (x1 <= x0 || y1 <= y0) return 0;
              const d = c.getContext('2d').getImageData(x0, y0, x1 - x0, y1 - y0).data;
              let nz = 0;
              for (let k = 3; k < d.length; k += 4) if (d[k] > 0) nz += 1;
              return nz;
            };
            let total = 0;
            let inLane = 0;
            let outsideLane = 0;
            if (c && c.width > 0 && c.height > 0) {
              const sx = c.width / Math.max(1, window.innerWidth);
              const sy = c.height / Math.max(1, window.innerHeight);
              const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
              for (let y = 0; y < c.height; y++) {
                const cy = y / sy;
                for (let x = 0; x < c.width; x++) {
                  if (d[(y * c.width + x) * 4 + 3] > 0) {
                    const cx = x / sx;
                    total += 1;
                    if (cx >= lane.left - 1 && cx <= lane.right + 1 && cy >= lane.top - 1 && cy <= lane.bottom + 1) {
                      inLane += 1;
                    } else {
                      outsideLane += 1;
                    }
                  }
                }
              }
            }
            return {
              total,
              inLane,
              outsideLane,
              inTabs: countInRect(strip.getBoundingClientRect()),
              inPanels: countInRect(panels.getBoundingClientRect()),
              inPct: countInRect(pct.getBoundingClientRect()),
              inReader: countInRect(scroll.getBoundingClientRect()),
            };
          };
          window.SakugaFX.clear();
          window.SakugaFX.paused = true;
          prog.reset();
          prog.set(0.5);
          for (let i = 0; i < 42; i++) window.SakugaFX.advance(1 / 60);
          const midActive = sampleRegions();
          prog.set(1);
          for (let i = 0; i < 180 && !prog.done; i++) window.SakugaFX.advance(1 / 60);
          for (let i = 0; i < 10; i++) window.SakugaFX.advance(1 / 60);
          const doneHit = sampleRegions();
          for (let i = 0; i < 180; i++) window.SakugaFX.advance(1 / 60);
          const afterSettle = sampleRegions();
          window.SakugaFX.paused = false;
          window.SakugaFX.setProgressSnapshot(prog, 1);
          return { midActive, doneHit, afterSettle };
        })()`);
        for (const [phase, snap] of [["mid-active (50%)", phoneFxContainment.midActive], ["completion-hit (100%)", phoneFxContainment.doneHit]]) {
          assert.ok(snap.inLane >= 400, `phone-390 ${phase}: expected >=400 visible in-lane pixels, got ${snap.inLane}`);
          assert.equal(snap.outsideLane, 0, `phone-390 ${phase}: progress FX must paint 0 pixels outside lane, got ${snap.outsideLane}`);
          assert.equal(snap.inTabs, 0, `phone-390 ${phase}: progress FX must paint 0 pixels over #phase-strip tabs`);
          assert.equal(snap.inPanels, 0, `phone-390 ${phase}: progress FX must paint 0 pixels over #phase-panels`);
          assert.equal(snap.inPct, 0, `phone-390 ${phase}: progress FX must paint 0 pixels over percentage/done badge`);
          assert.equal(snap.inReader, 0, `phone-390 ${phase}: progress FX must paint 0 pixels over #reader-scroll`);
        }
        assert.equal(phoneFxContainment.afterSettle.total, 0, "phone-390: canvas must clear to 0 pixels after settle");
      }
      const mobileDrawer = await probeDrawerOcclusion("rail-toggle-btn", "library-drawer");
      assert.equal(mobileDrawer.drawerOpened, true, "Mobile library drawer must open");
      assert.equal(mobileDrawer.drawerClosed, true, "Mobile library drawer must close on Escape");
      assert.equal(mobileDrawer.painted, 0, "Open mobile library drawer must suppress progress canvas overlay");

      // Small Phone 320x640: host width capped cleanly to available space, side-by-side bar & 'Hoàn tất ✓', 0px overflow
      await session.setViewport({ width: 320, height: 640, deviceScaleFactor: 1, mobile: true });
      await session.waitFor(`window.innerWidth === 320`, { timeoutMs: 5000, label: "phone 320px layout" });
      const mobile320 = await measureViewportState();
      assert.equal(mobile320.pctText, "Hoàn tất ✓");
      assertCompactInlineGeometry(mobile320, "phone-320-done", { expectSameRow: false, expectExact280: false });
      assert.ok(mobile320.stripHeight > 0, "Phase tabs must stay visible on 320px viewport");
      assert.ok(mobile320.dockHeight > 0, "Listening dock must stay visible on 320px viewport");
      assert.ok(mobile320.overflow <= 1, `320px viewport overflow must be <= 1px, got ${mobile320.overflow}`);

      session.assertNoErrors(modeLabel);
    },
  );
}

await runProgressBrowserCheck({ reducedMotion: false });
await runProgressBrowserCheck({ reducedMotion: true });
console.log("SAKUGA_PROGRESS_BROWSER_OK");
