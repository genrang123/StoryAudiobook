import React, { useLayoutEffect, useRef } from "react";
import { defineReactSakugaControl, useSakugaHostBridge } from "./shadowAdapter.jsx";

const VALID_WORDS = new Set(["don", "kachi", "pon"]);

function findSlottedControl(host) {
  if (!host || !host.children) return null;
  for (const child of host.children) {
    const tag = child.tagName;
    if (tag === "BUTTON" || tag === "A") return child;
  }
  return null;
}

function resolveSfxWord(host) {
  const attr = (host.getAttribute("sfx") || "auto").toLowerCase();
  if (attr === "none") return null;
  if (VALID_WORDS.has(attr)) return attr;
  if (attr === "auto") return host.variant === "primary" ? "don" : null;
  return null;
}

function syncControlState(host, ctrl) {
  if (!ctrl) return;
  const isBusy = host.loading;
  const isOff = host.disabled || isBusy;
  if (isBusy) ctrl.setAttribute("aria-busy", "true");
  else ctrl.removeAttribute("aria-busy");

  if (ctrl.tagName === "BUTTON") {
    ctrl.disabled = isOff;
  } else if (ctrl.tagName === "A") {
    if (isOff) {
      ctrl.setAttribute("aria-disabled", "true");
      if (!ctrl.hasAttribute("data-sk-prev-tabindex") && ctrl.hasAttribute("tabindex")) {
        ctrl.setAttribute("data-sk-prev-tabindex", ctrl.getAttribute("tabindex"));
      }
      ctrl.setAttribute("tabindex", "-1");
    } else {
      ctrl.removeAttribute("aria-disabled");
      if (ctrl.hasAttribute("data-sk-prev-tabindex")) {
        ctrl.setAttribute("tabindex", ctrl.getAttribute("data-sk-prev-tabindex"));
        ctrl.removeAttribute("data-sk-prev-tabindex");
      } else {
        ctrl.removeAttribute("tabindex");
      }
    }
  }
}

