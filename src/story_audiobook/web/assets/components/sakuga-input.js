/* <sakuga-input>: Form-associated native <input> with subtle caret dust puffs
 * during fast consecutive typing (skipped for IME composition, passwords, and reduced motion). */
(() => {
'use strict';
const fx = window.SakugaFX;
if (!fx) return;
const { Spring, clamp, rnd, puff, ticks } = fx;

const MIRRORED_ATTRS = [
  'type', 'placeholder', 'autocomplete', 'min', 'max', 'step', 'minlength', 'maxlength', 'pattern',
];
let measureCtx = null;

function measurePrefixWidth(input, prefix) {
  if (!prefix) return 0;
  try {
    if (!measureCtx) {
      const c = document.createElement('canvas');
      measureCtx = c && typeof c.getContext === 'function' ? c.getContext('2d') : null;
    }
    if (!measureCtx) return prefix.length * 7.5;
    const cs = window.getComputedStyle(input);
    measureCtx.font = cs.font || `${cs.fontWeight || '500'} ${cs.fontSize || '13.5px'} ${cs.fontFamily || 'sans-serif'}`;
    return measureCtx.measureText(prefix).width;
  } catch (_err) {
    return prefix.length * 7.5;
  }
}

class SakugaInput extends fx.Base {
  static formAssociated = true;
  static delegates = true;
  static observedAttributes = [
    'type', 'name', 'value', 'label', 'aria-label', 'placeholder', 'required', 'disabled',
    'readonly', 'autocomplete', 'min', 'max', 'step', 'minlength', 'maxlength', 'pattern',
  ];

  render() {
    return (
      '<div class="in-field" part="field">' +
        '<label class="in-label" part="label" for="sk-in"></label>' +
        '<div class="in-wrap" part="control">' +
          '<input id="sk-in" part="input" type="text">' +
        '</div>' +
      '</div>'
    );
  }

  get value() { return this.input ? this.input.value : (this.getAttribute('value') ?? ''); }
  set value(v) {
    const str = v === null || v === undefined ? '' : String(v);
    if (this.input) {
      this.input.value = str;
      this._syncFormState();
    } else {
      this.setAttribute('value', str);
    }
  }

  get name() { return this.getAttribute('name') || ''; }
  set name(v) { if (v === null || v === undefined) this.removeAttribute('name'); else this.setAttribute('name', String(v)); }

  get type() { return this.getAttribute('type') || 'text'; }
  set type(v) { this.setAttribute('type', v || 'text'); }

  get label() { return this.getAttribute('label') || ''; }
  set label(v) { if (v === null || v === undefined) this.removeAttribute('label'); else this.setAttribute('label', String(v)); }

  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(v) { this.toggleAttribute('disabled', Boolean(v)); }

  get required() { return this.hasAttribute('required'); }
  set required(v) { this.toggleAttribute('required', Boolean(v)); }

  get readOnly() { return this.hasAttribute('readonly'); }
  set readOnly(v) { this.toggleAttribute('readonly', Boolean(v)); }

  get validity() { return this.internals ? this.internals.validity : this.input?.validity; }
  get validationMessage() { return this.internals ? this.internals.validationMessage : (this.input?.validationMessage || ''); }
  checkValidity() { return this.internals ? this.internals.checkValidity() : (this.input ? this.input.checkValidity() : true); }
  reportValidity() { return this.internals ? this.internals.reportValidity() : (this.input ? this.input.reportValidity() : true); }

  select() {
    if (this.input && typeof this.input.select === 'function') this.input.select();
  }

  _syncFormState() {
    if (!this.internals || !this.input) return;
    this.internals.setFormValue(this.input.disabled ? null : this.input.value);
    if (this.input.disabled) {
      this.internals.setValidity({});
    } else {
      this.internals.setValidity(this.input.validity, this.input.validationMessage, this.input);
    }
  }

  _syncAttributes() {
    if (!this.input) return;
    for (const attr of MIRRORED_ATTRS) {
      if (this.hasAttribute(attr)) {
        this.input.setAttribute(attr, this.getAttribute(attr) || '');
      } else if (attr === 'type') {
        this.input.type = 'text';
      } else {
        this.input.removeAttribute(attr);
      }
    }
    this.input.disabled = this.disabled;
    this.input.required = this.required;
    this.input.readOnly = this.readOnly;
    const lbl = this.getAttribute('label') || '';
    const ariaLbl = this.getAttribute('aria-label') || '';
    this.labelEl.textContent = lbl;
    const accessibleName = ariaLbl || lbl;
    if (accessibleName) this.input.setAttribute('aria-label', accessibleName);
    else this.input.removeAttribute('aria-label');
    this._syncFormState();
  }

  _spawnCaretDust() {
    if (fx.calm || this._composing) return;
    if ((this.input.type || 'text').toLowerCase() === 'password') return;
    const rect = this.input.getBoundingClientRect();
    if (!rect || rect.width < 40 || rect.height < 16 || rect.top < 14) return;

    const cs = window.getComputedStyle(this.input);
    const padLeft = parseFloat(cs.paddingLeft) || 11;
    let caretIdx = this.input.value.length;
    try {
      if (typeof this.input.selectionStart === 'number') {
        caretIdx = this.input.selectionStart;
      }
    } catch (_err) {
      // Some input types (e.g. number) disallow selectionStart.
    }
    const prefix = this.input.value.slice(0, caretIdx);
    const textW = measurePrefixWidth(this.input, prefix);
    const localX = clamp(padLeft + textW - (this.input.scrollLeft || 0), 10, rect.width - 10);
    const pageX = rect.left + (window.scrollX || 0) + localX;
    const pageY = rect.top + (window.scrollY || 0) + 4;

    puff(pageX, pageY, { n: 2, size: 4.0, vx: rnd(-10, 10), vy: -18, life: 0.34, spread: 0.7 });
    if (this._streak >= 3) {
      ticks(pageX, pageY - 2, { n: 2, r: 4, len: 6, dir: -Math.PI / 2, fan: 0.7, life: 0.26 });
    }
  }

  setup() {
    this.labelEl = this.$('.in-label');
    this.wrap = this.$('.in-wrap');
    this.input = this.$('input');

    this._defaultValue = this.getAttribute('value') ?? '';
    this.input.value = this._defaultValue;
    this._composing = false;
    this._lastTypeTs = 0;
    this._streak = 0;
    this._nudge = new Spring(0, 620, 26);

    this._syncAttributes();

    this.input.addEventListener('compositionstart', () => { this._composing = true; });
    this.input.addEventListener('compositionend', () => { this._composing = false; });

    this.input.addEventListener('input', (e) => {
      this._syncFormState();
      if (e && e.isComposing) return;
      if (fx.calm) return;

      const ts = fx.paused ? fx.now * 1000 : performance.now();
      const gap = ts - this._lastTypeTs;
      this._lastTypeTs = ts;
      if (gap > 0 && gap < 340) {
        this._streak += 1;
      } else {
        this._streak = 1;
      }

      if (this._streak >= 2 || (this.input.value && this.input.value.length >= 2)) {
        this._spawnCaretDust();
        this._nudge.v = clamp(this._nudge.v + 16, -24, 24);
        this.wake();
      }
    });

    this.input.addEventListener('change', () => {
      this._syncFormState();
      this.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    });
  }

  attributeChangedCallback(name, _, v) {
    if (!this.input) return;
    if (name === 'value') {
      this.input.value = v ?? '';
      this._syncFormState();
    } else {
      this._syncAttributes();
    }
  }

  formResetCallback() {
    if (!this.input) return;
    this.value = this._defaultValue;
  }

  formDisabledCallback(disabled) {
    if (!this.input) return;
    this.input.disabled = Boolean(disabled) || this.disabled;
    this._syncFormState();
  }

  formStateRestoreCallback(state) {
    if (typeof state === 'string') this.value = state;
  }

  frame(dt) {
    if (fx.calm) {
      this.onReducedMotion();
      return false;
    }
    this._nudge.step(dt);
    if (this._nudge.settled(0.02, 0.1)) {
      this._nudge.snap(0);
      this.wrap.style.transform = '';
      return false;
    }
    const dy = clamp(this._nudge.x, -1.8, 1.8);
    this.wrap.style.transform = `translateY(${dy.toFixed(2)}px)`;
    return true;
  }

  onReducedMotion() {
    if (this._nudge) this._nudge.snap(0);
    if (this.wrap) this.wrap.style.transform = '';
    super.onReducedMotion();
  }
}

fx.define('sakuga-input', SakugaInput);
})();
