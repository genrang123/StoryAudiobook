import React, { useLayoutEffect, useRef } from "react";
import { defineReactSakugaControl, useSakugaHostBridge } from "./shadowAdapter.jsx";

export function registerSakugaToast(fx) {
  if (!fx) return null;
  const { Spring, at, lines, puff, later } = fx;

  function SakugaToastShadow({ host, version }) {
    const boxRef = useRef(null);
    const st = host._state;

    const clearCalmTimer = () => {
      if (st.calmTimer) {
        clearTimeout(st.calmTimer);
        st.calmTimer = null;
      }
    };

    const emitLandingFx = () => {
      const box = boxRef.current;
      if (fx.calm || !box || !st.visible) return;
      const c = at(box, 1.0, 0.5);
      if (c.w <= 0 || c.h <= 0) return;
      lines(c.x + 4, c.y, { n: 3, dir: 0, len: 24, spread: 7, life: 0.24 });
      puff(c.x + 16, c.y + 2, { n: 3, size: 6.5, vx: 14, vy: -10, life: 0.44 });
    };

    const bridgeRef = useRef(null);
    if (!bridgeRef.current) {
      bridgeRef.current = {
        getBox: () => boxRef.current,
        clearCalmTimer,
        onFrame(dt) {
          const box = boxRef.current;
          if (!box || fx.calm || !st.visible) {
            bridgeRef.current.onReducedMotion();
            return false;
          }
          st.y.step(dt);
          if (!st.landed && Math.abs(st.y.x) < 1.8) {
            st.landed = true;
            emitLandingFx();
          }
          if (st.y.settled(0.05, 0.2)) {
            st.y.snap(0);
            box.style.transform = "";
            return false;
          }
          box.style.transform = `translateY(${st.y.x.toFixed(2)}px)`;
          return true;
        },
        onReducedMotion() {
          const box = boxRef.current;
          if (st.y) st.y.snap(0);
          if (box) box.style.transform = "";
          st.landed = true;
        },
        onDisconnect() {
          clearCalmTimer();
        },
      };
    }
    useSakugaHostBridge(host, bridgeRef.current);

    useLayoutEffect(() => {
      const box = boxRef.current;
      if (!box) return;
      if (!st.visible || fx.calm || st.landed) {
        box.style.transform = "";
      } else {
        box.style.transform = `translateY(${st.y.x.toFixed(2)}px)`;
      }
    }, [host, version]);

    return (
      <div
        className="toast-box"
        part="toast"
        role="status"
        aria-live="polite"
        aria-atomic="true"
        hidden={!st.visible}
        ref={boxRef}
      >
        <span className="toast-dot" aria-hidden="true" />
        <span className="toast-msg" part="message">
          {st.message}
        </span>
      </div>
    );
  }

  return defineReactSakugaControl(fx, "sakuga-toast", {
    observedAttributes: ["tone"],
    Component: SakugaToastShadow,
    initState() {
      return {
        visible: false,
        message: "",
        y: new Spring(0, 440, 22),
        landed: true,
        token: 0,
        calmTimer: null,
      };
    },
    extendPrototype(proto) {
      Object.defineProperty(proto, "tone", {
        get() {
          return this.getAttribute("tone") || "info";
        },
        set(v) {
          this.setAttribute("tone", v || "info");
        },
      });

      proto.show = function show(message, { tone = "info", durationMs = 0 } = {}) {
        if (!this.ready) return;
        const st = this._state;
        this._bridge?.clearCalmTimer?.();
        const tok = ++st.token;
        const cleanTone = tone === "success" || tone === "error" ? tone : "info";
        this.setAttribute("tone", cleanTone);
        st.message = String(message ?? "");
        st.visible = true;

        if (fx.calm) {
          st.y.snap(0);
          st.landed = true;
          this._requestRender(true);
        } else {
          st.y.x = -18;
          st.y.v = 0;
          st.y.to = 0;
          st.landed = false;
          this._requestRender(true);
          this.wake();
        }

        if (durationMs > 0) {
          if (fx.calm) {
            st.calmTimer = setTimeout(() => {
              if (st.token === tok) this.hide();
            }, durationMs);
          } else {
            later(durationMs, () => {
              if (st.token === tok) this.hide();
            });
          }
        }
      };

      proto.hide = function hide() {
        if (!this.ready) return;
        const st = this._state;
        st.token += 1;
        this._bridge?.clearCalmTimer?.();
        st.visible = false;
        st.y.snap(0);
        st.landed = true;
        this._requestRender(true);
        this.sleep();
      };
    },
  });
}
