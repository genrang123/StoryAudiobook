/* <sakuga-studio-tabs>: Legacy Studio Light-DOM tabs and panels (used by Settings)
 * with roving tabindex, full keyboard navigation (ArrowLeft/Right, Home/End), spring-driven
 * ink bar, and subtle ticks. Also registers <sakuga-tabs> as a non-shadowing fallback only
 * when upstream /assets/tabs.js is not loaded (e.g., standalone /assets/components/demo.html). */
(() => {
'use strict';
const fx = window.SakugaFX;
if (!fx) return;
const { Spring, at, ticks } = fx;

class SakugaStudioTabs extends fx.Base {
  static observedAttributes = ['value'];

  render() {
    return (
      '<div class="tabs-bar" role="tablist" part="tablist">' +
        '<slot name="tab"></slot>' +
        '<span class="tabs-ink" part="indicator" aria-hidden="true"></span>' +
      '</div>' +
      '<div class="tabs-panels" part="panels"><slot></slot></div>'
    );
  }

  _tabs() {
    return [...this.querySelectorAll('[role="tab"]')].filter((el) => el.closest('sakuga-studio-tabs, sakuga-tabs') === this);
  }

  _tabKey(tab) {
    return tab.getAttribute('data-tab') || tab.id || '';
  }

  _panelFor(tab) {
    const ctrl = tab.getAttribute('aria-controls');
    if (ctrl) {
      const byId = document.getElementById(ctrl) || this.querySelector(`#${CSS.escape ? CSS.escape(ctrl) : ctrl}`);
      if (byId) return byId;
    }
    const key = this._tabKey(tab);
    if (key) {
      return [...this.querySelectorAll('[role="tabpanel"]')].find(
        (p) => p.closest('sakuga-studio-tabs, sakuga-tabs') === this && (p.getAttribute('data-panel') === key || p.id === key)
      ) || null;
    }
    return null;
  }

  get value() {
    const active = this._tabs().find((t) => t.getAttribute('aria-selected') === 'true');
    return active ? this._tabKey(active) : (this.getAttribute('value') || '');
  }

  set value(v) {
    this._selectByKey(String(v ?? ''), { user: false, focusTab: false });
  }

  _measureTab(tab) {
    if (!tab || !this.bar) return { left: 0, width: 0 };
    const barRect = this.bar.getBoundingClientRect();
    const tabRect = tab.getBoundingClientRect();
    return {
      left: tabRect.left - barRect.left + this.bar.scrollLeft,
      width: tabRect.width,
    };
  }

  _paintInk() {
    if (!this.ink) return;
    this.ink.style.transform = `translateX(${this._inkX.x.toFixed(2)}px)`;
    this.ink.style.width = `${Math.max(0, this._inkW.x).toFixed(2)}px`;
  }

  _selectByKey(key, { user = false, focusTab = false } = {}) {
    const tabs = this._tabs();
    if (!tabs.length) return;
    let next = tabs.find((t) => this._tabKey(t) === key);
    if (!next) next = tabs.find((t) => t.getAttribute('aria-selected') === 'true') || tabs[0];
    const nextKey = this._tabKey(next);
    const prevKey = this._activeKey;
    const changed = prevKey !== undefined && prevKey !== nextKey;

    for (const tab of tabs) {
      const isSelected = tab === next;
      tab.setAttribute('aria-selected', isSelected ? 'true' : 'false');
      tab.setAttribute('tabindex', isSelected ? '0' : '-1');
      const panel = this._panelFor(tab);
      if (panel) panel.hidden = !isSelected;
    }

    this._activeKey = nextKey;
    if (this.getAttribute('value') !== nextKey) {
      this._reflecting = true;
      this.setAttribute('value', nextKey);
      this._reflecting = false;
    }

    if (focusTab && typeof next.focus === 'function') {
      next.focus();
    }

    const m = this._measureTab(next);
    if (!user || !changed || fx.calm || m.width <= 0) {
      this._inkX.snap(m.left);
      this._inkW.snap(m.width);
      this._paintInk();
      this.sleep();
    } else {
      this._inkX.to = m.left;
      this._inkW.to = m.width;
      this.wake();
      const c = at(next, 0.5, 0.05);
      if (c.w > 0 && c.h > 0) {
        ticks(c.x, c.y - 2, { n: 3, r: 5, len: 8, dir: -Math.PI / 2, fan: 0.65, life: 0.32 });
      }
    }

    if (user && changed) {
      this.dispatchEvent(new Event('change', { bubbles: true, composed: true }));
    }
  }

  setup() {
    this.bar = this.$('.tabs-bar');
    this.ink = this.$('.tabs-ink');
    this._inkX = new Spring(0, 480, 28);
    this._inkW = new Spring(0, 480, 28);
    this._activeKey = undefined;
    this._reflecting = false;

    const tabSlot = this.$('slot[name="tab"]');
    const syncStatic = () => {
      const target = this.getAttribute('value') || this._activeKey || '';
      this._selectByKey(target, { user: false, focusTab: false });
    };
    if (tabSlot) {
      tabSlot.addEventListener('slotchange', syncStatic);
    }

    this.bar.addEventListener('click', (e) => {
      const tab = e.target && typeof e.target.closest === 'function' ? e.target.closest('[role="tab"]') : null;
      if (!tab || tab.disabled || tab.closest('sakuga-studio-tabs, sakuga-tabs') !== this) return;
      this._selectByKey(this._tabKey(tab), { user: true, focusTab: true });
    });

    this.bar.addEventListener('keydown', (e) => {
      const tabs = this._tabs().filter((t) => !t.disabled);
      if (!tabs.length) return;
      const cur = e.target && typeof e.target.closest === 'function' ? e.target.closest('[role="tab"]') : null;
      const idx = tabs.indexOf(cur);
      if (idx < 0) return;

      let nextIdx = -1;
      if (e.key === 'ArrowRight') nextIdx = (idx + 1) % tabs.length;
      else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + tabs.length) % tabs.length;
      else if (e.key === 'Home') nextIdx = 0;
      else if (e.key === 'End') nextIdx = tabs.length - 1;
      else return;

      e.preventDefault();
      this._selectByKey(this._tabKey(tabs[nextIdx]), { user: true, focusTab: true });
    });

    if (typeof ResizeObserver === 'function') {
      this._ro = new ResizeObserver(() => {
        const active = this._tabs().find((t) => t.getAttribute('aria-selected') === 'true');
        if (!active) return;
        const m = this._measureTab(active);
        this._inkX.snap(m.left);
        this._inkW.snap(m.width);
        this._paintInk();
      });
      this._ro.observe(this.bar);
    }

    syncStatic();
  }

  disconnectedCallback() {
    if (this._ro) this._ro.disconnect();
    super.disconnectedCallback();
  }

  onReconnect() {
    if (this._ro && this.bar) this._ro.observe(this.bar);
    const active = this._tabs().find((t) => t.getAttribute('aria-selected') === 'true');
    if (active) {
      const m = this._measureTab(active);
      this._inkX.snap(m.left);
      this._inkW.snap(m.width);
      this._paintInk();
    }
  }

  attributeChangedCallback(name, _, v) {
    if (!this.ready || this._reflecting) return;
    if (name === 'value') {
      this._selectByKey(v ?? '', { user: false, focusTab: false });
    }
  }

  frame(dt) {
    if (fx.calm) {
      this.onReducedMotion();
      return false;
    }
    this._inkX.step(dt);
    this._inkW.step(dt);
    const xDone = this._inkX.settled(0.2, 0.5);
    const wDone = this._inkW.settled(0.2, 0.5);
    if (xDone) this._inkX.snap();
    if (wDone) this._inkW.snap();
    this._paintInk();
    return !(xDone && wDone);
  }

  onReducedMotion() {
    const active = this._tabs().find((t) => t.getAttribute('aria-selected') === 'true');
    if (active && this._inkX && this._inkW) {
      const m = this._measureTab(active);
      this._inkX.snap(m.left);
      this._inkW.snap(m.width);
      this._paintInk();
    }
    super.onReducedMotion();
  }
}

class SakugaTabsLegacyCompat extends SakugaStudioTabs {}

fx.define('sakuga-studio-tabs', SakugaStudioTabs);
// Never shadow upstream /assets/tabs.js if already registered; keep demo.html compatible.
fx.define('sakuga-tabs', SakugaTabsLegacyCompat);
})();
