/* <sakuga-checkbox>: Form-associated native <input type="checkbox"> with
 * indeterminate support, volume-preserving squash, and crisp slash + shards on check. */
(() => {
'use strict';
const fx = window.SakugaFX;
if (!fx) return;
const { at, squashy, slash, shards, puff } = fx;

class SakugaCheckbox extends fx.Base {
  static formAssociated = true;
  static delegates = true;
  static observedAttributes = ['checked', 'value', 'name', 'label', 'required', 'disabled', 'indeterminate'];

  render() {
    return (
      '<label class="cb-label" part="label">' +
        '<span class="cb-control" part="control">' +
          '<input type="checkbox">' +
          '<span class="cb-box" part="box">' +
            '<svg class="cb-mark cb-mark-check" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.2 6.4 4.8 9l5-5.8"/></svg>' +
            '<svg class="cb-mark cb-mark-dash" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M2.5 6h7"/></svg>' +
          '</span>' +
        '</span>' +
        '<span class="cb-text" part="text"></span>' +
      '</label>'
    );
  }

  get checked() { return this.input ? this.input.checked : this.hasAttribute('checked'); }
  set checked(v) {
    const on = Boolean(v);
    if (this.input) {
      this.input.checked = on;
      this.input.indeterminate = false;
      this._syncFormState();
    } else {
      this.toggleAttribute('checked', on);
    }
  }

  get indeterminate() { return this.input ? this.input.indeterminate : this.hasAttribute('indeterminate'); }
  set indeterminate(v) {
    const on = Boolean(v);
    if (this.input) {
      this.input.indeterminate = on;
    } else {
      this.toggleAttribute('indeterminate', on);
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

  setup() {
    this.input = this.$('input');
    this.box = this.$('.cb-box');
    this.textEl = this.$('.cb-text');

    this._defaultChecked = this.hasAttribute('checked');
    this.input.checked = this._defaultChecked;
    this.input.indeterminate = this.hasAttribute('indeterminate');
    this._syncAttributes();

    this.press = squashy(this.box, {
      low: 0.80,
      wide: 0.48,
      k: 560,
      d: 15,
      onWake: () => this.wake(),
      isDisabled: () => this.disabled || Boolean(this.input && this.input.disabled),
    });

    this.input.addEventListener('pointerdown', () => {
      if (this.input.disabled || fx.calm) return;
      this.press.s.to = 0.80;
      this.wake();
    });
    for (const ev of ['pointerup', 'pointerleave', 'pointercancel', 'blur']) {
      this.input.addEventListener(ev, () => {
        if (this.press.s.to !== 1) {
          this.press.s.to = 1;
          if (!fx.calm) this.wake();
        }
      });
    }

    this.input.addEventListener('change', () => {
      const on = this.input.checked;
      this._syncFormState();
      this.press.s.to = 1;
      if (!fx.calm) {
        this.press.pop.x = on ? 1.14 : 0.94;
        this.wake();
        const c = at(this.box);
        if (c.w > 0 && c.h > 0) {
          if (on) {
            slash(c.x + 8, c.y - 4, { len: 36, ang: -0.65, thick: 5.5, life: 0.30 });
            shards(c.x + 6, c.y - 4, { n: 3, size: 3.2, speed: 105, life: 0.36, dir: -0.8, arc: 1.1, grav: 280 });
          } else {
            puff(c.x, c.y, { n: 3, size: 5.5, vy: -10, life: 0.36 });
          }
        }
      }
      this.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    });
  }

  attributeChangedCallback(name) {
    if (!this.input) return;
    if (name === 'checked') {
      this.input.checked = this.hasAttribute('checked');
      this._syncFormState();
    } else if (name === 'indeterminate') {
      this.input.indeterminate = this.hasAttribute('indeterminate');
    } else {
      this._syncAttributes();
    }
  }

  formResetCallback() {
    if (!this.input) return;
    this.input.indeterminate = false;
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
    return this.press.step(dt);
  }

  onReducedMotion() {
    if (this.press) this.press.snap();
    super.onReducedMotion();
  }
}

fx.define('sakuga-checkbox', SakugaCheckbox);
})();
