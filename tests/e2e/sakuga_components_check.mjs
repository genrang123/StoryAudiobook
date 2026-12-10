// Real Chromium/Edge CDP E2E verification for all 9 StoryAudiobook Sakuga Web Components
// hosted on /assets/components/demo.html under strict `style-src 'self'` CSP.

import assert from "node:assert/strict";
import { withBrowserSession } from "./cdp_harness.mjs";

const [chromeBin, baseUrl, artifactDir = ""] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function dispatchMouseClick(session, x, y) {
  await session.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, button: "none", buttons: 0 });
  await session.send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", buttons: 1, clickCount: 1 });
  await sleep(30);
  await session.send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", buttons: 0, clickCount: 1 });
}

async function dispatchMouseDrag(session, x0, y0, x1, y1) {
  await session.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: x0, y: y0, button: "none", buttons: 0 });
  await session.send("Input.dispatchMouseEvent", { type: "mousePressed", x: x0, y: y0, button: "left", buttons: 1, clickCount: 1 });
  for (let i = 1; i <= 6; i += 1) {
    const t = i / 6;
    await sleep(10);
    await session.send("Input.dispatchMouseEvent", {
      type: "mouseMoved",
      x: x0 + (x1 - x0) * t,
      y: y0 + (y1 - y0) * t,
      button: "left",
      buttons: 1,
    });
  }
  await session.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: x1, y: y1, button: "left", buttons: 0, clickCount: 1 });
}

async function dispatchTouchDrag(session, x0, y0, x1, y1) {
  await session.send("Input.dispatchTouchEvent", {
    type: "touchStart",
    touchPoints: [{ x: Math.round(x0), y: Math.round(y0), id: 1, radiusX: 6, radiusY: 6, force: 1 }],
  });
  for (let i = 1; i <= 5; i += 1) {
    const t = i / 5;
    await sleep(12);
    await session.send("Input.dispatchTouchEvent", {
      type: "touchMove",
      touchPoints: [{ x: Math.round(x0 + (x1 - x0) * t), y: Math.round(y0 + (y1 - y0) * t), id: 1, radiusX: 6, radiusY: 6, force: 1 }],
    });
  }
  await sleep(12);
  await session.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
}

async function dispatchKey(session, key, code, keyCode) {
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
}

