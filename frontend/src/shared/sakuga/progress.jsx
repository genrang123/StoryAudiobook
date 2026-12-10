import React, { useLayoutEffect, useRef } from "react";
import { defineReactSakugaControl, useSakugaHostBridge } from "./shadowAdapter.jsx";

export function registerSakugaProgress(fx) {
  if (!fx) return null;
  const { Spring, clamp, at, burst, kira } = fx;

  function SakugaProgressShadow({ host, version }) {
    const trackRef = useRef(null);
    const fillRef = useRef(null);
    const stepsRef = useRef(null);
    const st = host._state;

    const paintFill = () => {
      const fill = fillRef.current;
      if (!fill || !st.spring) return;
      fill.style.setProperty("--p", clamp(st.spring.x, 0, 1).toFixed(4));
    };

    const celebrateAnchor = (anchorEl, isLinear) => {
      if (fx.calm || !anchorEl) return;
      const fracX = isLinear ? clamp(st.spring.to, 0.08, 0.98) : 0.92;
      const fracY = isLinear ? 0.5 : 0.05;
      const pt = at(anchorEl, fracX, fracY);
      if (pt.w <= 0 || pt.h <= 0) return;
      const cy = isLinear ? pt.y : pt.y - 10;
      burst(pt.x, cy, { r: 18, spikes: 11, life: 0.3 });
      kira(pt.x + 15, cy - 10, { r: 6.5, life: 0.4 });
      kira(pt.x - 14, cy - 4, { r: 5, life: 0.34, col: "#C4B5FD" });
    };

    const bridgeRef = useRef(null);
    if (!bridgeRef.current) {
      bridgeRef.current = {
        getTrack: () => trackRef.current,
        getStepsList: () => stepsRef.current,
        paintFill,
        celebrateAnchor,
        onFrame(dt) {
          if (fx.calm) {
            bridgeRef.current.onReducedMotion();
            return false;
          }
          st.spring.step(dt);
          if (st.spring.settled(0.001, 0.005)) {
            st.spring.snap();
            paintFill();
            return false;
          }
          paintFill();
          return true;
        },
        onReducedMotion() {
          if (st.spring) {
            st.spring.snap();
            paintFill();
          }
        },
      };
    }
    useSakugaHostBridge(host, bridgeRef.current);

    useLayoutEffect(() => {
      paintFill();
    }, [host, version]);

    const isSteps = host.mode === "steps";
    const lbl = host.label;
    const max = st.overrideMax !== null ? st.overrideMax : host.max;
    const rawVal = st.overrideValue !== null ? st.overrideValue : host.value;
    const val = clamp(rawVal, 0, max);
    const pct = max > 0 ? Math.round((val / max) * 100) : 0;

    return (
      <>
        <div className="pg-linear" part="linear" hidden={isSteps}>
          <div className="pg-head">
            <span className="pg-title" part="label">
              {lbl}
            </span>
            <span className="pg-pct" part="percent">
              {`${pct}%`}
            </span>
          </div>
          <div className="pg-track" part="track" ref={trackRef}>
            <div className="pg-fill" part="fill" ref={fillRef} />
          </div>
          <progress max={max} value={val} aria-label={lbl || undefined} />
        </div>
        <ol className="pg-steps" part="steps" hidden={!isSteps} aria-label={lbl || undefined} ref={stepsRef}>
          {st.steps.map((step, idx) => {
            const id = String(step.id ?? idx + 1);
            const status = String(step.status || "pending");
            return (
              <li
                key={`${id}-${idx}`}
                className="pg-step"
                data-phase-id={id}
                data-status={status}
                aria-current={status === "active" ? "step" : undefined}
              >
                <span className="pg-step-num" aria-hidden="true">
                  {status === "done" ? "✓" : String(idx + 1)}
                </span>
                <span className="pg-step-label">{String(step.label ?? id)}</span>
              </li>
            );
          })}
        </ol>
      </>
    );
  }

  return defineReactSakugaControl(fx, "sakuga-progress", {
    observedAttributes: ["mode", "value", "max", "label"],
    Component: SakugaProgressShadow,
    initState(host) {
      const maxRaw = host.getAttribute("max");
      const max = maxRaw === null || maxRaw === "" ? 100 : Math.max(1, Number(maxRaw) || 100);
      const val = clamp(Number(host.getAttribute("value") || 0), 0, max);
      return {
        spring: new Spring(max > 0 ? val / max : 0, 320, 26),
        lastRunKey: null,
        prevStepStatus: new Map(),
        prevComplete: false,
        steps: [],
        overrideValue: null,
        overrideMax: null,
      };
    },
    onAttributeChanged(host, name) {
      const st = host._state;
      if (name === "value" || name === "max") {
        st.overrideValue = null;
        st.overrideMax = null;
        const max = host.max;
        const val = clamp(host.value, 0, max);
        st.spring.snap(max > 0 ? val / max : 0);
        host._bridge?.paintFill?.();
      }
    },
    extendPrototype(proto) {
      Object.defineProperties(proto, {
        mode: {
          get() {
            return (this.getAttribute("mode") || "linear").toLowerCase() === "steps" ? "steps" : "linear";
          },
          set(v) {
            this.setAttribute("mode", v === "steps" ? "steps" : "linear");
          },
        },
        value: {
          get() {
            return Number(this.getAttribute("value") || 0);
          },
          set(v) {
            this.setAttribute("value", String(Number(v) || 0));
          },
        },
        max: {
          get() {
            const raw = this.getAttribute("max");
            const n = raw === null || raw === "" ? 100 : Number(raw);
            return n > 0 ? n : 100;
          },
          set(v) {
            this.setAttribute("max", String(Number(v) || 100));
          },
        },
        label: {
          get() {
            return this.getAttribute("label") || "";
          },
          set(v) {
            if (v === null || v === undefined) this.removeAttribute("label");
            else this.setAttribute("label", String(v));
          },
        },
        _lastRunKey: {
          get() {
            return this._state ? this._state.lastRunKey : null;
          },
          set(v) {
            if (this._state) this._state.lastRunKey = v;
          },
        },
      });

      proto.update = function update(payload = {}, options = {}) {
        if (!this.ready) return;
        const st = this._state;
        const live = Boolean(options && options.live);
        const runKey =
          payload.runKey !== undefined && payload.runKey !== null ? String(payload.runKey) : "";
        const sameRun = Boolean(runKey && st.lastRunKey !== null && runKey === st.lastRunKey);

        const hasSteps = Array.isArray(payload.steps);
        if (hasSteps && this.mode !== "steps") {
          this.setAttribute("mode", "steps");
        }

        const newlyDonePhases = [];
        if (hasSteps) {
          for (const step of payload.steps) {
            const id = String(step.id ?? "");
            const status = String(step.status || "pending");
            const prev = st.prevStepStatus.get(id);
            if (live && sameRun && prev !== undefined && prev !== "done" && status === "done") {
              newlyDonePhases.push(id);
            }
          }
          st.steps = payload.steps.slice();
          st.prevStepStatus = new Map(
            payload.steps.map((step, idx) => [String(step.id ?? idx + 1), String(step.status || "pending")])
          );
        }

        const max = payload.max !== undefined ? Math.max(1, Number(payload.max) || 100) : this.max;
        const val =
          payload.value !== undefined
            ? clamp(Number(payload.value) || 0, 0, max)
            : clamp(this.value, 0, max);
        if (payload.max !== undefined) st.overrideMax = max;
        if (payload.value !== undefined) {
          st.overrideValue = val;
          const frac = val / max;
          if (live && sameRun && !fx.calm) {
            st.spring.to = frac;
            this.wake();
          } else {
            st.spring.snap(frac);
          }
        }

        this._requestRender(true);
        this._bridge?.paintFill?.();

        let isCompleteNow = Boolean(payload.complete);
        if (!isCompleteNow && hasSteps && payload.steps.length > 0) {
          isCompleteNow = payload.steps.every((s) => String(s.status || "") === "done");
        } else if (!isCompleteNow && !hasSteps && payload.value !== undefined) {
          isCompleteNow = val >= max;
        }

        const runJustCompleted = Boolean(live && sameRun && !st.prevComplete && isCompleteNow);
        st.lastRunKey = runKey || null;
        st.prevComplete = isCompleteNow;

        if (!live || !sameRun) return;

        let celebrated = false;
        const stepsEl = this._bridge?.getStepsList?.();
        const trackEl = this._bridge?.getTrack?.();

        for (const phaseId of newlyDonePhases) {
          this.emit("sakuga:done", { runKey, scope: "phase", phaseId });
          if (!celebrated) {
            const escaped = typeof CSS !== "undefined" && CSS.escape ? CSS.escape(phaseId) : phaseId;
            const stepEl = stepsEl ? stepsEl.querySelector(`.pg-step[data-phase-id="${escaped}"]`) : null;
            this._bridge?.celebrateAnchor?.(stepEl || stepsEl, false);
            celebrated = true;
          }
        }

        if (runJustCompleted) {
          const lastPhaseId = newlyDonePhases.length
            ? newlyDonePhases[newlyDonePhases.length - 1]
            : st.steps.length
              ? String(st.steps[st.steps.length - 1].id ?? "")
              : null;
          this.emit("sakuga:done", { runKey, scope: "run", phaseId: lastPhaseId });
          if (!celebrated) {
            const target = this.mode === "steps" ? stepsEl?.lastElementChild || stepsEl : trackEl;
            this._bridge?.celebrateAnchor?.(target, this.mode !== "steps");
          }
        }
      };
    },
  });
}
