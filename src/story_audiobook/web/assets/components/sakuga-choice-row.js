/* <sakuga-choice-row>: Slotted native choice row (<button role="option">,
 * <button aria-current>, or <label><input type="radio">) borrowing the exact
 * beat, dot spring, geometry, timing, and palette of upstream Sakuga Radio. */
(() => {
'use strict';
if (typeof window === 'undefined' || typeof document === 'undefined') return;
const fx = window.SakugaFX;
if (!fx || typeof fx.Base !== 'function' || typeof fx.define !== 'function') return;
const { Spring, later, at, ticks, lines, puff, sfx } = fx;

// Authentic upstream Sakuga Radio palette kept local to this component.
const RADIO_PALETTE = {
  fill: '#ffffff',
  shade: '#b8b3ff',
  line: '#5a4fd8',
  accent: '#ff5fa8',
  ink: '#1d1a4a',
};

function matchesDisabled(el) {
  if (!el) return false;
  if (el.disabled || el.getAttribute?.('aria-disabled') === 'true') return true;
  if (typeof el.matches === 'function') {
    try {
      return el.matches(':disabled');
    } catch (_err) {
      return false;
    }
  }
  return false;
}

function isInViewport(pt) {
  if (!pt || !(pt.w > 0 && pt.h > 0)) return false;
  const sx = window.scrollX || 0;
  const sy = window.scrollY || 0;
  const vw = window.innerWidth || 0;
  const vh = window.innerHeight || 0;
  return pt.x >= sx && pt.x <= sx + vw && pt.y >= sy && pt.y <= sy + vh;
}

class SakugaChoiceRow extends fx.Base {
  static observedAttributes = ['disabled'];

  // Shared via one cached constructable CSSStyleSheet (0 per-row HTTP GETs, strict style-src 'self').
  static css = `
    :host {
      display: block;
      position: relative;
      max-width: 100%;
    }

    .cr-row {
      position: relative;
      display: flex;
      align-items: center;
      width: 100%;
      user-select: none;
      -webkit-user-select: none;
    }

    .dot {
      position: absolute;
      left: var(--cr-dot-left, 0px);
      top: var(--cr-dot-top, 50%);
      transform: var(--cr-dot-transform, translateY(-50%));
      z-index: 1;
      pointer-events: none;
      display: grid;
      place-items: center;
      flex: none;
      width: var(--cr-dot-size, 32px);
      height: var(--cr-dot-size, 32px);
      border: var(--cr-dot-bw, 3.2px) solid var(--cr-dot-line, #1d1a4a);
      border-radius: 50%;
      background: var(--cr-dot-bg, #ffffff);
      box-shadow: var(--cr-dot-sh, none);
      will-change: transform;
    }

    .dot::after {
      content: "";
      width: var(--cr-dot-inner, 19px);
      height: var(--cr-dot-inner, 19px);
      border-radius: 50%;
      background: var(--cr-dot-fill, #8f8df7);
      scale: var(--d, var(--cr-rest-d, 0));
    }

    :host([data-selected]) .dot::after {
      scale: var(--d, var(--cr-rest-d, 1));
    }

    ::slotted(button),
    ::slotted(label) {
      appearance: none;
      position: relative;
      display: inline-flex;
      align-items: center;
      width: 100%;
      min-height: var(--cr-dot-size, 32px);
      padding: 0 0 0 calc(var(--cr-dot-size, 32px) + var(--cr-gap, 12px));
      margin: 0;
      border: 0;
      background: transparent;
      font: inherit;
      color: inherit;
      text-align: left;
      cursor: pointer;
      user-select: none;
      -webkit-user-select: none;
    }

    :host([disabled]) .cr-row {
      opacity: 0.5;
      cursor: not-allowed;
    }

    :host([disabled]) ::slotted(button),
    :host([disabled]) ::slotted(label) {
      cursor: not-allowed;
    }
  `;

  render() {
    return (
      '<div class="cr-row" part="row">' +
        '<span class="dot" part="dot" aria-hidden="true"></span>' +
        '<slot></slot>' +
      '</div>'
    );
  }

  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(v) { this.toggleAttribute('disabled', Boolean(v)); }

  get selected() { return Boolean(this._selected); }

  cancelPending() {
    this._clearArm();
  }

  sync() {
    if (!this.ready) return;
    const sel = this._readSelected(this._getControl());
    if (sel === this._selected && !this._armed) return;
    this._snapQuiet(sel);
  }

  click() {
    const ctrl = this._getControl();
    if (!ctrl || this._isControlDisabled(ctrl)) return;
    const radio = this._getRadio(ctrl);
    if (radio) radio.click();
    else if (typeof ctrl.click === 'function') ctrl.click();
  }

  _clearArm() {
    this._armed = false;
    this._armToken += 1;
    this._armedAnchor = null;
    if (this._armTimer) {
      clearTimeout(this._armTimer);
      this._armTimer = 0;
    }
  }

  _armForClick() {
    this._clearArm();
    if (fx.calm) return;
    this._armed = true;
    this._armedAnchor = this.dot ? at(this.dot) : null;
    const token = ++this._armToken;
    // Task-boundary cleanup runs strictly after all sync listeners (including document delegators).
    this._armTimer = setTimeout(() => {
      if (this._armToken !== token) return;
      this._armTimer = 0;
      if (!this._armed || !this.isConnected) {
        this._clearArm();
        return;
      }
      const cur = this._getControl();
      if (!cur || this._isControlDisabled(cur)) {
        this._clearArm();
        return;
      }
      if (this._readSelected(cur)) {
        this._reconcileButton();
        return;
      }
      if (!this._isControlBusy(cur)) {
        this._clearArm();
      }
    }, 0);
  }

  _getControl() {
    if (this._slot && typeof this._slot.assignedElements === 'function') {
      const assigned = this._slot.assignedElements({ flatten: true });
      for (const el of assigned) {
        if (
          el.tagName === 'BUTTON' ||
          el.tagName === 'LABEL' ||
          (el.tagName === 'INPUT' && el.type === 'radio')
        ) {
          return el;
        }
      }
      if (assigned.length) return assigned[0];
    }
    return this.querySelector('button, label, input[type="radio"]') || this.firstElementChild || null;
  }

  _getRadio(ctrl) {
    if (!ctrl) return null;
    if (ctrl.tagName === 'INPUT' && ctrl.type === 'radio') return ctrl;
    if (ctrl.tagName === 'LABEL') return ctrl.querySelector('input[type="radio"]');
    return null;
  }

  _isControlDisabled(ctrl) {
    if (this.disabled) return true;
    const radio = this._getRadio(ctrl);
    return matchesDisabled(radio || ctrl);
  }

  _isControlBusy(ctrl) {
    return Boolean(ctrl && ctrl.getAttribute('aria-busy') === 'true');
  }

  _readSelected(ctrl) {
    if (!ctrl) return false;
    const radio = this._getRadio(ctrl);
    if (radio) return Boolean(radio.checked);
    if (ctrl.hasAttribute('aria-selected')) {
      return ctrl.getAttribute('aria-selected') === 'true';
    }
    const cur = ctrl.getAttribute('aria-current');
    return Boolean(cur && cur !== 'false');
  }

  _writeDot(val) {
    if (this.dot && this.dot.style) {
      this.dot.style.setProperty('--d', Math.max(0, val).toFixed(3));
    }
  }

  _clearDotOverride() {
    if (this.dot && this.dot.style) {
      this.dot.style.removeProperty('--d');
    }
  }

  _snapQuiet(selected) {
    const next = Boolean(selected);
    this._selected = next;
    this._clearArm();
    this.toggleAttribute('data-selected', next);
    this._s.snap(next ? 1 : 0);
    this._clearDotOverride();
    this.sleep();
  }

  _disarmSiblings() {
    const parent = this.parentElement;
    if (!parent) return;
    for (const peer of parent.querySelectorAll('sakuga-choice-row')) {
      if (peer !== this && typeof peer.cancelPending === 'function') {
        peer.cancelPending();
      }
    }
  }

  _animateRadioSiblings() {
    if (!this._radio || !this._radio.name) return;
    const root = this._radio.form || this.getRootNode() || document;
    if (!root || typeof root.querySelectorAll !== 'function') return;
    for (const peer of root.querySelectorAll('sakuga-choice-row')) {
      if (peer === this || !peer._radio) continue;
      if (peer._radio.name !== this._radio.name || peer._radio.form !== this._radio.form) continue;
      const nowSel = Boolean(peer._radio.checked);
      if (nowSel !== peer._selected) {
        peer._commitSelection(nowSel, false);
      }
    }
  }

  _fireFx(fallbackAnchor) {
    if (fx.calm || !this.dot) return;
    let c = at(this.dot);
    if (!isInViewport(c) && isInViewport(fallbackAnchor)) {
      c = fallbackAnchor;
    }
    if (!(c.w > 0 && c.h > 0)) return;
    const gen = ++this._fxGen;
    ticks(c.x, c.y, { dir: -2.3, n: 4, r: 20, len: 15, fan: 0.36, life: 0.5, col: RADIO_PALETTE.accent });
    lines(c.x - 26, c.y + 18, { n: 3, dir: 2.6, len: 26, spread: 6, col: RADIO_PALETTE.line });
    puff(c.x + 26, c.y - 22, {
      size: 8, n: 3, vx: 16, vy: -14, life: 0.7,
      fill: RADIO_PALETTE.fill, shade: RADIO_PALETTE.shade, line: RADIO_PALETTE.line,
    });
    later(120, () => {
      if (!this.isConnected || fx.calm || gen !== this._fxGen) return;
      puff(c.x + 78, c.y + 2, {
        size: 7, n: 3, vx: 10, vy: -10, life: 0.6,
        fill: RADIO_PALETTE.fill, shade: RADIO_PALETTE.shade, line: RADIO_PALETTE.line,
      });
    });
    sfx('pon', c.x + 70, c.y - 76, {
      size: 86, rot: 0.06, life: 0.8,
      col: RADIO_PALETTE.fill, edge: RADIO_PALETTE.ink,
    });
  }

  _commitSelection(selected, userInitiated) {
    const next = Boolean(selected);
    const fallbackAnchor = this._armedAnchor;
    this._selected = next;
    this._clearArm();
    this.toggleAttribute('data-selected', next);
    if (fx.calm) {
      this._fxGen += 1;
      this._s.snap(next ? 1 : 0);
      this._clearDotOverride();
      this.sleep();
      return;
    }
    if (next && userInitiated) {
      this._s.to = 1;
      this._writeDot(this._s.x);
      this.wake();
      this._fireFx(fallbackAnchor);
      return;
    }
    if (!next) {
      this._fxGen += 1;
      this._s.to = 0;
      this._writeDot(this._s.x);
      this.wake();
      return;
    }
    // Programmatic selection to true (initial, poll, refresh): snap quietly, no replay.
    this._s.snap(1);
    this._clearDotOverride();
    this.sleep();
  }

  _reconcileButton() {
    const ctrl = this._getControl();
    if (!ctrl || this._radio) return;
    const nowSelected = this._readSelected(ctrl);
    const busy = this._isControlBusy(ctrl);
    if (nowSelected !== this._selected) {
      const userInitiated = Boolean(nowSelected && this._armed && !this._isControlDisabled(ctrl));
      this._commitSelection(nowSelected, userInitiated);
    } else if (!nowSelected && !busy && this._armed && !this._armTimer) {
      this._clearArm();
    }
  }

  _detachObservers() {
    if (this._mo) this._mo.disconnect();
    if (this._radioForm && this._onFormReset) {
      this._radioForm.removeEventListener('reset', this._onFormReset);
      this._radioForm = null;
    }
  }

  _bindControl() {
    this._detachObservers();
    const ctrl = this._getControl();
    this._radio = this._getRadio(ctrl);
    if (this._radio) {
      if (this._radio.form) {
        this._radioForm = this._radio.form;
        this._onFormReset ||= () => {
          Promise.resolve().then(() => {
            if (this.isConnected) this.sync();
          });
        };
        this._radioForm.addEventListener('reset', this._onFormReset);
      }
    } else if (ctrl && this._mo) {
      this._mo.observe(ctrl, {
        attributes: true,
        attributeFilter: ['aria-current', 'aria-selected', 'aria-busy', 'disabled', 'aria-disabled'],
      });
    }
    this._snapQuiet(this._readSelected(ctrl));
  }

  setup() {
    this.dot = this.$('.dot');
    this._slot = this.$('slot');
    this._s = new Spring(0, 520, 14);
    this._selected = false;
    this._armed = false;
    this._armToken = 0;
    this._armTimer = 0;
    this._armedAnchor = null;
    this._fxGen = 0;
    this._radio = null;
    this._radioForm = null;

    if (typeof MutationObserver === 'function') {
      this._mo = new MutationObserver(() => this._reconcileButton());
    }

    this._bindControl();
    if (this._slot) {
      this._slot.addEventListener('slotchange', () => this._bindControl());
    }

    // Capture click: arm unselected enabled button with task-boundary cleanup.
    this.addEventListener('click', () => {
      const ctrl = this._getControl();
      if (!ctrl || this._radio || this._isControlDisabled(ctrl)) {
        this._clearArm();
        return;
      }
      this._disarmSiblings();
      if (this._readSelected(ctrl)) {
        this._clearArm();
        return;
      }
      this._armForClick();
    }, true);

    // Bubble click: commit immediately if the button's own listener already updated state.
    this.addEventListener('click', () => {
      if (this._radio || !this._armed) return;
      const ctrl = this._getControl();
      if (!ctrl || this._isControlDisabled(ctrl)) {
        this._clearArm();
        return;
      }
      if (this._readSelected(ctrl)) {
        this._reconcileButton();
      }
    }, false);

    // Single capture change handler: native radio selection change (fires before bubble listeners).
    this.addEventListener('change', (e) => {
      const ctrl = this._getControl();
      const radio = this._radio;
      if (!radio || e.target !== radio || this._isControlDisabled(ctrl)) return;
      const nowChecked = Boolean(radio.checked);
      if (nowChecked && !this._selected) {
        this._commitSelection(true, true);
        this._animateRadioSiblings();
      } else if (!nowChecked && this._selected) {
        this._commitSelection(false, false);
      }
    }, true);
  }

  attributeChangedCallback(name) {
    if (!this.ready || name !== 'disabled') return;
    const ctrl = this._getControl();
    if (this._radio) this._radio.disabled = this.disabled;
    else if (ctrl && 'disabled' in ctrl) ctrl.disabled = this.disabled;
    if (this.disabled) this._clearArm();
  }

  disconnectedCallback() {
    this._fxGen += 1;
    this._clearArm();
    this._detachObservers();
    super.disconnectedCallback();
  }

  onReconnect() {
    this._bindControl();
  }

  frame(dt) {
    if (fx.calm) {
      this._s.snap(this._selected ? 1 : 0);
      this._clearDotOverride();
      return false;
    }
    const v = this._s.step(dt);
    this._writeDot(v);
    if (this._s.settled(0.001, 0.01)) {
      this._s.snap();
      this._clearDotOverride();
      return false;
    }
    return true;
  }

  onReducedMotion() {
    this._fxGen += 1;
    this._clearArm();
    if (this._s) this._s.snap(this._selected ? 1 : 0);
    this._clearDotOverride();
    super.onReducedMotion();
  }
}

fx.define('sakuga-choice-row', SakugaChoiceRow);
})();
