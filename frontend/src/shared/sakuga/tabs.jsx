import React, { useLayoutEffect, useRef } from "react";
import { defineReactSakugaControl, useSakugaHostBridge } from "./shadowAdapter.jsx";

function getOwnedTabs(host) {
  return [...host.querySelectorAll('[role="tab"]')].filter(
    (el) => el.closest("sakuga-studio-tabs, sakuga-tabs") === host
  );
}

function getTabKey(tab) {
  return tab.getAttribute("data-tab") || tab.id || "";
}

function getPanelForTab(host, tab) {
  const ctrl = tab.getAttribute("aria-controls");
  if (ctrl) {
    const byId =
      document.getElementById(ctrl) ||
      host.querySelector(`#${typeof CSS !== "undefined" && CSS.escape ? CSS.escape(ctrl) : ctrl}`);
    if (byId) return byId;
  }
  const key = getTabKey(tab);
  if (key) {
    return (
      [...host.querySelectorAll('[role="tabpanel"]')].find(
        (p) =>
          p.closest("sakuga-studio-tabs, sakuga-tabs") === host &&
          (p.getAttribute("data-panel") === key || p.id === key)
      ) || null
    );
  }
  return null;
}

export function registerSakugaTabs(fx) {
  if (!fx) return null;
  const { Spring, at, ticks } = fx;

  function SakugaStudioTabsShadow({ host }) {
    const barRef = useRef(null);
    const inkRef = useRef(null);
    const tabSlotRef = useRef(null);
    const roRef = useRef(null);
    const rtRef = useRef(null);

    if (!rtRef.current) {
      rtRef.current = {
        inkX: new Spring(0, 480, 28),
        inkW: new Spring(0, 480, 28),
      };
    }

    const measureTab = (tab) => {
      const bar = barRef.current;
      if (!tab || !bar) return { left: 0, width: 0 };
      const barRect = bar.getBoundingClientRect();
      const tabRect = tab.getBoundingClientRect();
      return {
        left: tabRect.left - barRect.left + bar.scrollLeft,
        width: tabRect.width,
      };
    };

    const paintInk = () => {
      const ink = inkRef.current;
      const rt = rtRef.current;
      if (!ink || !rt) return;
      ink.style.transform = `translateX(${rt.inkX.x.toFixed(2)}px)`;
      ink.style.width = `${Math.max(0, rt.inkW.x).toFixed(2)}px`;
    };

    const selectByKey = (key, { user = false, focusTab = false } = {}) => {
      const tabs = getOwnedTabs(host);
      if (!tabs.length) return;
      let next = tabs.find((t) => getTabKey(t) === key);
      if (!next) next = tabs.find((t) => t.getAttribute("aria-selected") === "true") || tabs[0];
      const nextKey = getTabKey(next);
      const prevKey = host._state.activeKey;
      const changed = prevKey !== undefined && prevKey !== nextKey;

      for (const tab of tabs) {
        const isSelected = tab === next;
        tab.setAttribute("aria-selected", isSelected ? "true" : "false");
        tab.setAttribute("tabindex", isSelected ? "0" : "-1");
        const panel = getPanelForTab(host, tab);
        if (panel) panel.hidden = !isSelected;
      }

      host._state.activeKey = nextKey;
      if (host.getAttribute("value") !== nextKey) {
        host._state.reflecting = true;
        host.setAttribute("value", nextKey);
        host._state.reflecting = false;
      }

      if (focusTab && typeof next.focus === "function") {
        next.focus();
      }

      const rt = rtRef.current;
      const m = measureTab(next);
      if (!user || !changed || fx.calm || m.width <= 0) {
        rt.inkX.snap(m.left);
        rt.inkW.snap(m.width);
        paintInk();
        host.sleep();
      } else {
        rt.inkX.to = m.left;
        rt.inkW.to = m.width;
        host.wake();
        const c = at(next, 0.5, 0.05);
        if (c.w > 0 && c.h > 0) {
          ticks(c.x, c.y - 2, { n: 3, r: 5, len: 8, dir: -Math.PI / 2, fan: 0.65, life: 0.32 });
        }
      }

      if (user && changed) {
        host.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
      }
    };

    const snapActiveInk = () => {
      const active = getOwnedTabs(host).find((t) => t.getAttribute("aria-selected") === "true");
      if (!active) return;
      const rt = rtRef.current;
      const m = measureTab(active);
      rt.inkX.snap(m.left);
      rt.inkW.snap(m.width);
      paintInk();
    };

    const bridgeRef = useRef(null);
    if (!bridgeRef.current) {
      bridgeRef.current = {
        selectByKey,
        onFrame(dt) {
          const rt = rtRef.current;
          if (fx.calm) {
            bridgeRef.current.onReducedMotion();
            return false;
          }
          rt.inkX.step(dt);
          rt.inkW.step(dt);
          const xDone = rt.inkX.settled(0.2, 0.5);
          const wDone = rt.inkW.settled(0.2, 0.5);
          if (xDone) rt.inkX.snap();
          if (wDone) rt.inkW.snap();
          paintInk();
          return !(xDone && wDone);
        },
        onReducedMotion() {
          snapActiveInk();
        },
        onReconnect() {
          if (roRef.current && barRef.current) roRef.current.observe(barRef.current);
          snapActiveInk();
        },
        onDisconnect() {
          if (roRef.current) roRef.current.disconnect();
        },
      };
    }
    useSakugaHostBridge(host, bridgeRef.current);

    useLayoutEffect(() => {
      const bar = barRef.current;
      const tabSlot = tabSlotRef.current;
      if (!bar) return undefined;

      const syncStatic = () => {
        const target = host.getAttribute("value") || host._state.activeKey || "";
        selectByKey(target, { user: false, focusTab: false });
      };

      const onClick = (e) => {
        const tab = e.target && typeof e.target.closest === "function" ? e.target.closest('[role="tab"]') : null;
        if (!tab || tab.disabled || tab.closest("sakuga-studio-tabs, sakuga-tabs") !== host) return;
        selectByKey(getTabKey(tab), { user: true, focusTab: true });
      };

      const onKeyDown = (e) => {
        const tabs = getOwnedTabs(host).filter((t) => !t.disabled);
        if (!tabs.length) return;
        const cur = e.target && typeof e.target.closest === "function" ? e.target.closest('[role="tab"]') : null;
        const idx = tabs.indexOf(cur);
        if (idx < 0) return;

        let nextIdx = -1;
        if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
        else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
        else if (e.key === "Home") nextIdx = 0;
        else if (e.key === "End") nextIdx = tabs.length - 1;
        else return;

        e.preventDefault();
        selectByKey(getTabKey(tabs[nextIdx]), { user: true, focusTab: true });
      };

      tabSlot?.addEventListener("slotchange", syncStatic);
      bar.addEventListener("click", onClick);
      bar.addEventListener("keydown", onKeyDown);

      if (typeof ResizeObserver === "function") {
        roRef.current = new ResizeObserver(() => snapActiveInk());
        roRef.current.observe(bar);
      }

      syncStatic();

      return () => {
        tabSlot?.removeEventListener("slotchange", syncStatic);
        bar.removeEventListener("click", onClick);
        bar.removeEventListener("keydown", onKeyDown);
        if (roRef.current) {
          roRef.current.disconnect();
          roRef.current = null;
        }
      };
    }, [host]);

    return (
      <>
        <div className="tabs-bar" role="tablist" part="tablist" ref={barRef}>
          <slot name="tab" ref={tabSlotRef} />
          <span className="tabs-ink" part="indicator" aria-hidden="true" ref={inkRef} />
        </div>
        <div className="tabs-panels" part="panels">
          <slot />
        </div>
      </>
    );
  }

  return defineReactSakugaControl(
    fx,
    "sakuga-studio-tabs",
    {
      observedAttributes: ["value"],
      Component: SakugaStudioTabsShadow,
      initState() {
        return {
          activeKey: undefined,
          reflecting: false,
        };
      },
      onAttributeChanged(host, name, _oldVal, newVal) {
        if (!host.ready || host._state.reflecting) return;
        if (name === "value") {
          host._bridge?.selectByKey?.(newVal ?? "", { user: false, focusTab: false });
        }
      },
      extendPrototype(proto) {
        Object.defineProperty(proto, "value", {
          get() {
            const active = getOwnedTabs(this).find((t) => t.getAttribute("aria-selected") === "true");
            return active ? getTabKey(active) : this.getAttribute("value") || "";
          },
          set(v) {
            const key = String(v ?? "");
            if (this._bridge?.selectByKey) {
              this._bridge.selectByKey(key, { user: false, focusTab: false });
            } else {
              this.setAttribute("value", key);
            }
          },
        });
      },
    },
    "sakuga-tabs"
  );
}
