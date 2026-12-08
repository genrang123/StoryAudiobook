/* <sakuga-slider>: Form-associated range slider built on shared sakuga-core.js
 * and external sakuga-controls.css (zero inline <style>, zero idle RAF).
 * Velocity-driven teardrop thumb stretch, leaning bubble, cumulus trail, and fast-release slash. */
(() => {
'use strict';
const fx = window.SakugaFX;
if (!fx) return;
const { Spring, clamp, rnd, later, at, esc, puff, lines, shards, slash, burst, ticks, wob, sfx } = fx;

function defaultSliderLabel() {
  const i18n = typeof window !== 'undefined' && window.StudioI18n ? window.StudioI18n : null;
  if (i18n && typeof i18n.t === 'function') {
    return i18n.t('Thanh trượt');
  }
  return 'Slider';
}

class SakugaSlider extends fx.Base {
  static delegates = true;
  static formAssociated = true;
  static observedAttributes = ['value', 'min', 'max', 'step', 'disabled', 'label', 'unit', 'sfx'];

  get value() { return this.r ? this.r.value : (this.getAttribute('value') || '50'); }
  set value(v) {
    const str = String(v ?? '');
    if (this.r) {
      this.r.value = str;
      this._syncSilent();
    } else {
      this.setAttribute('value', str);
    }
  }

  get valueAsNumber() { return +this.value; }

  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(v) { this.toggleAttribute('disabled', Boolean(v)); }

  get name() { return this.getAttribute('name') || ''; }
  set name(v) { if (v === null || v === undefined) this.removeAttribute('name'); else this.setAttribute('name', String(v)); }

  render() {
    const a = (n, d) => esc(this.getAttribute(n) ?? d);
    return (
      '<div class="sld" part="slider">' +
        '<div class="trk"><i></i></div>' +
        '<span class="val" aria-hidden="true"></span>' +
        '<span class="th" part="thumb"></span>' +
        `<input type="range" min="${a('min', 0)}" max="${a('max', 100)}" step="${a('step', 1)}" value="${a('value', 50)}" aria-label="${esc(this.getAttribute('label') || defaultSliderLabel())}"${this.disabled ? ' disabled' : ''}>` +
      '</div>'
    );
  }

  frac() {
    const r = this.r;
    const lo = +r.min || 0;
    const hi = r.max === '' ? 100 : +r.max;
    return hi > lo ? clamp((+r.value - lo) / (hi - lo), 0, 1) : 0;
  }

  _updateReadout() {
    if (!this.r) return;
    this.val.textContent = this.r.value + (this.getAttribute('unit') ?? '%');
    if (this.internals) {
      this.internals.setFormValue(this.r.disabled ? null : this.r.value);
    }
  }

  _paintRest() {
    if (!this.box || !this.th || !this.val) return;
    const thumbW = this.th.offsetWidth || 24;
    const W = Math.max(0, this.box.clientWidth - thumbW);
    const x = clamp(this.s.x, 0, 1);
    this.th.style.transformOrigin = '50% 50%';
    this.th.style.transform = `translateX(${(x * W).toFixed(2)}px)`;
    const valOffset = ((this.val.offsetWidth || 44) - thumbW) / 2;
    this.val.style.transform = `translateX(${(x * W - valOffset).toFixed(2)}px)`;
    this.box.style.setProperty('--v', x.toFixed(4));
  }

  _syncSilent() {
    if (!this.r) return;
    const f = this.frac();
    this.s.snap(f);
    this.peak = 0;
    this.acc = 0;
    this._updateReadout();
    this._paintRest();
    this.sleep();
  }

  _allowSfx() {
    if ((this.getAttribute('sfx') || 'auto').toLowerCase() === 'none') return false;
    if (typeof this.closest === 'function' && this.closest('#listening-dock')) return false;
    return true;
  }

  setup() {
    this.box = this.$('.sld');
    this.r = this.$('input');
    this.th = this.$('.th');
    this.val = this.$('.val');
    this._defaultValue = this.r.value;
    this.s = new Spring(0, 420, 30);
    this.acc = 0;
    this.peak = 0;
    this.said = -10;
    this.t = 0;

    this._syncSilent();

    this.r.addEventListener('input', () => {
      const f = this.frac();
      this._updateReadout();
      if (fx.calm) {
        this.s.snap(f);
        this._paintRest();
      } else {
        this.s.to = f;
        this.wake();
      }
    });

    this.r.addEventListener('change', () => {
      this._updateReadout();
      if (!fx.calm) {
        const c = at(this.th);
        const dir = Math.sign(this.peak) || 1;
        if (Math.abs(this.peak) > 1.2 && c.w > 0 && c.h > 0) {
          slash(c.x + dir * 32, c.y, { len: 130, ang: dir > 0 ? 0 : Math.PI, thick: 11, life: 0.44, col: '#C4B5FD' });
          burst(c.x + dir * 4, c.y, { r: 22, spikes: 11, life: 0.28 });
          shards(c.x + dir * 10, c.y, { n: 4, size: 3.8, dir: dir > 0 ? 0 : Math.PI, arc: 2.3 });
          ticks(c.x + dir * 46, c.y - 26, { dir: dir > 0 ? -0.6 : -2.5, n: 3, r: 4, len: 9 });
          later(360, () => {
            puff(c.x - dir * 50, c.y - 28, { size: 10, n: 4, vy: -10, life: 0.65 });
            puff(c.x - dir * 18, c.y - 18, { size: 6, n: 3, vy: -8, life: 0.50 });
            wob(c.x - dir * 70, c.y - 28, { dir: -dir, r: 9 });
          });
        }
        const f = this.frac();
        if ((f >= 1 || f <= 0) && c.w > 0 && c.h > 0) {
          shards(c.x, c.y, { n: 4, size: 3.6, dir: f >= 1 ? Math.PI : 0, arc: 1.9, life: 0.45 });
        }
      }
      this.peak = 0;
      this.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    });

    if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      this._onLocaleChange = () => {
        if (this.r && !this.getAttribute('label')) {
          this.r.setAttribute('aria-label', defaultSliderLabel());
        }
      };
      window.addEventListener('studio:localechange', this._onLocaleChange);
    }

    if (typeof ResizeObserver === 'function') {
      this._ro = new ResizeObserver(() => {
        if (!this.s.settled(0.001, 0.01)) return;
        this._paintRest();
      });
      this._ro.observe(this.box);
    }
  }

  disconnectedCallback() {
    if (this._ro) this._ro.disconnect();
    if (this._onLocaleChange && typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
      window.removeEventListener('studio:localechange', this._onLocaleChange);
    }
    super.disconnectedCallback();
  }

  onReconnect() {
    if (this._ro && this.box) this._ro.observe(this.box);
    if (this._onLocaleChange && typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
      window.addEventListener('studio:localechange', this._onLocaleChange);
      this._onLocaleChange();
    }
    this._paintRest();
  }

  attributeChangedCallback(name, _, v) {
    if (!this.r) return;
    if (name === 'value') {
      this.r.value = v ?? '';
      this._syncSilent();
    } else if (name === 'label') {
      this.r.setAttribute('aria-label', v || defaultSliderLabel());
    } else if (name === 'disabled') {
      this.r.disabled = this.disabled;
      this._updateReadout();
    } else if (name === 'unit') {
      this._updateReadout();
      this._paintRest();
    } else if (name === 'min' || name === 'max' || name === 'step') {
      if (v === null) this.r.removeAttribute(name);
      else this.r.setAttribute(name, v);
      this._syncSilent();
    }
  }

  formResetCallback() {
    if (!this.r) return;
    this.value = this._defaultValue;
  }

  formDisabledCallback(disabled) {
    if (!this.r) return;
    this.r.disabled = Boolean(disabled) || this.disabled;
    this._updateReadout();
  }

  formStateRestoreCallback(state) {
    if (typeof state === 'string') this.value = state;
  }

  frame(dt) {
    if (fx.calm) {
      this.onReducedMotion();
      return false;
    }
    this.t += dt;
    const x = this.s.step(dt);
    const v = this.s.v;

    if (this.s.settled(0.0005, 0.005)) {
      this.s.snap();
      this.acc = 0;
      this._paintRest();
      return false;
    }

    const thumbW = this.th.offsetWidth || 24;
    const W = Math.max(0, this.box.clientWidth - thumbW);
    const st = 1 + Math.min(1.4, Math.abs(v) * 0.28);
    this.th.style.transformOrigin = v > 0 ? '100% 50%' : '0 50%';
    this.th.style.transform = `translateX(${(x * W).toFixed(2)}px) scale(${st.toFixed(4)}, ${(1 / Math.sqrt(st)).toFixed(4)})`;
    const valOffset = ((this.val.offsetWidth || 44) - thumbW) / 2;
    this.val.style.transform = `translateX(${(x * W - valOffset).toFixed(2)}px) rotate(${clamp(-v * 5, -14, 14).toFixed(2)}deg)`;
    this.box.style.setProperty('--v', clamp(x, 0, 1).toFixed(4));

    if (Math.abs(v) > Math.abs(this.peak)) this.peak = v;
    else this.peak *= 0.96;

    if (Math.abs(v) > 0.35) {
      this.acc += dt * Math.abs(v) * 18;
      const c = at(this.th);
      const dir = Math.sign(v);
      const big = Math.min(1, Math.abs(v) / 2.4);
      if (c.w > 0 && c.h > 0) {
        while (this.acc > 1) {
          this.acc -= 1;
          puff(c.x - dir * rnd(12, 26), c.y - rnd(2, 10) - big * 6, {
            size: rnd(5.5, 8.5) + big * 7.5,
            n: 4,
            vx: -dir * rnd(24, 62),
            vy: -rnd(18, 48) * (0.5 + big),
            life: rnd(0.55, 0.95),
          });
          lines(c.x - dir * 14, c.y + rnd(-4, 10), {
            n: 1,
            dir: dir > 0 ? Math.PI : 0,
            len: 44 + big * 44,
            spread: 2,
            life: 0.22,
          });
          if (Math.random() < 0.28) {
            shards(c.x - dir * 18, c.y + 4, {
              n: 1,
              size: 3.2,
              speed: 110,
              dir: dir > 0 ? Math.PI + 0.5 : -0.5,
              arc: 1,
              life: 0.45,
            });
          }
        }
        if (Math.abs(v) > 1.5 && this.t - this.said > 1.1 && this._allowSfx()) {
          this.said = this.t;
          sfx('shu', c.x - dir * 6, c.y - 68, { size: 92, life: 0.70, rot: -0.16, col: '#5D36FE', edge: '#ffffff' });
        }
      }
    }
    return true;
  }

  onReducedMotion() {
    if (this.r && this.s) {
      this.s.snap(this.frac());
      this.peak = 0;
      this.acc = 0;
      this._paintRest();
    }
    super.onReducedMotion();
  }
}

fx.define('sakuga-slider', SakugaSlider);
})();
