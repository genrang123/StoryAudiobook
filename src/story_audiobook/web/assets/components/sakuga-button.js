/* <sakuga-studio-button>: Legacy Studio native-control wrapper (slotted <button> / <a download>)
 * with flat rest state, volume-preserving spring squash, back-layer burst, and edge ticks.
 * Also registers <sakuga-button> as a non-shadowing fallback only when upstream /assets/button.js
 * is not loaded (e.g., standalone /assets/components/demo.html compatibility). */
(() => {
'use strict';
const fx = window.SakugaFX;
if (!fx) return;
const { at, squashy, burst, ticks, sfx, hollow } = fx;
const VALID_WORDS = new Set(['don', 'kachi', 'pon']);

class SakugaStudioButton extends fx.Base {
  static delegates = true;
  static observedAttributes = ['variant', 'size', 'loading', 'disabled', 'sfx'];

  get variant() { return (this.getAttribute('variant') || 'secondary').toLowerCase(); }
  set variant(v) { this.setAttribute('variant', v || 'secondary'); }

  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(v) { this.toggleAttribute('disabled', Boolean(v)); }

  get loading() { return this.hasAttribute('loading'); }
  set loading(v) { this.toggleAttribute('loading', Boolean(v)); }

  _findSlottedControl() {
    for (const child of this.children) {
      const tag = child.tagName;
      if (tag === 'BUTTON' || tag === 'A') return child;
    }
    return null;
  }

  render() {
    this._slotted = this._findSlottedControl();
    if (this._slotted) {
      return '<div class="btn-wrap" part="wrap"><slot></slot></div>';
    }
    return '<div class="btn-wrap" part="wrap"><button class="btn-native" part="button" type="button"><span class="btn-spinner" aria-hidden="true"></span><slot></slot></button></div>';
  }

  _activeControl() {
    return this._slotted || this._nativeBtn;
  }

  focus(options) {
    const ctrl = this._activeControl();
    if (ctrl && typeof ctrl.focus === 'function') ctrl.focus(options);
    else super.focus(options);
  }

  _syncControlState() {
    const ctrl = this._activeControl();
    if (!ctrl) return;
    const isBusy = this.loading;
    const isOff = this.disabled || isBusy;
    if (isBusy) ctrl.setAttribute('aria-busy', 'true');
    else ctrl.removeAttribute('aria-busy');

    if (ctrl.tagName === 'BUTTON') {
      ctrl.disabled = isOff;
    } else if (ctrl.tagName === 'A') {
      if (isOff) {
        ctrl.setAttribute('aria-disabled', 'true');
        if (!ctrl.hasAttribute('data-sk-prev-tabindex') && ctrl.hasAttribute('tabindex')) {
          ctrl.setAttribute('data-sk-prev-tabindex', ctrl.getAttribute('tabindex'));
        }
        ctrl.setAttribute('tabindex', '-1');
      } else {
        ctrl.removeAttribute('aria-disabled');
        if (ctrl.hasAttribute('data-sk-prev-tabindex')) {
          ctrl.setAttribute('tabindex', ctrl.getAttribute('data-sk-prev-tabindex'));
          ctrl.removeAttribute('data-sk-prev-tabindex');
        } else {
          ctrl.removeAttribute('tabindex');
        }
      }
    }
  }

  _isBlocked() {
    const ctrl = this._activeControl();
    return Boolean(
      this.disabled ||
      this.loading ||
      (ctrl && (ctrl.disabled || ctrl.getAttribute('aria-disabled') === 'true'))
    );
  }

  _resolveSfxWord() {
    const attr = (this.getAttribute('sfx') || 'auto').toLowerCase();
    if (attr === 'none') return null;
    if (VALID_WORDS.has(attr)) return attr;
    if (attr === 'auto') return this.variant === 'primary' ? 'don' : null;
    return null;
  }

  _fireHit() {
    const isPrimary = this.variant === 'primary';
    if (!fx.calm) {
      this.press.pop.x = isPrimary ? 1.07 : 1.035;
      this.wake();
      const c = at(this.wrap);
      if (c.w > 0 && c.h > 0) {
        if (isPrimary) {
          const back = this.backLayer();
          burst(c.x, c.y, {
            r: Math.min(46, Math.max(28, c.h * 0.92)),
            spikes: 11,
            life: 0.32,
            layer: back,
          });
          ticks(c.x + c.w * 0.46, c.y - c.h * 0.36, { n: 3, r: 6, len: 10, dir: -0.65, fan: 0.45, life: 0.36 });
          ticks(c.x - c.w * 0.46, c.y + c.h * 0.32, { n: 2, r: 5, len: 8, dir: 2.55, fan: 0.45, life: 0.32 });
        } else {
          ticks(c.x + c.w * 0.44, c.y - c.h * 0.34, { n: 3, r: 5, len: 8, dir: -0.7, fan: 0.46, life: 0.30 });
        }
        const wordName = this._resolveSfxWord();
        if (wordName) {
          sfx(wordName, c.x + Math.min(44, c.w * 0.34), c.y - c.h * 0.5 - 36, {
            size: 56,
            life: 0.68,
            rot: -0.14,
            ...hollow(),
          });
        }
      }
    }
  }

  _bindControl(ctrl) {
    if (!ctrl || ctrl._skBtnBound) return;
    ctrl._skBtnBound = true;
    ctrl.addEventListener('pointerdown', () => {
      if (this._isBlocked() || fx.calm) return;
      const isPrimary = this.variant === 'primary';
      this.press.s.to = isPrimary ? 0.80 : 0.88;
      this.wake();
    });
    for (const ev of ['pointerup', 'pointerleave', 'pointercancel', 'blur']) {
      ctrl.addEventListener(ev, () => {
        if (this.press.s.to !== 1) {
          this.press.s.to = 1;
          if (!fx.calm) this.wake();
        }
      });
    }
    ctrl.addEventListener('keydown', (e) => {
      if ((e.key === ' ' || e.key === 'Enter') && !this._isBlocked() && !fx.calm) {
        const isPrimary = this.variant === 'primary';
        this.press.s.to = isPrimary ? 0.84 : 0.90;
        this.wake();
      }
    });
    ctrl.addEventListener('keyup', (e) => {
      if ((e.key === ' ' || e.key === 'Enter') && this.press.s.to !== 1) {
        this.press.s.to = 1;
        if (!fx.calm) this.wake();
      }
    });
    ctrl.addEventListener('click', (e) => {
      if (this._isBlocked()) {
        e.preventDefault();
        e.stopImmediatePropagation();
        return;
      }
      this.press.s.to = 1;
      this._fireHit();
    }, true);
  }

  setup() {
    this.wrap = this.$('.btn-wrap');
    this._nativeBtn = this.$('.btn-native');
    this.press = squashy(this.wrap, {
      low: this.variant === 'primary' ? 0.80 : 0.88,
      wide: this.variant === 'primary' ? 0.55 : 0.35,
      k: 560,
      d: 15,
      onWake: () => this.wake(),
      isDisabled: () => this._isBlocked(),
    });
    const ctrl = this._activeControl();
    this._bindControl(ctrl);
    this._syncControlState();
  }

  attributeChangedCallback(name) {
    if (!this.ready) return;
    if (name === 'loading' || name === 'disabled') {
      this._syncControlState();
    }
  }

  frame(dt) {
    return this.press.step(dt);
  }

  onReducedMotion() {
    if (this.press) this.press.snap();
    super.onReducedMotion();
  }
}

class SakugaButtonLegacyCompat extends SakugaStudioButton {}

fx.define('sakuga-studio-button', SakugaStudioButton);
// Never shadow upstream /assets/button.js if already registered; keep demo.html compatible.
fx.define('sakuga-button', SakugaButtonLegacyCompat);
})();
