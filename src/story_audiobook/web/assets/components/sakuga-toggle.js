/* <sakuga-toggle>: Form-associated switch (<input type="checkbox" role="switch">)
 * Plain flat switch at rest; spring-driven thumb travel with stretch, ticks+glint on, puff off. */
(() => {
'use strict';
const fx = window.SakugaFX;
if (!fx) return;
const { Spring, at, ticks, kira, puff } = fx;
const TRAVEL = 18;

class SakugaToggle extends fx.Base {
  static formAssociated = true;
  static delegates = true;
  static observedAttributes = ['checked', 'value', 'name', 'label', 'required', 'disabled'];

  render() {
    return (
      '<label class="tg-label" part="label">' +
        '<span class="tg-control" part="control">' +
          '<input type="checkbox" role="switch">' +
          '<span class="tg-track" part="track"></span>' +
          '<span class="tg-thumb" part="thumb"></span>' +
        '</span>' +
        '<span class="tg-text" part="text"></span>' +
      '</label>'
    );
  }

  get checked() { return this.input ? this.input.checked : this.hasAttribute('checked'); }
  set checked(v) {
    const on = Boolean(v);
    if (this.input) {
      this.input.checked = on;
      this.pos.snap(on ? 1 : 0);
      this.press.snap(1);
      this._paintThumb();
      this._syncFormState();
    } else {
      this.toggleAttribute('checked', on);
    }
  }

  get value() { return this.getAttribute('value') ?? 'on'; }
  set value(v) {
    if (v === null || v === undefined) this.removeAttribute('value');
    else this.setAttribute('value', String(v));
  }

  get name() { return this.getAttribute('name') || ''; }
  set name(v) { if (v === null || v === undefined) this.removeAttribute('name'); else this.setAttribute('name', String(v)); }

  get label() { return this.getAttribute('label') || ''; }
  set label(v) { if (v === null || v === undefined) this.removeAttribute('label'); else this.setAttribute('label', String(v)); }

  get required() { return this.hasAttribute('required'); }
  set required(v) { this.toggleAttribute('required', Boolean(v)); }

  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(v) { this.toggleAttribute('disabled', Boolean(v)); }

  get validity() { return this.internals ? this.internals.validity : this.input?.validity; }
  get validationMessage() { return this.internals ? this.internals.validationMessage : (this.input?.validationMessage || ''); }
  checkValidity() { return this.internals ? this.internals.checkValidity() : (this.input ? this.input.checkValidity() : true); }
  reportValidity() { return this.internals ? this.internals.reportValidity() : (this.input ? this.input.reportValidity() : true); }

  _syncFormState() {
    if (!this.internals || !this.input) return;
    this.internals.setFormValue(!this.input.disabled && this.input.checked ? this.value : null);
    if (this.input.disabled) {
      this.internals.setValidity({});
    } else {
      this.internals.setValidity(this.input.validity, this.input.validationMessage, this.input);
    }
  }

  _syncAttributes() {
    if (!this.input) return;
    this.input.disabled = this.disabled;
    this.input.required = this.required;
    const lbl = this.getAttribute('label') || '';
    this.textEl.textContent = lbl;
    if (lbl) this.input.setAttribute('aria-label', lbl);
    else this.input.removeAttribute('aria-label');
    this._syncFormState();
  }

  _paintThumb() {
    if (!this.thumb) return;
    const x = this.pos.x;
    const v = this.pos.v;
    const py = this.press.x;
    const stretch = 1 + Math.min(0.45, Math.abs(v) * 0.06);
    const sx = stretch * (1 + (1 - py) * 0.45);
    const sy = py / Math.sqrt(stretch);
    const px = x * TRAVEL;
    if (Math.abs(sx - 1) < 0.002 && Math.abs(sy - 1) < 0.002) {
      this.thumb.style.transform = px === 0 ? '' : `translateX(${px.toFixed(2)}px)`;
    } else {
      this.thumb.style.transform = `translateX(${px.toFixed(2)}px) scale(${sx.toFixed(4)}, ${sy.toFixed(4)})`;
    }
  }

  setup() {
    this.control = this.$('.tg-control');
    this.input = this.$('input');
    this.thumb = this.$('.tg-thumb');
    this.textEl = this.$('.tg-text');

    this._defaultChecked = this.hasAttribute('checked');
    this.input.checked = this._defaultChecked;

    this.pos = new Spring(this.input.checked ? 1 : 0, 540, 22);
    this.press = new Spring(1, 560, 16);
    this._syncAttributes();
    this._paintThumb();

    this.input.addEventListener('pointerdown', () => {
      if (this.input.disabled || fx.calm) return;
      this.press.to = 0.82;
      this.wake();
    });
    for (const ev of ['pointerup', 'pointerleave', 'pointercancel', 'blur']) {
      this.input.addEventListener(ev, () => {
        if (this.press.to !== 1) {
          this.press.to = 1;
          if (!fx.calm) this.wake();
        }
      });
    }

    this.input.addEventListener('change', () => {
      const on = this.input.checked;
      this._syncFormState();
      this.press.to = 1;
      if (fx.calm) {
        this.pos.snap(on ? 1 : 0);
        this.press.snap(1);
        this._paintThumb();
      } else {
        this.pos.to = on ? 1 : 0;
        this.wake();
        const c = at(this.control, on ? 0.80 : 0.20, 0.5);
        if (c.w > 0 && c.h > 0) {
          if (on) {
            ticks(c.x + 6, c.y - 6, { n: 3, r: 5, len: 9, dir: -0.7, fan: 0.48, life: 0.36 });
            kira(c.x + 10, c.y - 10, { r: 6.5, life: 0.42 });
          } else {
            puff(c.x - 4, c.y - 2, { n: 3, size: 6, vx: -14, vy: -12, life: 0.42 });
          }
        }
      }
      this.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    });
  }

  attributeChangedCallback(name) {
    if (!this.input) return;
    if (name === 'checked') {
      const on = this.hasAttribute('checked');
      this.input.checked = on;
      this.pos.snap(on ? 1 : 0);
      this.press.snap(1);
      this._paintThumb();
      this._syncFormState();
    } else {
      this._syncAttributes();
    }
  }

  formResetCallback() {
    if (!this.input) return;
    this.checked = this._defaultChecked;
  }

  formDisabledCallback(disabled) {
    if (!this.input) return;
    this.input.disabled = Boolean(disabled) || this.disabled;
    this._syncFormState();
  }

  formStateRestoreCallback(state) {
    this.checked = state !== null && state !== undefined && state !== '';
  }

  frame(dt) {
    if (fx.calm) {
      this.onReducedMotion();
      return false;
    }
    this.pos.step(dt);
    this.press.step(dt);
    const pDone = this.pos.settled(0.001, 0.01);
    const sDone = this.press.settled(0.001, 0.01);
    if (pDone) this.pos.snap();
    if (sDone) this.press.snap();
    this._paintThumb();
    return !(pDone && sDone);
  }

  onReducedMotion() {
    if (this.pos) this.pos.snap(this.checked ? 1 : 0);
    if (this.press) this.press.snap(1);
    this._paintThumb();
    super.onReducedMotion();
  }
}

fx.define('sakuga-toggle', SakugaToggle);
})();
