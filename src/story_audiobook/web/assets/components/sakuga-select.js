/* <sakuga-select>: Form-associated native <select> wrapper with synchronous
 * dynamic <option>/<optgroup> mirroring, subtle squash, and chevron ticks. */
(() => {
'use strict';
const fx = window.SakugaFX;
if (!fx) return;
const { at, squashy, ticks } = fx;

const supportsBaseSelect = () => (
  typeof CSS !== 'undefined' &&
  typeof CSS.supports === 'function' &&
  CSS.supports('appearance', 'base-select')
);

class SakugaSelect extends fx.Base {
  static formAssociated = true;
  static delegates = true;
  static fromChildren = true;
  static observedAttributes = ['name', 'value', 'label', 'required', 'disabled'];

  render() {
    return (
      '<div class="sel-wrap" part="control">' +
        '<select part="select"></select>' +
        '<span class="sel-chev" part="chevron" aria-hidden="true">' +
          '<svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
            '<path d="m4 6 4 4 4-4"/>' +
          '</svg>' +
        '</span>' +
      '</div>'
    );
  }

  get form() { return this.internals ? this.internals.form : null; }

  get name() { return this.getAttribute('name') || ''; }
  set name(v) { if (v === null || v === undefined) this.removeAttribute('name'); else this.setAttribute('name', String(v)); }

  get label() { return this.getAttribute('label') || ''; }
  set label(v) { if (v === null || v === undefined) this.removeAttribute('label'); else this.setAttribute('label', String(v)); }

  get required() { return this.hasAttribute('required'); }
  set required(v) { this.toggleAttribute('required', Boolean(v)); }

  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(v) { this.toggleAttribute('disabled', Boolean(v)); }

  get options() {
    this._syncOptionsIfNeeded();
    return this.sel ? this.sel.options : [];
  }

  get selectedIndex() {
    this._syncOptionsIfNeeded();
    return this.sel ? this.sel.selectedIndex : -1;
  }
  set selectedIndex(i) {
    this._syncOptionsIfNeeded();
    if (!this.sel) return;
    this._hasSelection = true;
    this._pendingValue = undefined;
    if (this.sel.selectedIndex !== i) {
      this.sel.selectedIndex = i;
    }
    this._syncFormState();
  }

  get value() {
    this._syncOptionsIfNeeded();
    if (this.sel) return this.sel.value;
    return this._pendingValue !== undefined ? this._pendingValue : (this.getAttribute('value') ?? '');
  }
  set value(v) {
    const str = v === null || v === undefined ? '' : String(v);
    this._pendingValue = str;
    if (this.sel) {
      this._syncOptionsIfNeeded();
      this._hasSelection = true;
      if (this.sel.value !== str) {
        this.sel.value = str;
      }
      this._pendingValue = undefined;
      this._syncFormState();
    } else {
      this.setAttribute('value', str);
    }
  }

  get validity() { return this.internals ? this.internals.validity : this.sel?.validity; }
  get validationMessage() { return this.internals ? this.internals.validationMessage : (this.sel?.validationMessage || ''); }
  checkValidity() { return this.internals ? this.internals.checkValidity() : (this.sel ? this.sel.checkValidity() : true); }
  reportValidity() { return this.internals ? this.internals.reportValidity() : (this.sel ? this.sel.reportValidity() : true); }

  _childrenSignature() {
    const parts = [];
    const walk = (parent) => {
      for (const node of parent.children) {
        if (node.tagName === 'OPTGROUP') {
          parts.push(['G', node.getAttribute('label') || '', node.disabled || node.hasAttribute('disabled') ? 1 : 0]);
          walk(node);
        } else if (node.tagName === 'OPTION') {
          const val = node.hasAttribute('value') ? node.getAttribute('value') : node.textContent;
          parts.push([
            'O',
            val,
            node.textContent,
            node.disabled || node.hasAttribute('disabled') ? 1 : 0,
            node.hasAttribute('selected') ? 1 : 0,
          ]);
        }
      }
    };
    walk(this);
    return JSON.stringify(parts);
  }

  _syncOptionsIfNeeded() {
    if (!this.sel) return;
    const sig = this._childrenSignature();
    if (sig !== this._lastSig) this._syncOptions(sig);
  }

  _clearSelectOptions() {
    if (!this.sel) return;
    if (!this._selBtn) {
      this.sel.textContent = '';
      return;
    }
    let node = this.sel.firstChild;
    while (node) {
      const next = node.nextSibling;
      if (node !== this._selBtn) {
        this.sel.removeChild(node);
      }
      node = next;
    }
  }

  _syncOptions(precomputedSig) {
    if (!this.sel) return;
    const prevCount = this.sel.options.length;
    const prevSelectedIndex = this.sel.selectedIndex;
    const prevValue = prevSelectedIndex >= 0 ? this.sel.value : '';
    const hasPending = this._pendingValue !== undefined;
    const pendingVal = this._pendingValue;

    const frag = document.createDocumentFragment();
    let defaultSelectedVal = null;
    const cloneOption = (src) => {
      const opt = document.createElement('option');
      opt.value = src.hasAttribute('value') ? src.getAttribute('value') : src.textContent;
      opt.textContent = src.textContent;
      opt.disabled = Boolean(src.disabled || src.hasAttribute('disabled'));
      if (src.hasAttribute('selected')) {
        opt.defaultSelected = true;
        defaultSelectedVal = opt.value;
      }
      return opt;
    };

    for (const child of this.children) {
      if (child.tagName === 'OPTGROUP') {
        const grp = document.createElement('optgroup');
        grp.label = child.getAttribute('label') || '';
        grp.disabled = Boolean(child.disabled || child.hasAttribute('disabled'));
        for (const sub of child.children) {
          if (sub.tagName === 'OPTION') grp.appendChild(cloneOption(sub));
        }
        frag.appendChild(grp);
      } else if (child.tagName === 'OPTION') {
        frag.appendChild(cloneOption(child));
      }
    }

    this._clearSelectOptions();
    this.sel.appendChild(frag);
    this._lastSig = precomputedSig !== undefined ? precomputedSig : this._childrenSignature();

    const opts = Array.from(this.sel.options);
    const hasOptionValue = (val) => opts.some((o) => o.value === val);

    if (opts.length === 0) {
      this.sel.selectedIndex = -1;
      this._syncFormState();
      return;
    }

    if (hasPending) {
      this.sel.value = String(pendingVal);
      this._hasSelection = true;
      this._pendingValue = undefined;
    } else if (this._hasSelection) {
      if (prevSelectedIndex >= 0 && hasOptionValue(prevValue)) {
        this.sel.value = prevValue;
      } else if (prevCount > 0 && prevSelectedIndex === -1 && defaultSelectedVal === null) {
        this.sel.selectedIndex = -1;
      } else if (defaultSelectedVal !== null) {
        this.sel.value = defaultSelectedVal;
      }
    } else if (this.hasAttribute('value') && hasOptionValue(this.getAttribute('value'))) {
      this.sel.value = this.getAttribute('value');
      this._hasSelection = true;
    } else if (defaultSelectedVal !== null) {
      this.sel.value = defaultSelectedVal;
      this._hasSelection = true;
    } else {
      this._hasSelection = true;
    }

    if (this._initialValue === undefined && opts.length > 0) {
      this._initialValue = this.sel.value;
    }
    this._syncFormState();
  }

  _isEffectivelyDisabled() {
    return this.disabled || Boolean(this._formDisabled) || Boolean(this.sel && this.sel.disabled);
  }

  _syncAttributes() {
    if (!this.sel) return;
    const nextDisabled = this.disabled || Boolean(this._formDisabled);
    if (this.sel.disabled !== nextDisabled) {
      this.sel.disabled = nextDisabled;
    }
    const nextRequired = this.required;
    if (this.sel.required !== nextRequired) {
      this.sel.required = nextRequired;
    }
    const lbl = this.getAttribute('label');
    if (lbl) {
      if (this.sel.getAttribute('aria-label') !== lbl) this.sel.setAttribute('aria-label', lbl);
    } else if (this.sel.hasAttribute('aria-label')) {
      this.sel.removeAttribute('aria-label');
    }
    this._syncFormState();
  }

  _syncFormState() {
    if (!this.internals || !this.sel) return;
    this.internals.setFormValue(this.sel.disabled ? null : this.sel.value);
    if (this.sel.disabled) {
      this.internals.setValidity({});
    } else {
      this.internals.setValidity(this.sel.validity, this.sel.validationMessage, this.sel);
    }
  }

  _onMutations(records) {
    if (!Array.isArray(records) || records.length === 0) return;
    const relevant = records.some((rec) => {
      if (rec.type === 'attributes') {
        if (rec.target === this) return false;
        const tag = rec.target && rec.target.tagName;
        return tag === 'OPTION' || tag === 'OPTGROUP';
      }
      return true;
    });
    if (relevant) this._syncOptionsIfNeeded();
  }

  _observeOptions() {
    if (!this._mo) return;
    this._mo.observe(this, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['value', 'disabled', 'selected', 'label'],
      characterData: true,
    });
  }

  setup() {
    this.wrap = this.$('.sel-wrap');
    this.sel = this.$('select');
    this.chev = this.$('.sel-chev');
    this._selBtn = null;
    if (this.sel && supportsBaseSelect()) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sel-btn';
      btn.setAttribute('part', 'button');
      const sc = document.createElement('selectedcontent');
      sc.className = 'sel-val';
      btn.appendChild(sc);
      this.sel.appendChild(btn);
      this._selBtn = btn;
    }
    this._lastSig = '';
    this._initialValue = undefined;
    this._hasSelection = false;
    this._formDisabled = Boolean(this._formDisabled) || (
      typeof this.matches === 'function' && !this.disabled && this.matches(':disabled')
    );
    this._pendingValue = this.hasAttribute('value') ? this.getAttribute('value') : undefined;

    this.press = squashy(this.wrap, {
      low: 0.94,
      wide: 0.25,
      k: 560,
      d: 18,
      onWake: () => this.wake(),
      isDisabled: () => this._isEffectivelyDisabled(),
    });
    this._syncOptions();
    this._syncAttributes();

    this.sel.addEventListener('input', () => {
      this._hasSelection = true;
      this._syncFormState();
    });

    this.sel.addEventListener('change', (e) => {
      if (e && e.composed) e.stopPropagation();
      this._hasSelection = true;
      this._pendingValue = undefined;
      if (this.press) this.press.releaseUp();
      this._syncFormState();
      if (!fx.calm) {
        this.press.pop.x = 1.03;
        this.wake();
        const c = this.chev ? at(this.chev) : null;
        if (c && c.w > 0 && c.h > 0) {
          ticks(c.x + 8, c.y - 6, { n: 3, r: 5, len: 8, dir: -0.65, fan: 0.45, life: 0.34 });
        } else {
          const b = at(this.wrap || this.sel, 1, 0);
          if (b.w > 0 && b.h > 0) {
            ticks(b.x - 6, b.y + 4, { n: 3, r: 5, len: 8, dir: -0.65, fan: 0.45, life: 0.34 });
          }
        }
      }
      this.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    });

    if (typeof MutationObserver === 'function') {
      this._mo = new MutationObserver((records) => this._onMutations(records));
      this._observeOptions();
    }
  }

  disconnectedCallback() {
    if (this._mo) this._mo.disconnect();
    super.disconnectedCallback();
  }

  onReconnect() {
    this._observeOptions();
    this._syncOptionsIfNeeded();
  }

  attributeChangedCallback(name, oldVal, newVal) {
    if (!this.sel) return;
    if (name === 'value') {
      if (oldVal === newVal) return;
      const next = newVal === null ? '' : newVal;
      this._pendingValue = next;
      this._syncOptionsIfNeeded();
      if (this.sel.options.length > 0) {
        this.sel.value = next;
        this._hasSelection = true;
        this._pendingValue = undefined;
      }
      this._syncFormState();
    } else {
      this._syncAttributes();
    }
  }

  formResetCallback() {
    if (!this.sel) return;
    this._syncOptionsIfNeeded();
    this._pendingValue = undefined;
    const opts = Array.from(this.sel.options);
    if (opts.length === 0) {
      this.sel.selectedIndex = -1;
      this._hasSelection = false;
      this._syncFormState();
      return;
    }
    let resetOpt = null;
    for (const opt of opts) {
      if (opt.defaultSelected) resetOpt = opt;
    }
    if (resetOpt) {
      this.sel.value = resetOpt.value;
    } else if (this.hasAttribute('value') && opts.some((o) => o.value === this.getAttribute('value'))) {
      this.sel.value = this.getAttribute('value');
    } else if (this._initialValue !== undefined && opts.some((o) => o.value === this._initialValue)) {
      this.sel.value = this._initialValue;
    } else {
      const firstEnabled = opts.find((o) => !o.disabled && !(o.parentElement && o.parentElement.tagName === 'OPTGROUP' && o.parentElement.disabled));
      this.sel.selectedIndex = firstEnabled ? opts.indexOf(firstEnabled) : 0;
    }
    this._hasSelection = true;
    this._syncFormState();
  }

  formDisabledCallback(disabled) {
    this._formDisabled = Boolean(disabled);
    if (!this.sel) return;
    this.sel.disabled = this.disabled || this._formDisabled;
    this._syncFormState();
  }

  formStateRestoreCallback(state) {
    if (typeof state === 'string') this.value = state;
  }

  frame(dt) {
    return this.press.step(dt);
  }

  onReducedMotion() {
    if (this.press) this.press.snap();
    super.onReducedMotion();
  }
}

fx.define('sakuga-select', SakugaSelect);
})();
