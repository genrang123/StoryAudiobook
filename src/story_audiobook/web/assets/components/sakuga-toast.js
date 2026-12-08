/* <sakuga-toast>: Legacy demo/gallery live status notification fallback.
 * Never shadows upstream /assets/toast.js if already registered (fx.define skips duplicates);
 * retained for standalone /assets/components/demo.html compatibility. */
(() => {
'use strict';
const fx = window.SakugaFX;
if (!fx) return;
const { Spring, at, lines, puff, later } = fx;

class SakugaToast extends fx.Base {
  static observedAttributes = ['tone'];

  get tone() { return this.getAttribute('tone') || 'info'; }
  set tone(v) { this.setAttribute('tone', v || 'info'); }

  render() {
    return (
      '<div class="toast-box" part="toast" role="status" aria-live="polite" aria-atomic="true" hidden>' +
        '<span class="toast-dot" aria-hidden="true"></span>' +
        '<span class="toast-msg" part="message"></span>' +
      '</div>'
    );
  }

  setup() {
    this.box = this.$('.toast-box');
    this.msgEl = this.$('.toast-msg');
    this._y = new Spring(0, 440, 22);
    this._landed = true;
    this._token = 0;
    this._calmTimer = null;
  }

  _clearCalmTimer() {
    if (this._calmTimer) {
      clearTimeout(this._calmTimer);
      this._calmTimer = null;
    }
  }

  _emitLandingFx() {
    if (fx.calm || !this.box || this.box.hidden) return;
    const c = at(this.box, 1.0, 0.5);
    if (c.w <= 0 || c.h <= 0) return;
    lines(c.x + 4, c.y, { n: 3, dir: 0, len: 24, spread: 7, life: 0.24 });
    puff(c.x + 16, c.y + 2, { n: 3, size: 6.5, vx: 14, vy: -10, life: 0.44 });
  }

  show(message, { tone = 'info', durationMs = 0 } = {}) {
    if (!this.ready) return;
    this._clearCalmTimer();
    const tok = ++this._token;
    const cleanTone = tone === 'success' || tone === 'error' ? tone : 'info';
    this.setAttribute('tone', cleanTone);
    this.msgEl.textContent = String(message ?? '');
    this.box.hidden = false;

    if (fx.calm) {
      this._y.snap(0);
      this._landed = true;
      this.box.style.transform = '';
    } else {
      this._y.x = -18;
      this._y.v = 0;
      this._y.to = 0;
      this._landed = false;
      this.box.style.transform = 'translateY(-18px)';
      this.wake();
    }

    if (durationMs > 0) {
      if (fx.calm) {
        this._calmTimer = setTimeout(() => {
          if (this._token === tok) this.hide();
        }, durationMs);
      } else {
        later(durationMs, () => {
          if (this._token === tok) this.hide();
        });
      }
    }
  }

  hide() {
    if (!this.ready) return;
    this._token += 1;
    this._clearCalmTimer();
    this.box.hidden = true;
    this.box.style.transform = '';
    this._y.snap(0);
    this._landed = true;
    this.sleep();
  }

  frame(dt) {
    if (fx.calm || this.box.hidden) {
      this.onReducedMotion();
      return false;
    }
    this._y.step(dt);
    if (!this._landed && Math.abs(this._y.x) < 1.8) {
      this._landed = true;
      this._emitLandingFx();
    }
    if (this._y.settled(0.05, 0.2)) {
      this._y.snap(0);
      this.box.style.transform = '';
      return false;
    }
    this.box.style.transform = `translateY(${this._y.x.toFixed(2)}px)`;
    return true;
  }

  disconnectedCallback() {
    this._clearCalmTimer();
    super.disconnectedCallback();
  }

  onReducedMotion() {
    if (this._y) this._y.snap(0);
    if (this.box) this.box.style.transform = '';
    this._landed = true;
    super.onReducedMotion();
  }
}

fx.define('sakuga-toast', SakugaToast);
})();