export function registerSakugaButton(fx) {
  if (!fx) return null;
  const { at, squashy, burst, ticks, sfx, hollow } = fx;

  function SakugaStudioButtonShadow({ host, version }) {
    const wrapRef = useRef(null);
    const nativeBtnRef = useRef(null);
    const pressRef = useRef(null);
    const slotted = findSlottedControl(host);
    host._state.slotted = slotted;

    const isBlocked = () => {
      const ctrl = host._state.activeControl;
      return Boolean(
        host.disabled ||
        host.loading ||
        (ctrl && (ctrl.disabled || ctrl.getAttribute("aria-disabled") === "true"))
      );
    };

    const bridgeRef = useRef(null);
    if (!bridgeRef.current) {
      bridgeRef.current = {
        onFrame(dt) {
          return pressRef.current ? pressRef.current.step(dt) : false;
        },
        onReducedMotion() {
          if (pressRef.current) pressRef.current.snap();
        },
      };
    }
    useSakugaHostBridge(host, bridgeRef.current);

    useLayoutEffect(() => {
      const wrap = wrapRef.current;
      const ctrl = findSlottedControl(host) || nativeBtnRef.current;
      host._state.activeControl = ctrl;
      if (!wrap) return undefined;

      const press = squashy(wrap, {
        low: host.variant === "primary" ? 0.8 : 0.88,
        wide: host.variant === "primary" ? 0.55 : 0.35,
        k: 560,
        d: 15,
        onWake: () => host.wake(),
        isDisabled: isBlocked,
      });
      pressRef.current = press;

      const fireHit = () => {
        const isPrimary = host.variant === "primary";
        if (fx.calm) return;
        press.pop.x = isPrimary ? 1.07 : 1.035;
        host.wake();
        const c = at(wrap);
        if (c.w > 0 && c.h > 0) {
          if (isPrimary) {
            const back = host.backLayer();
            burst(c.x, c.y, {
              r: Math.min(46, Math.max(28, c.h * 0.92)),
              spikes: 11,
              life: 0.32,
              layer: back,
            });
            ticks(c.x + c.w * 0.46, c.y - c.h * 0.36, { n: 3, r: 6, len: 10, dir: -0.65, fan: 0.45, life: 0.36 });
            ticks(c.x - c.w * 0.46, c.y + c.h * 0.32, { n: 2, r: 5, len: 8, dir: 2.55, fan: 0.45, life: 0.32 });
          } else {
            ticks(c.x + c.w * 0.44, c.y - c.h * 0.34, { n: 3, r: 5, len: 8, dir: -0.7, fan: 0.46, life: 0.3 });
          }
          const wordName = resolveSfxWord(host);
          if (wordName) {
            sfx(wordName, c.x + Math.min(44, c.w * 0.34), c.y - c.h * 0.5 - 36, {
              size: 56,
              life: 0.68,
              rot: -0.14,
              ...hollow(),
            });
          }
        }
      };

      const onPointerDown = () => {
        if (isBlocked() || fx.calm) return;
        const isPrimary = host.variant === "primary";
        press.s.to = isPrimary ? 0.8 : 0.88;
        host.wake();
      };
      const onRelease = () => {
        if (press.s.to !== 1) {
          press.s.to = 1;
          if (!fx.calm) host.wake();
        }
      };
      const onKeyDown = (e) => {
        if ((e.key === " " || e.key === "Enter") && !isBlocked() && !fx.calm) {
          const isPrimary = host.variant === "primary";
          press.s.to = isPrimary ? 0.84 : 0.9;
          host.wake();
        }
      };
      const onKeyUp = (e) => {
        if ((e.key === " " || e.key === "Enter") && press.s.to !== 1) {
          press.s.to = 1;
          if (!fx.calm) host.wake();
        }
      };
      const onClickCapture = (e) => {
        if (isBlocked()) {
          e.preventDefault();
          e.stopImmediatePropagation();
          return;
        }
        press.s.to = 1;
        fireHit();
      };

      const listeners = [];
      if (ctrl && typeof ctrl.addEventListener === "function") {
        const entries = [
          ["pointerdown", onPointerDown, false],
          ["pointerup", onRelease, false],
          ["pointerleave", onRelease, false],
          ["pointercancel", onRelease, false],
          ["blur", onRelease, false],
          ["keydown", onKeyDown, false],
          ["keyup", onKeyUp, false],
          ["click", onClickCapture, true],
        ];
        for (const [ev, fn, cap] of entries) {
          ctrl.addEventListener(ev, fn, cap);
          listeners.push([ev, fn, cap]);
        }
      }
      syncControlState(host, ctrl);

      return () => {
        press.snap();
        pressRef.current = null;
        if (ctrl && typeof ctrl.removeEventListener === "function") {
          for (const [ev, fn, cap] of listeners) {
            ctrl.removeEventListener(ev, fn, cap);
          }
        }
      };
    }, [host, slotted]);

    useLayoutEffect(() => {
      const ctrl = host._state.activeControl || findSlottedControl(host) || nativeBtnRef.current;
      host._state.activeControl = ctrl;
      syncControlState(host, ctrl);
    }, [host, version]);

    return (
      <div className="btn-wrap" part="wrap" ref={wrapRef}>
        {slotted ? (
          <slot />
        ) : (
          <button className="btn-native" part="button" type="button" ref={nativeBtnRef}>
            <span className="btn-spinner" aria-hidden="true" />
            <slot />
          </button>
        )}
      </div>
    );
  }

  return defineReactSakugaControl(
    fx,
    "sakuga-studio-button",
    {
      delegates: true,
      observedAttributes: ["variant", "size", "loading", "disabled", "sfx"],
      Component: SakugaStudioButtonShadow,
      initState() {
        return { slotted: null, activeControl: null };
      },
      extendPrototype(proto) {
        Object.defineProperties(proto, {
          variant: {
            get() {
              return (this.getAttribute("variant") || "secondary").toLowerCase();
            },
            set(v) {
              this.setAttribute("variant", v || "secondary");
            },
          },
          disabled: {
            get() {
              return this.hasAttribute("disabled");
            },
            set(v) {
              this.toggleAttribute("disabled", Boolean(v));
            },
          },
          loading: {
            get() {
              return this.hasAttribute("loading");
            },
            set(v) {
              this.toggleAttribute("loading", Boolean(v));
            },
          },
        });

        proto.focus = function focus(options) {
          const ctrl = this._state?.activeControl || findSlottedControl(this);
          if (ctrl && typeof ctrl.focus === "function") {
            ctrl.focus(options);
          } else if (typeof HTMLElement.prototype.focus === "function") {
            HTMLElement.prototype.focus.call(this, options);
          }
        };
      },
    },
    "sakuga-button"
  );
}
