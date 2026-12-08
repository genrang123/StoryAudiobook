/* <sakuga-action>: Compact native-button/link action matching the authentic
 * secondary Sakuga Button (hold low=0.72 wide=0.30 default springs k=520 d=15;
 * release min 0.8 v+=4; 3 accent wedges dir=-1.05 r=5 len=17 fan=0.36 life=0.5
 * from top-right -8/-4 at current actual native child geometry). */
(() => {
'use strict';
if (typeof window === 'undefined' || typeof document === 'undefined') return;
const fx = window.SakugaFX;
if (!fx || typeof fx.Base !== 'function' || typeof fx.define !== 'function') return;
const { at, Spring, ticks } = fx;

const HOLD_LOW = 0.72;
const HOLD_WIDE = 0.3;
const WEDGE_OPTS = Object.freeze({ dir: -1.05, n: 3, r: 5, len: 17, fan: 0.36, life: 0.5 });

class SakugaAction extends fx.Base {
  static delegates = true;
  // Shared via one cached constructable CSSStyleSheet (0 per-instance HTTP GETs, strict style-src 'self').
  static css = `
    :host {
      display: inline-flex;
      align-items: center;
      max-width: 100%;
      vertical-align: middle;
    }

    ::slotted(button),
    ::slotted(a) {
      appearance: none;
      position: relative;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
      min-height: 32px;
      padding: 5px 12px;
      border: var(--sk-action-bw, max(1.5px, var(--sk-bw, 1.5px))) solid var(--sk-action-line, var(--sk-alt-line, #1E193B));
      border-radius: var(--sk-action-r, var(--sk-r, 8px));
      background: var(--sk-action-bg, var(--sk-card, #FFFFFF));
      color: var(--sk-action-ink, var(--sk-ink, #111827));
      font-family: var(--sk-font, "Nunito", "Segoe UI", system-ui, -apple-system, sans-serif);
      font-size: 12.5px;
      font-weight: 600;
      line-height: 1.2;
      text-decoration: none;
      white-space: nowrap;
      box-shadow: var(--sk-action-sh, var(--sk-alt-sh, 3px 4px 0 var(--sk-track, #E5E7EB)));
      cursor: pointer;
      user-select: none;
      -webkit-user-select: none;
      touch-action: manipulation;
      transform-origin: 50% 50%;
      transition: background-color 120ms ease, border-color 120ms ease, color 120ms ease, box-shadow 120ms ease;
    }

    ::slotted(button:hover:not(:disabled)),
    ::slotted(a:hover:not([aria-disabled="true"])) {
      background: var(--sk-action-hover-bg, var(--sk-surface, #F8F9FB));
      border-color: var(--sk-action-hover-line, var(--sk-pri, #5D36FE));
      color: var(--sk-action-hover-ink, var(--sk-pri, #5D36FE));
      box-shadow: var(--sk-action-hover-sh, 2px 3px 0 var(--sk-soft, #C4B5FD));
    }

    ::slotted(button:focus-visible),
    ::slotted(a:focus-visible) {
      outline: 2.5px solid var(--sk-acc, #FF5FA8);
      outline-offset: 2px;
    }

    ::slotted(button:disabled),
    ::slotted(a[aria-disabled="true"]) {
      opacity: .45;
      cursor: not-allowed;
      box-shadow: none;
    }

    :host([variant="primary"]) ::slotted(button),
    :host([variant="primary"]) ::slotted(a) {
      border-color: var(--sk-action-line, #2A2454);
      background: var(--sk-action-bg, var(--sk-pri, #5D36FE));
      color: var(--sk-action-ink, var(--sk-on-pri, #FFFFFF));
      box-shadow: var(--sk-action-sh, 2px 3px 0 var(--sk-soft, #C4B5FD));
    }

    :host([variant="primary"]) ::slotted(button:hover:not(:disabled)),
    :host([variant="primary"]) ::slotted(a:hover:not([aria-disabled="true"])) {
      background: var(--sk-action-hover-bg, var(--sk-pri-hover, #4B28E0));
      border-color: var(--sk-action-hover-line, #1E193B);
      color: var(--sk-action-hover-ink, var(--sk-on-pri, #FFFFFF));
    }

    :host([variant="success"]) ::slotted(button),
    :host([variant="success"]) ::slotted(a) {
      border-color: var(--sk-action-line, #406756);
      background: var(--sk-action-bg, var(--sk-success-bg, #E9F7F2));
      color: var(--sk-action-ink, var(--sk-success-ink, #406756));
      box-shadow: var(--sk-action-sh, 2px 2px 0 #C7E8DB);
    }

    :host([variant="icon"]) ::slotted(button),
    :host([variant="icon"]) ::slotted(a) {
      padding: 0;
      box-shadow: var(--sk-action-sh, 2px 2px 0 var(--sk-track, #E5E7EB));
    }

    :host([variant="ghost"]) ::slotted(button),
    :host([variant="ghost"]) ::slotted(a) {
      border-color: var(--sk-action-line, var(--sk-border-strong, #D1D5DB));
      box-shadow: var(--sk-action-sh, 1.5px 2px 0 var(--sk-track, #E5E7EB));
    }

    :host([variant="avatar"]) ::slotted(button),
    :host([variant="avatar"]) ::slotted(a) {
      padding: 2px;
      border-radius: 50%;
      border-color: var(--sk-action-line, #2A2454);
      box-shadow: var(--sk-action-sh, 2px 3px 0 var(--sk-soft, #C4B5FD));
    }

    :host([variant="dark"]) ::slotted(button),
    :host([variant="dark"]) ::slotted(a) {
      border-color: var(--sk-action-line, rgba(255, 255, 255, .36));
      background: var(--sk-action-bg, #2B2550);
      color: var(--sk-action-ink, #FFFFFF);
      box-shadow: var(--sk-action-sh, 2px 3px 0 #0F0C24);
    }

    :host([variant="dark"]) ::slotted(button:hover:not(:disabled)),
    :host([variant="dark"]) ::slotted(a:hover:not([aria-disabled="true"])) {
      background: var(--sk-action-hover-bg, #3D3759);
      border-color: var(--sk-action-hover-line, #FFFFFF);
      color: var(--sk-action-hover-ink, #FFFFFF);
      box-shadow: var(--sk-action-hover-sh, 2px 3px 0 var(--sk-pri, #5D36FE));
    }

    :host([size="xs"]) ::slotted(button),
    :host([size="xs"]) ::slotted(a) {
      min-height: 24px;
      padding: 2px 7px;
      font-size: 11px;
    }

    :host([size="sm"]) ::slotted(button),
    :host([size="sm"]) ::slotted(a) {
      min-height: 28px;
      padding: 4px 10px;
      font-size: 12px;
    }

    @media (prefers-reduced-motion: reduce) {
      ::slotted(button),
      ::slotted(a) {
        transition: none;
      }
    }
  `;

  render() {
    return '<slot></slot>';
  }

  _findControl() {
    const slot = this.$('slot');
    const nodes = slot && typeof slot.assignedElements === 'function'
      ? slot.assignedElements({ flatten: true })
      : this.children;
    for (let i = 0; nodes && i < nodes.length; i += 1) {
      if (nodes[i].tagName === 'BUTTON' || nodes[i].tagName === 'A') return nodes[i];
    }
    return null;
  }

  _isDisabled(ctrl) {
    if (!ctrl) return true;
    if (ctrl.disabled === true || ctrl.getAttribute?.('aria-disabled') === 'true') return true;
    try {
      return typeof ctrl.matches === 'function' && ctrl.matches(':disabled');
    } catch (_err) {
      return false;
    }
  }

  focus(options) {
    const ctrl = this._ctrl || this._findControl();
    if (ctrl && typeof ctrl.focus === 'function') ctrl.focus(options);
    else if (typeof super.focus === 'function') super.focus(options);
  }

  _snap() {
    if (this._s) this._s.snap(1);
    if (this._ctrl && this._ctrl.style) this._ctrl.style.transform = '';
  }

  _dispose() {
    this._snap();
    if (this._ctrl && typeof this._ctrl.removeEventListener === 'function') {
      for (const [ev, fn, cap] of this._listeners) {
        this._ctrl.removeEventListener(ev, fn, cap);
      }
    }
    this._listeners = [];
    this._ctrl = null;
    this.sleep();
  }

  _bind(ctrl) {
    if (ctrl === this._ctrl) return;
    this._dispose();
    if (!ctrl || typeof ctrl.addEventListener !== 'function') return;
    this._ctrl = ctrl;

    const hold = () => {
      if (this._isDisabled(ctrl) || fx.calm) return;
      this._s.to = HOLD_LOW;
      this.wake();
    };
    const release = () => {
      if (this._s.to !== 1) {
        this._s.to = 1;
        if (!fx.calm) this.wake();
      }
    };
    const onKeyDown = (e) => {
      if (!e) return;
      if (this._isDisabled(ctrl)) {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault?.();
          e.stopImmediatePropagation?.();
        }
        return;
      }
      if (!e.repeat && ctrl.tagName === 'BUTTON' && e.key === ' ') hold();
    };
    const onKeyUp = (e) => {
      if (e && e.key === ' ') release();
    };

    const entries = [
      ['pointerdown', hold, false],
      ['pointerup', release, false],
      ['pointerleave', release, false],
      ['pointercancel', release, false],
      ['blur', release, false],
      ['keydown', onKeyDown, true],
      ['keyup', onKeyUp, false],
    ];
    for (const [ev, fn, cap] of entries) ctrl.addEventListener(ev, fn, cap);
    this._listeners = entries;
  }

  setup() {
    this._ctrl = null;
    this._listeners = [];
    this._s = new Spring(1, 520, 15);

    this.$('slot')?.addEventListener?.('slotchange', () => this._bind(this._findControl()));
    this.addEventListener?.('click', (e) => {
      const ctrl = this._findControl();
      if (!ctrl) return;
      if (ctrl !== this._ctrl) this._bind(ctrl);
      const target = e && e.target;
      if (target && target !== ctrl && !ctrl.contains?.(target)) return;
      if (this._isDisabled(ctrl)) {
        e?.preventDefault?.();
        e?.stopImmediatePropagation?.();
        return;
      }
      this._s.to = 1;
      if (fx.calm) {
        this._snap();
        return;
      }
      this._s.x = Math.min(this._s.x, 0.8);
      this._s.v += 4;
      this.wake();
      const c = at(ctrl, 1, 0);
      if (c.w > 0 && c.h > 0) ticks(c.x - 8, c.y - 4, WEDGE_OPTS);
    }, true);

    this._bind(this._findControl());
  }

  onReconnect() {
    super.onReconnect();
    this._bind(this._findControl());
  }

  disconnectedCallback() {
    this._dispose();
    super.disconnectedCallback();
  }

  frame(dt) {
    const ctrl = this._ctrl;
    if (!ctrl || !this._s) return false;
    if (fx.calm) {
      this._snap();
      return false;
    }
    if (this._isDisabled(ctrl) && this._s.to !== 1) this._s.to = 1;
    this._s.step(dt);
    const done = this._s.settled(0.001, 0.01);
    if (done) this._s.snap();
    const y = this._s.x;
    if (ctrl.style) {
      ctrl.style.transform = Math.abs(y - 1) < 0.001
        ? ''
        : `rotate(0.000deg) scale(${(1 + (1 - y) * HOLD_WIDE).toFixed(4)}, ${y.toFixed(4)})`;
    }
    return !done;
  }

  onReducedMotion() {
    this._snap();
    super.onReducedMotion();
  }
}

fx.define('sakuga-action', SakugaAction);
})();
