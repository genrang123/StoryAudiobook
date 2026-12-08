/* <sakuga-progress>: Linear <progress> or multi-step <ol> pipeline indicator
 * (e.g. 5-phase: Phan tich -> Dich -> Gan giong -> Tao audio -> Ghep audio).
 * Fires burst+kira and `sakuga:done` ONLY on live transitions within the same runKey. */
(() => {
'use strict';
const fx = window.SakugaFX;
if (!fx) return;
const { Spring, clamp, at, burst, kira } = fx;

class SakugaProgress extends fx.Base {
  static observedAttributes = ['mode', 'value', 'max', 'label'];

  get mode() { return (this.getAttribute('mode') || 'linear').toLowerCase() === 'steps' ? 'steps' : 'linear'; }
  set mode(v) { this.setAttribute('mode', v === 'steps' ? 'steps' : 'linear'); }

  get value() { return Number(this.getAttribute('value') || 0); }
  set value(v) { this.setAttribute('value', String(Number(v) || 0)); }

  get max() {
    const raw = this.getAttribute('max');
    const n = raw === null || raw === '' ? 100 : Number(raw);
    return n > 0 ? n : 100;
  }
  set max(v) { this.setAttribute('max', String(Number(v) || 100)); }

  get label() { return this.getAttribute('label') || ''; }
  set label(v) { if (v === null || v === undefined) this.removeAttribute('label'); else this.setAttribute('label', String(v)); }

  render() {
    return (
      '<div class="pg-linear" part="linear">' +
        '<div class="pg-head">' +
          '<span class="pg-title" part="label"></span>' +
          '<span class="pg-pct" part="percent"></span>' +
        '</div>' +
        '<div class="pg-track" part="track"><div class="pg-fill" part="fill"></div></div>' +
        '<progress max="100" value="0"></progress>' +
      '</div>' +
      '<ol class="pg-steps" part="steps" hidden></ol>'
    );
  }

  setup() {
    this.linearBox = this.$('.pg-linear');
    this.titleEl = this.$('.pg-title');
    this.pctEl = this.$('.pg-pct');
    this.trackEl = this.$('.pg-track');
    this.fillEl = this.$('.pg-fill');
    this.progEl = this.$('progress');
    this.stepsEl = this.$('.pg-steps');

    this._spring = new Spring(0, 320, 26);
    this._lastRunKey = null;
    this._prevStepStatus = new Map();
    this._prevComplete = false;
    this._steps = [];

    this._syncModeAndStatic();
  }

  _syncModeAndStatic() {
    if (!this.ready) return;
    const isSteps = this.mode === 'steps';
    this.linearBox.hidden = isSteps;
    this.stepsEl.hidden = !isSteps;

    const lbl = this.label;
    this.titleEl.textContent = lbl;
    if (lbl) {
      this.progEl.setAttribute('aria-label', lbl);
      this.stepsEl.setAttribute('aria-label', lbl);
    } else {
      this.progEl.removeAttribute('aria-label');
      this.stepsEl.removeAttribute('aria-label');
    }

    const max = this.max;
    const val = clamp(this.value, 0, max);
    const frac = max > 0 ? val / max : 0;
    this.progEl.max = max;
    this.progEl.value = val;
    this.pctEl.textContent = `${Math.round(frac * 100)}%`;
    this._spring.snap(frac);
    this._paintFill();
  }

  _paintFill() {
    if (!this.fillEl) return;
    this.fillEl.style.setProperty('--p', clamp(this._spring.x, 0, 1).toFixed(4));
  }

  _renderSteps(steps) {
    this._steps = Array.isArray(steps) ? steps.slice() : [];
    this.stepsEl.textContent = '';
    const frag = document.createDocumentFragment();
    this._steps.forEach((step, idx) => {
      const id = String(step.id ?? idx + 1);
      const status = String(step.status || 'pending');
      const li = document.createElement('li');
      li.className = 'pg-step';
      li.dataset.phaseId = id;
      li.dataset.status = status;
      if (status === 'active') {
        li.setAttribute('aria-current', 'step');
      }
      const num = document.createElement('span');
      num.className = 'pg-step-num';
      num.setAttribute('aria-hidden', 'true');
      num.textContent = status === 'done' ? '✓' : String(idx + 1);
      const txt = document.createElement('span');
      txt.className = 'pg-step-label';
      txt.textContent = String(step.label ?? id);
      li.appendChild(num);
      li.appendChild(txt);
      frag.appendChild(li);
    });
    this.stepsEl.appendChild(frag);
  }

  _celebrateAnchor(anchorEl, isLinear) {
    if (fx.calm || !anchorEl) return;
    const fracX = isLinear ? clamp(this._spring.to, 0.08, 0.98) : 0.92;
    const fracY = isLinear ? 0.5 : 0.05;
    const pt = at(anchorEl, fracX, fracY);
    if (pt.w <= 0 || pt.h <= 0) return;
    const cy = isLinear ? pt.y : pt.y - 10;
    burst(pt.x, cy, { r: 18, spikes: 11, life: 0.30 });
    kira(pt.x + 15, cy - 10, { r: 6.5, life: 0.40 });
    kira(pt.x - 14, cy - 4, { r: 5, life: 0.34, col: '#C4B5FD' });
  }

  update(payload = {}, options = {}) {
    if (!this.ready) return;
    const live = Boolean(options && options.live);
    const runKey = payload.runKey !== undefined && payload.runKey !== null ? String(payload.runKey) : '';
    const sameRun = Boolean(runKey && this._lastRunKey !== null && runKey === this._lastRunKey);

    const hasSteps = Array.isArray(payload.steps);
    if (hasSteps && this.mode !== 'steps') {
      this.setAttribute('mode', 'steps');
    }

    const newlyDonePhases = [];
    if (hasSteps) {
      for (const step of payload.steps) {
        const id = String(step.id ?? '');
        const status = String(step.status || 'pending');
        const prev = this._prevStepStatus.get(id);
        if (live && sameRun && prev !== undefined && prev !== 'done' && status === 'done') {
          newlyDonePhases.push(id);
        }
      }
      this._renderSteps(payload.steps);
      this._prevStepStatus = new Map(
        payload.steps.map((step, idx) => [String(step.id ?? idx + 1), String(step.status || 'pending')])
      );
    }

    const max = payload.max !== undefined ? Math.max(1, Number(payload.max) || 100) : this.max;
    const val = payload.value !== undefined ? clamp(Number(payload.value) || 0, 0, max) : clamp(this.value, 0, max);
    if (payload.max !== undefined) this.progEl.max = max;
    if (payload.value !== undefined) {
      this.progEl.value = val;
      this.pctEl.textContent = `${Math.round((val / max) * 100)}%`;
      const frac = val / max;
      if (live && sameRun && !fx.calm) {
        this._spring.to = frac;
        this.wake();
      } else {
        this._spring.snap(frac);
        this._paintFill();
      }
    }

    let isCompleteNow = Boolean(payload.complete);
    if (!isCompleteNow && hasSteps && payload.steps.length > 0) {
      isCompleteNow = payload.steps.every((s) => String(s.status || '') === 'done');
    } else if (!isCompleteNow && !hasSteps && payload.value !== undefined) {
      isCompleteNow = val >= max;
    }

    const runJustCompleted = Boolean(live && sameRun && !this._prevComplete && isCompleteNow);
    this._lastRunKey = runKey || null;
    this._prevComplete = isCompleteNow;

    if (!live || !sameRun) return;

    let celebrated = false;
    for (const phaseId of newlyDonePhases) {
      this.emit('sakuga:done', { runKey, scope: 'phase', phaseId });
      if (!celebrated) {
        const stepEl = this.stepsEl.querySelector(`.pg-step[data-phase-id="${CSS.escape ? CSS.escape(phaseId) : phaseId}"]`);
        this._celebrateAnchor(stepEl || this.stepsEl, false);
        celebrated = true;
      }
    }

    if (runJustCompleted) {
      const lastPhaseId = newlyDonePhases.length
        ? newlyDonePhases[newlyDonePhases.length - 1]
        : (this._steps.length ? String(this._steps[this._steps.length - 1].id ?? '') : null);
      this.emit('sakuga:done', { runKey, scope: 'run', phaseId: lastPhaseId });
      if (!celebrated) {
        const target = this.mode === 'steps'
          ? (this.stepsEl.lastElementChild || this.stepsEl)
          : this.trackEl;
        this._celebrateAnchor(target, this.mode !== 'steps');
      }
    }
  }

  attributeChangedCallback() {
    this._syncModeAndStatic();
  }

  frame(dt) {
    if (fx.calm) {
      this.onReducedMotion();
      return false;
    }
    this._spring.step(dt);
    if (this._spring.settled(0.001, 0.005)) {
      this._spring.snap();
      this._paintFill();
      return false;
    }
    this._paintFill();
    return true;
  }

  onReducedMotion() {
    if (this._spring) {
      this._spring.snap();
      this._paintFill();
    }
    super.onReducedMotion();
  }
}

fx.define('sakuga-progress', SakugaProgress);
})();