async function run() {
  const demoUrl = `${baseUrl.replace(/\/+$/, "")}/assets/components/demo.html`;

  await withBrowserSession(
    {
      chromeBin,
      viewport: { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false },
      reducedMotion: false,
      artifactDir,
      sessionLabel: "sakuga-components",
    },
    async (session) => {
      await session.navigate(demoUrl);
      await session.waitFor(
        `Boolean(window.SakugaFX && window.SakugaFX === window.StoryAudiobookSakugaFX && customElements.get('sakuga-tabs') && document.getElementById('studio-controls-demo-root') && document.getElementById('demo-form'))`,
        { timeoutMs: 10000, label: "React gallery bootstrap" },
      );
      await sleep(120);

      // 1) Engine unification, zero inline <style>, zero idle canvas, zero desktop overflow.
      const init = await session.evalJs(`(() => {
        const tags = [
          'sakuga-button','sakuga-select','sakuga-toggle','sakuga-checkbox',
          'sakuga-slider','sakuga-progress','sakuga-input','sakuga-toast','sakuga-tabs'
        ];
        const allDefined = tags.every((t) => Boolean(customElements.get(t)));
        const shadowStyles = Array.from(document.querySelectorAll('*'))
          .filter((el) => el.shadowRoot)
          .reduce((sum, el) => sum + el.shadowRoot.querySelectorAll('style').length, 0);
        return {
          unified: window.SakugaFX === window.StoryAudiobookSakugaFX,
          demoRootMounted: Boolean(document.getElementById('studio-controls-demo-root')?.children.length > 0),
          allDefined,
          headStyles: document.querySelectorAll('head style').length,
          shadowStyles,
          canvases: document.querySelectorAll('canvas').length,
          isRunning: window.SakugaFX.isRunning,
          activeFrames: window.SakugaFX.activeFrames,
          overflow: document.documentElement.scrollWidth - window.innerWidth,
        };
      })()`);
      assert.equal(init.unified, true, "window.SakugaFX must strictly equal window.StoryAudiobookSakugaFX");
      assert.equal(init.demoRootMounted, true, "React demo must mount inside #studio-controls-demo-root");
      assert.equal(init.allDefined, true, "All 9 sakuga-* custom elements must be defined");
      assert.equal(init.headStyles, 0, "Zero inline <style> allowed in <head>");
      assert.equal(init.shadowStyles, 0, "Zero inline <style> allowed in any shadow root");
      assert.equal(init.canvases, 0, "Idle gallery must create 0 canvases");
      assert.equal(init.isRunning, false, "Idle gallery must not run RAF");
      assert.equal(init.activeFrames, 0, "Idle gallery must have 0 active frame listeners");
      assert.ok(init.overflow <= 0, `Desktop 1280px must have 0px horizontal overflow, got ${init.overflow}px`);

      // 2) Real mouse click on <sakuga-button variant="primary"> & pixel check via paused + advance(dt)
      const genRect = await session.evalJs(`(() => {
        const b = document.getElementById('generate-native');
        b.scrollIntoView({ block: 'center' });
        const r = b.getBoundingClientRect();
        return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      })()`);
      await session.evalJs(`window.SakugaFX.paused = true`);
      await dispatchMouseClick(session, genRect.x, genRect.y);
      const afterPausedClick = await session.evalJs(`(() => {
        const runningWhilePaused = window.SakugaFX.isRunning;
        for (let i = 0; i < 6; i++) window.SakugaFX.advance(1 / 60);
        const c = window.SakugaFX.canvas;
        let nonZero = 0;
        if (c) {
          const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
          for (let i = 3; i < d.length; i += 4) if (d[i] > 0) nonZero += 1;
        }
        // Advance past effect lifetime and verify clean clear
        for (let i = 0; i < 100; i++) window.SakugaFX.advance(1 / 60);
        let leftover = 0;
        if (c) {
          const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
          for (let i = 3; i < d.length; i += 4) if (d[i] > 0) leftover += 1;
        }
        window.SakugaFX.paused = false;
        return {
          runningWhilePaused,
          overlayCount: document.querySelectorAll('canvas.sakuga-fx').length,
          nonZero,
          leftover,
          backCanvasesAfterSettle: document.getElementById('btn-generate').shadowRoot.querySelectorAll('canvas.back').length,
          isRunningAfterSettle: window.SakugaFX.isRunning,
        };
      })()`);
      assert.equal(afterPausedClick.runningWhilePaused, false, "SakugaFX.paused = true must prevent RAF");
      assert.equal(afterPausedClick.overlayCount, 1, "At most 1 overlay canvas");
      assert.ok(afterPausedClick.nonZero > 0, "Hit frame must draw real non-transparent pixels on overlay canvas");
      assert.equal(afterPausedClick.leftover, 0, "Overlay canvas must have 0 leftover pixels after settle");
      assert.equal(afterPausedClick.backCanvasesAfterSettle, 0, "Back canvas must be removed after settle");
      assert.equal(afterPausedClick.isRunningAfterSettle, false, "Clock must sleep after settle");

      // 3) Keyboard navigation on <sakuga-tabs> (ArrowRight, End, Home) + focus retention
      await session.evalJs(`document.querySelector('#demo-tabs [data-tab="dialogue"]').focus()`);
      await dispatchKey(session, "ArrowRight", "ArrowRight", 39);
      let tabState = await session.evalJs(`({
        value: document.getElementById('demo-tabs').value,
        focused: document.activeElement?.getAttribute('data-tab') || null,
        glossaryHidden: document.getElementById('panel-glossary').hidden,
        dialogueHidden: document.getElementById('panel-dialogue').hidden,
      })`);
      assert.equal(tabState.value, "glossary");
      assert.equal(tabState.focused, "glossary", "Focus must move to activated tab");
      assert.equal(tabState.glossaryHidden, false);
      assert.equal(tabState.dialogueHidden, true);

      await dispatchKey(session, "End", "End", 35);
      tabState = await session.evalJs(`({
        value: document.getElementById('demo-tabs').value,
        focused: document.activeElement?.getAttribute('data-tab') || null,
        formlabHidden: document.getElementById('panel-formlab').hidden,
      })`);
      assert.equal(tabState.value, "formlab");
      assert.equal(tabState.focused, "formlab");
      assert.equal(tabState.formlabHidden, false);

      // 4) FormData association, submitter, dynamic <option> + synchronous .value, reset, disabled, unchecked
      const formCheck = await session.evalJs(`(async () => {
        const sel = document.getElementById('f-engine');
        const dyn = document.createElement('option');
        dyn.value = 'piper_dyn';
        dyn.textContent = 'Piper Dynamic';
        sel.appendChild(dyn);
        sel.value = 'piper_dyn';
        const immediateVal = sel.value;

        // Also test checkbox + toggle + input + slider
        const inp = document.getElementById('f-title');
        inp.value = 'Truyện Đã Sửa';
        const sld = document.getElementById('f-speed');
        sld.value = '75';

        document.querySelector('#f-submit-btn button').click();
        let submittedText = '';
        for (let attempt = 0; attempt < 20; attempt += 1) {
          submittedText = (document.getElementById('form-output').textContent || '').trim();
          if (submittedText.startsWith('{')) break;
          await new Promise((r) => setTimeout(r, 10));
        }
        const submitted = JSON.parse(submittedText);

        // Reset form and verify defaults restored (yield microtask for CEReactions formResetCallback)
        const form = document.getElementById('demo-form');
        document.querySelector('#f-reset-btn button').click();
        await Promise.resolve();
        const afterReset = Object.fromEntries(new FormData(form).entries());
        return { immediateVal, submitted, afterReset };
      })()`);
      assert.equal(formCheck.immediateVal, "piper_dyn", "sakuga-select must sync appended <option> synchronously before .value=");
      assert.equal(formCheck.submitted.intent, "save", "Slotted submit button must pass submitter name/value to FormData");
      assert.equal(formCheck.submitted.title, "Truyện Đã Sửa");
      assert.equal(formCheck.submitted.engine, "piper_dyn");
      assert.equal(formCheck.submitted.sse, "enabled");
      assert.equal(formCheck.submitted.merge_mp3, "yes");
      assert.equal(formCheck.submitted.gain, "75");
      assert.equal("unchecked_flag" in formCheck.submitted, false, "Unchecked checkbox must be absent from FormData");
      assert.equal("disabled_flag" in formCheck.submitted, false, "Disabled checkbox must be absent from FormData");
      assert.equal(formCheck.afterReset.title, "Truyện Sakuga", "Form reset must restore sakuga-input default");
      assert.equal(formCheck.afterReset.engine, "vieneu", "Form reset must restore sakuga-select default");
      assert.equal(formCheck.afterReset.gain, "40", "Form reset must restore sakuga-slider default");

      // 4b) Focused <sakuga-select> bug regressions & real native base-select picker checks
      const selectLab = await session.evalJs(`(async () => {
        const host = document.createElement('form');
        host.id = 'select-regression-lab';
        host.innerHTML = \`
          <label for="lab-sel">Chọn giọng thử nghiệm</label>
          <sakuga-select id="lab-sel" name="voice" label="Chọn giọng thử nghiệm" value="b">
            <option value="a">An (Giọng đọc mẫu mở đầu)</option>
            <option value="b">Bình — Hành trình phương Bắc rất dài vượt qua rừng sương mù</option>
            <option value="c" disabled>Chi (Đã tắt)</option>
            <optgroup label="Nhóm khóa" disabled>
              <option value="d">Dũng (Nhóm bị khóa)</option>
            </optgroup>
            <option value="e">Ếch Xanh (Tùy chọn cuối cùng)</option>
          </sakuga-select>
          <sakuga-select id="lab-empty-sel" name="empty_dyn" label="Động"></sakuga-select>
          <fieldset id="lab-fs" disabled>
            <sakuga-select id="lab-fs-sel" name="fs_sel" label="Trong fieldset">
              <option value="x" selected>X</option>
              <option value="y">Y</option>
            </sakuga-select>
          </fieldset>
        \`;
        document.getElementById('panel-formlab').appendChild(host);
        await Promise.resolve();

        const labSel = document.getElementById('lab-sel');
        const innerSel = labSel.shadowRoot.querySelector('select');
        const emptySel = document.getElementById('lab-empty-sel');
        const fs = document.getElementById('lab-fs');
        const fsSel = document.getElementById('lab-fs-sel');
        const fsInner = fsSel.shadowRoot.querySelector('select');

        let changeCount = 0;
        labSel.addEventListener('change', () => { changeCount += 1; });

        // Programmatic updates must be completely quiet (0 change events)
        labSel.value = 'e';
        labSel.setAttribute('value', 'b');
        const quietProgrammatic = changeCount;

        // Simulate real user selection change -> fires exactly 1 change event
        innerSel.value = 'a';
        innerSel.dispatchEvent(new Event('change', { bubbles: true }));
        const afterOneChange = changeCount;

        // Unrelated attribute mutations + dynamic option append must NOT reset user selection 'a' back to attr 'b'
        labSel.classList.add('probe-class');
        labSel.setAttribute('data-probe', '1');
        labSel.disabled = true;
        labSel.disabled = false;
        const extraOpt = document.createElement('option');
        extraOpt.value = 'z';
        extraOpt.textContent = 'Z — Tùy chọn mới thêm';
        labSel.appendChild(extraOpt);
        await new Promise((r) => setTimeout(r, 30));
        const valueAfterMutations = labSel.value;
        const quietAfterMutations = changeCount;

        // Initially empty <sakuga-select> populated later with <option selected> must restore default on form.reset()
        emptySel.innerHTML = '<option value="first">Đầu</option><option value="def" selected>Mặc định</option>';
        await Promise.resolve();
        const emptyInitial = emptySel.value;
        emptySel.value = 'first';
        host.reset();
        await Promise.resolve();
        const emptyAfterReset = emptySel.value;
        const labAfterReset = labSel.value;

        // Fieldset disabled propagation must survive unrelated attribute changes on <sakuga-select>
        const fsDisabledInit = fsInner.disabled;
        fsSel.setAttribute('label', 'Nhãn mới');
        const fsDisabledAfterAttr = fsInner.disabled;
        const fsFormDataWhileDisabled = new FormData(host).has('fs_sel');
        fs.disabled = false;
        await Promise.resolve();
        const fsDisabledAfterEnable = fsInner.disabled;
        const fsFormDataAfterEnable = new FormData(host).get('fs_sel');

        // Delegated focus via <label for="lab-sel">
        document.querySelector('label[for="lab-sel"]').click();
        const labelFocused = document.activeElement === labSel;

        // The shadow stylesheet loads asynchronously when the lab control is inserted.
        const controlsCss = labSel.shadowRoot.querySelector('link[rel="stylesheet"]');
        if (!controlsCss.sheet) {
          await new Promise((resolve, reject) => {
            controlsCss.addEventListener('load', resolve, {once: true});
            controlsCss.addEventListener('error', () => reject(new Error('Select stylesheet failed to load')), {once: true});
          });
        }
        const chevDisplay = getComputedStyle(labSel.shadowRoot.querySelector('.sel-chev')).display;
        const supportsBase = CSS.supports('appearance', 'base-select');
        const selRect = innerSel.getBoundingClientRect();

        return {
          quietProgrammatic,
          afterOneChange,
          valueAfterMutations,
          quietAfterMutations,
          emptyInitial,
          emptyAfterReset,
          labAfterReset,
          fsDisabledInit,
          fsDisabledAfterAttr,
          fsFormDataWhileDisabled,
          fsDisabledAfterEnable,
          fsFormDataAfterEnable,
          labelFocused,
          supportsBase,
          chevDisplay,
          selScrollW: innerSel.scrollWidth,
          selClientW: innerSel.clientWidth,
          selCenter: { x: selRect.left + selRect.width / 2, y: selRect.top + selRect.height / 2 },
        };
      })()`);
      assert.equal(selectLab.quietProgrammatic, 0, "Programmatic value/attr updates must fire 0 change events");
      assert.equal(selectLab.afterOneChange, 1, "Native select change must emit exactly 1 composed change event");
      assert.equal(selectLab.valueAfterMutations, "a", "Unrelated attrs/disabled/option append must not reset user selection");
      assert.equal(selectLab.quietAfterMutations, 1, "Unrelated mutations must not fire extra change events");
      assert.equal(selectLab.emptyInitial, "def", "Initially empty select must select appended <option selected>");
      assert.equal(selectLab.emptyAfterReset, "def", "Form reset must restore appended <option selected> instead of empty string");
      assert.equal(selectLab.labAfterReset, "b", "Form reset must restore initial value attribute default");
      assert.equal(selectLab.fsDisabledInit, true, "<fieldset disabled> must disable inner <select>");
      assert.equal(selectLab.fsDisabledAfterAttr, true, "Unrelated attr change must not re-enable <select> inside <fieldset disabled>");
      assert.equal(selectLab.fsFormDataWhileDisabled, false, "Disabled fieldset select must be omitted from FormData");
      assert.equal(selectLab.fsDisabledAfterEnable, false, "Enabling fieldset must re-enable inner <select>");
      assert.equal(selectLab.fsFormDataAfterEnable, "x", "Enabled fieldset select must appear in FormData");
      assert.equal(selectLab.labelFocused, true, "Clicking <label for> must delegate focus to <sakuga-select>");
      assert.ok(selectLab.selScrollW <= selectLab.selClientW + 1, "Long Vietnamese label must truncate cleanly without horizontal overflow");
      if (selectLab.supportsBase) {
        assert.equal(selectLab.chevDisplay, "none", "Fallback .sel-chev must stay hidden when base-select ::picker-icon is active");
      }

      // Real pointer open + keyboard navigation (skips disabled option/optgroup) + Enter selection + Escape no-op
      const openPt = await session.evalJs(`(() => {
        const sel = document.getElementById('lab-sel').shadowRoot.querySelector('select');
        sel.scrollIntoView({ block: 'center' });
        const r = sel.getBoundingClientRect();
        return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      })()`);
      await session.evalJs(`(() => {
        window.__labChanges = 0;
        document.getElementById('lab-sel').addEventListener('change', () => { window.__labChanges += 1; });
      })()`);
      await dispatchMouseClick(session, openPt.x, openPt.y);
      await sleep(100);
      const openedState = await session.evalJs(`({
        isOpen: document.getElementById('lab-sel').shadowRoot.querySelector('select').matches(':open'),
      })`);
      assert.equal(openedState.isOpen, true, "Real mouse click must open native base-select picker");
      // From 'b', ArrowDown must skip disabled option 'c' and disabled optgroup 'd' and land on 'e'
      await dispatchKey(session, "ArrowDown", "ArrowDown", 40);
      await sleep(40);
      await dispatchKey(session, "Enter", "Enter", 13);
      await sleep(80);
      const afterArrowEnter = await session.evalJs(`({
        value: document.getElementById('lab-sel').value,
        isOpen: document.getElementById('lab-sel').shadowRoot.querySelector('select').matches(':open'),
        changes: window.__labChanges,
      })`);
      assert.equal(afterArrowEnter.value, "e", "ArrowDown + Enter must skip disabled option and disabled optgroup to select 'e'");
      assert.equal(afterArrowEnter.isOpen, false, "Enter must close native picker");
      assert.equal(afterArrowEnter.changes, 1, "Keyboard selection must emit exactly 1 change event");

      // Re-open and press Escape -> closes with 0 extra change events
      await dispatchMouseClick(session, openPt.x, openPt.y);
      await sleep(80);
      await dispatchKey(session, "Escape", "Escape", 27);
      await sleep(80);
      const afterEsc = await session.evalJs(`({
        value: document.getElementById('lab-sel').value,
        isOpen: document.getElementById('lab-sel').shadowRoot.querySelector('select').matches(':open'),
        changes: window.__labChanges,
      })`);
      assert.equal(afterEsc.value, "e");
      assert.equal(afterEsc.isOpen, false, "Escape must close native picker");
      assert.equal(afterEsc.changes, 1, "Escape without changing selection must fire 0 change events");
      await session.evalJs(`document.getElementById('select-regression-lab')?.remove()`);

      // 5) Real keyboard Space on checkbox/toggle & typing in <sakuga-input>
      await session.evalJs(`document.getElementById('f-unchecked').focus()`);
      await dispatchKey(session, " ", "Space", 32);
      assert.equal(await session.evalJs(`document.getElementById('f-unchecked').checked`), true, "Space must toggle sakuga-checkbox");

      await session.evalJs(`document.getElementById('f-sse').focus()`);
      await dispatchKey(session, " ", "Space", 32);
      assert.equal(await session.evalJs(`document.getElementById('f-sse').checked`), false, "Space must toggle sakuga-toggle");

      await session.evalJs(`document.getElementById('f-title').focus()`);
      await session.send("Input.insertText", { text: " ABC" });
      const typedVal = await session.evalJs(`document.getElementById('f-title').value`);
      assert.ok(typedVal.endsWith(" ABC"), `Keyboard typing must update sakuga-input value, got ${typedVal}`);

      // 6) <sakuga-progress> live gating + single effect beat when final phase & run complete together
      const progCheck = await session.evalJs(`(() => {
        const p = document.getElementById('demo-steps-progress');
        const events = [];
        p.addEventListener('sakuga:done', (e) => events.push(e.detail));
        const mk = (n) => ['analyze','translate','cast','render','merge'].map((id, i) => ({
          id, label: id, status: i < n ? 'done' : (i === n ? 'active' : 'pending')
        }));
        // Reload / new runKey with live:false -> 0 events
        p.update({ runKey: 'check-run-99', steps: mk(4) }, { live: false });
        const afterInit = events.length;
        // Repeated poll with no change -> 0 events
        p.update({ runKey: 'check-run-99', steps: mk(4) }, { live: true });
        const afterPoll = events.length;
        // Live completion of final step -> emits BOTH phase and run events
        p.update({ runKey: 'check-run-99', steps: mk(5), complete: true }, { live: true });
        return { afterInit, afterPoll, events };
      })()`);
      assert.equal(progCheck.afterInit, 0, "Initial snapshot must fire 0 sakuga:done events");
      assert.equal(progCheck.afterPoll, 0, "Unchanged poll must fire 0 sakuga:done events");
      assert.equal(progCheck.events.length, 2, "Final step + run completion must emit phase & run events");
      assert.equal(progCheck.events[0].scope, "phase");
      assert.equal(progCheck.events[0].phaseId, "merge");
      assert.equal(progCheck.events[1].scope, "run");

      // 7) <sakuga-toast> XSS safety and no focus theft
      const toastCheck = await session.evalJs(`(() => {
        const inp = document.getElementById('f-title');
        inp.focus();
        const beforeActive = document.activeElement;
        const toast = document.getElementById('demo-toast');
        toast.show('<img src=x onerror="window.__xss=1"> An toàn', { tone: 'success' });
        return {
          focusKept: document.activeElement === beforeActive,
          text: toast.shadowRoot.querySelector('.toast-msg').textContent,
          imgCount: toast.shadowRoot.querySelectorAll('img').length,
          xss: Boolean(window.__xss),
        };
      })()`);
      assert.equal(toastCheck.focusKept, true, "sakuga-toast must never steal focus");
      assert.equal(toastCheck.imgCount, 0, "sakuga-toast must render message via textContent only");
      assert.equal(toastCheck.xss, false);
      assert.ok(toastCheck.text.includes("An toàn"));

      // 8) Modal <dialog> top-layer overlay hosting
      await session.evalJs(`document.getElementById('open-modal-native').click()`);
      await session.waitFor(`document.getElementById('demo-settings-dialog').open`, { label: "settings dialog open" });
      const modalSavePt = await session.evalJs(`(() => {
        const b = document.getElementById('modal-save-native');
        const r = b.getBoundingClientRect();
        return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      })()`);
      await dispatchMouseClick(session, modalSavePt.x, modalSavePt.y);
      const modalOverlay = await session.evalJs(`({
        parentTag: window.SakugaFX.canvas?.parentElement?.tagName || null,
        parentId: window.SakugaFX.canvas?.parentElement?.id || null,
        totalOverlays: document.querySelectorAll('canvas.sakuga-fx').length,
      })`);
      assert.equal(modalOverlay.parentTag, "DIALOG", "Overlay canvas must move inside open modal <dialog>");
      assert.equal(modalOverlay.parentId, "demo-settings-dialog");
      assert.equal(modalOverlay.totalOverlays, 1);
      await session.evalJs(`document.getElementById('modal-close-native').click()`);
      await session.waitFor(`!window.SakugaFX.isRunning && window.SakugaFX.canvas?.parentElement === document.body`, {
        timeoutMs: 4000,
        label: "overlay canvas returns to document.body after dialog close",
      });

      // 9) 500 mounted controls idle -> 0 RAF callbacks & 0 local canvases
      await session.evalJs(`window.__mountStress500()`);
      await session.waitFor(`!window.SakugaFX.isRunning && window.SakugaFX.activeCount === 0 && window.SakugaFX.activeFrames === 0`, {
        timeoutMs: 5000,
        label: "500 controls settle to idle",
      });
      const stressIdle = await session.evalJs(`(async () => {
        let rafCalls = 0;
        const origRaf = window.requestAnimationFrame;
        window.requestAnimationFrame = function(cb) {
          rafCalls += 1;
          return origRaf.call(window, cb);
        };
        await new Promise((r) => setTimeout(r, 320));
        window.requestAnimationFrame = origRaf;
        const localCanvases = Array.from(document.getElementById('stress-500-host').children)
          .reduce((sum, el) => sum + (el.shadowRoot ? el.shadowRoot.querySelectorAll('canvas').length : 0), 0);
        return {
          mountedCount: document.getElementById('stress-500-host').children.length,
          rafCalls,
          localCanvases,
          isRunning: window.SakugaFX.isRunning,
        };
      })()`);
      assert.equal(stressIdle.mountedCount, 500);
      assert.equal(stressIdle.rafCalls, 0, `500 idle controls must schedule 0 RAF callbacks, got ${stressIdle.rafCalls}`);
      assert.equal(stressIdle.localCanvases, 0, `500 idle controls must hold 0 local canvases, got ${stressIdle.localCanvases}`);
      assert.equal(stressIdle.isRunning, false);
      await session.evalJs(`window.__unmountStress500()`);

      // 10) Real mouse drag on <sakuga-slider> + live prefers-reduced-motion: reduce mid-effect cleanup
      const sliderBox = await session.evalJs(`(() => {
        const s = document.getElementById('demo-dock-slider');
        s.scrollIntoView({ block: 'center' });
        const r = s.shadowRoot.querySelector('.sld').getBoundingClientRect();
        return { left: r.left, top: r.top, width: r.width, height: r.height };
      })()`);
      await dispatchMouseDrag(
        session,
        sliderBox.left + sliderBox.width * 0.25,
        sliderBox.top + sliderBox.height / 2,
        sliderBox.left + sliderBox.width * 0.90,
        sliderBox.top + sliderBox.height / 2,
      );
      await session.setReducedMotion(true);
      await sleep(50);
      const afterMidReduced = await session.evalJs(`({
        calm: window.SakugaFX.calm,
        isRunning: window.SakugaFX.isRunning,
        activeCount: window.SakugaFX.activeCount,
        canvas: window.SakugaFX.canvas,
        domCanvases: document.querySelectorAll('canvas.sakuga-fx').length,
      })`);
      assert.equal(afterMidReduced.calm, true);
      assert.equal(afterMidReduced.isRunning, false, "Enabling reduced motion mid-effect must stop RAF immediately");
      assert.equal(afterMidReduced.activeCount, 0, "Enabling reduced motion mid-effect must clear all active particles");
      assert.equal(afterMidReduced.canvas, null, "Enabling reduced motion mid-effect must remove overlay canvas");
      assert.equal(afterMidReduced.domCanvases, 0);

      // Re-enable normal motion for 390x844 mobile touch + zero-overflow check
      await session.setReducedMotion(false);
      await session.setViewport({ width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
      await session.send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 1 });
      await sleep(80);

      const mobileLayout = await session.evalJs(`(() => {
        const s = document.getElementById('demo-dock-slider');
        s.scrollIntoView({ block: 'center' });
        const r = s.shadowRoot.querySelector('.sld').getBoundingClientRect();
        return {
          overflow: document.documentElement.scrollWidth - window.innerWidth,
          rect: { left: r.left, top: r.top, width: r.width, height: r.height },
        };
      })()`);
      assert.ok(mobileLayout.overflow <= 0, `Mobile 390x844 must have 0px horizontal overflow, got ${mobileLayout.overflow}px`);

      await dispatchTouchDrag(
        session,
        mobileLayout.rect.left + mobileLayout.rect.width * 0.85,
        mobileLayout.rect.top + mobileLayout.rect.height / 2,
        mobileLayout.rect.left + mobileLayout.rect.width * 0.20,
        mobileLayout.rect.top + mobileLayout.rect.height / 2,
      );
      await sleep(80);
      const afterTouchVal = await session.evalJs(`Number(document.getElementById('demo-dock-slider').value)`);
      assert.ok(afterTouchVal <= 45, `Touch drag left on mobile must lower slider value, got ${afterTouchVal}`);

      session.assertNoErrors("sakuga-components");
    },
  );
}

run()
  .then(() => console.log("COMPONENTS_E2E_OK"))
  .catch((err) => {
    console.error(err);
    process.exit(1);
  });
