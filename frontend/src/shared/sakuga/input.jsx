import React, { useLayoutEffect, useRef } from "react";
import { defineReactSakugaControl, useSakugaHostBridge } from "./shadowAdapter.jsx";

const MIRRORED_ATTRS = [
  "type",
  "placeholder",
  "autocomplete",
  "min",
  "max",
  "step",
  "minlength",
  "maxlength",
  "pattern",
];

let measureCtx = null;

function measurePrefixWidth(input, prefix) {
  if (!prefix) return 0;
  try {
    if (!measureCtx) {
      const c = document.createElement("canvas");
      measureCtx = c && typeof c.getContext === "function" ? c.getContext("2d") : null;
    }
    if (!measureCtx) return prefix.length * 7.5;
    const cs = window.getComputedStyle(input);
    measureCtx.font =
      cs.font || `${cs.fontWeight || "500"} ${cs.fontSize || "13.5px"} ${cs.fontFamily || "sans-serif"}`;
    return measureCtx.measureText(prefix).width;
  } catch (_err) {
    return prefix.length * 7.5;
  }
}

export function registerSakugaInput(fx) {
  if (!fx) return null;
  const { Spring, clamp, rnd, puff, ticks } = fx;

  function SakugaInputShadow({ host, version }) {
    const wrapRef = useRef(null);
    const inputRef = useRef(null);
    const rtRef = useRef(null);

    const syncFormState = () => {
      const input = inputRef.current;
      if (!host.internals || !input) return;
      host.internals.setFormValue(input.disabled ? null : input.value);
      if (input.disabled) {
        host.internals.setValidity({});
      } else {
        host.internals.setValidity(input.validity, input.validationMessage, input);
      }
    };

    const bridgeRef = useRef(null);
    if (!bridgeRef.current) {
      bridgeRef.current = {
        getInput: () => inputRef.current,
        syncFormState,
        onFrame(dt) {
          const rt = rtRef.current;
          const wrap = wrapRef.current;
          if (!rt || !wrap) return false;
          if (fx.calm) {
            bridgeRef.current.onReducedMotion();
            return false;
          }
          rt.nudge.step(dt);
          if (rt.nudge.settled(0.02, 0.1)) {
            rt.nudge.snap(0);
            wrap.style.transform = "";
            return false;
          }
          const dy = clamp(rt.nudge.x, -1.8, 1.8);
          wrap.style.transform = `translateY(${dy.toFixed(2)}px)`;
          return true;
        },
        onReducedMotion() {
          const rt = rtRef.current;
          const wrap = wrapRef.current;
          if (rt && rt.nudge) rt.nudge.snap(0);
          if (wrap) wrap.style.transform = "";
        },
      };
    }
    useSakugaHostBridge(host, bridgeRef.current);

    useLayoutEffect(() => {
      const input = inputRef.current;
      if (!input) return undefined;

      const defaultVal = host.getAttribute("value") ?? "";
      host._state.defaultValue = defaultVal;
      const initialVal = host._state.pendingValue !== undefined ? host._state.pendingValue : defaultVal;
      host._state.pendingValue = undefined;
      input.value = initialVal;

      const rt = {
        composing: false,
        lastTypeTs: 0,
        streak: 0,
        nudge: new Spring(0, 620, 26),
      };
      rtRef.current = rt;

      const spawnCaretDust = () => {
        if (fx.calm || rt.composing) return;
        if ((input.type || "text").toLowerCase() === "password") return;
        const rect = input.getBoundingClientRect();
        if (!rect || rect.width < 40 || rect.height < 16 || rect.top < 14) return;

        const cs = window.getComputedStyle(input);
        const padLeft = parseFloat(cs.paddingLeft) || 11;
        let caretIdx = input.value.length;
        try {
          if (typeof input.selectionStart === "number") {
            caretIdx = input.selectionStart;
          }
        } catch (_err) {
          // Some input types (e.g. number) disallow selectionStart.
        }
        const prefix = input.value.slice(0, caretIdx);
        const textW = measurePrefixWidth(input, prefix);
        const localX = clamp(padLeft + textW - (input.scrollLeft || 0), 10, rect.width - 10);
        const pageX = rect.left + (window.scrollX || 0) + localX;
        const pageY = rect.top + (window.scrollY || 0) + 4;

        puff(pageX, pageY, { n: 2, size: 4.0, vx: rnd(-10, 10), vy: -18, life: 0.34, spread: 0.7 });
        if (rt.streak >= 3) {
          ticks(pageX, pageY - 2, { n: 2, r: 4, len: 6, dir: -Math.PI / 2, fan: 0.7, life: 0.26 });
        }
      };

      const onCompStart = () => {
        rt.composing = true;
      };
      const onCompEnd = () => {
        rt.composing = false;
      };
      const onInput = (e) => {
        syncFormState();
        if (e && e.isComposing) return;
        if (fx.calm) return;

        const ts = fx.paused ? fx.now * 1000 : performance.now();
        const gap = ts - rt.lastTypeTs;
        rt.lastTypeTs = ts;
        if (gap > 0 && gap < 340) {
          rt.streak += 1;
        } else {
          rt.streak = 1;
        }

        if (rt.streak >= 2 || (input.value && input.value.length >= 2)) {
          spawnCaretDust();
          rt.nudge.v = clamp(rt.nudge.v + 16, -24, 24);
          host.wake();
        }
      };
      const onChange = () => {
        syncFormState();
        host.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
      };

      input.addEventListener("compositionstart", onCompStart);
      input.addEventListener("compositionend", onCompEnd);
      input.addEventListener("input", onInput);
      input.addEventListener("change", onChange);
      syncFormState();

      return () => {
        input.removeEventListener("compositionstart", onCompStart);
        input.removeEventListener("compositionend", onCompEnd);
        input.removeEventListener("input", onInput);
        input.removeEventListener("change", onChange);
      };
    }, [host]);

    useLayoutEffect(() => {
      const input = inputRef.current;
      if (!input) return;
      for (const attr of MIRRORED_ATTRS) {
        if (host.hasAttribute(attr)) {
          input.setAttribute(attr, host.getAttribute(attr) || "");
        } else if (attr === "type") {
          input.type = "text";
        } else {
          input.removeAttribute(attr);
        }
      }
      input.disabled = host.disabled || Boolean(host._state.formDisabled);
      input.required = host.required;
      input.readOnly = host.readOnly;
      const lbl = host.getAttribute("label") || "";
      const ariaLbl = host.getAttribute("aria-label") || "";
      const accessibleName = ariaLbl || lbl;
      if (accessibleName) input.setAttribute("aria-label", accessibleName);
      else input.removeAttribute("aria-label");
      syncFormState();
    }, [host, version]);

    const label = host.getAttribute("label") || "";

    return (
      <div className="in-field" part="field">
        <label className="in-label" part="label" htmlFor="sk-in">
          {label}
        </label>
        <div className="in-wrap" part="control" ref={wrapRef}>
          <input id="sk-in" part="input" type={host.getAttribute("type") || "text"} ref={inputRef} />
        </div>
      </div>
    );
  }

  return defineReactSakugaControl(fx, "sakuga-input", {
    formAssociated: true,
    delegates: true,
    observedAttributes: [
      "type",
      "name",
      "value",
      "label",
      "aria-label",
      "placeholder",
      "required",
      "disabled",
      "readonly",
      "autocomplete",
      "min",
      "max",
      "step",
      "minlength",
      "maxlength",
      "pattern",
    ],
    Component: SakugaInputShadow,
    initState() {
      return {
        defaultValue: "",
        pendingValue: undefined,
        formDisabled: false,
      };
    },
    onAttributeChanged(host, name, _oldVal, newVal) {
      const input = host._bridge?.getInput?.();
      if (!input) {
        if (name === "value") host._state.pendingValue = newVal ?? "";
        return;
      }
      if (name === "value") {
        input.value = newVal ?? "";
        host._bridge.syncFormState();
      }
    },
    onFormReset(host) {
      host.value = host._state.defaultValue;
    },
    onFormDisabled(host, disabled) {
      host._state.formDisabled = Boolean(disabled);
      const input = host._bridge?.getInput?.();
      if (!input) return;
      input.disabled = host._state.formDisabled || host.disabled;
      host._bridge.syncFormState();
    },
    onFormStateRestore(host, state) {
      if (typeof state === "string") host.value = state;
    },
    extendPrototype(proto) {
      Object.defineProperties(proto, {
        value: {
          get() {
            const input = this._bridge?.getInput?.();
            if (input) return input.value;
            if (this._state?.pendingValue !== undefined) return this._state.pendingValue;
            return this.getAttribute("value") ?? "";
          },
          set(v) {
            const str = v === null || v === undefined ? "" : String(v);
            const input = this._bridge?.getInput?.();
            if (input) {
              input.value = str;
              this._bridge.syncFormState();
            } else {
              this._state.pendingValue = str;
              this.setAttribute("value", str);
            }
          },
        },
        name: {
          get() {
            return this.getAttribute("name") || "";
          },
          set(v) {
            if (v === null || v === undefined) this.removeAttribute("name");
            else this.setAttribute("name", String(v));
          },
        },
        type: {
          get() {
            return this.getAttribute("type") || "text";
          },
          set(v) {
            this.setAttribute("type", v || "text");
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
        disabled: {
          get() {
            return this.hasAttribute("disabled");
          },
          set(v) {
            this.toggleAttribute("disabled", Boolean(v));
          },
        },
        required: {
          get() {
            return this.hasAttribute("required");
          },
          set(v) {
            this.toggleAttribute("required", Boolean(v));
          },
        },
        readOnly: {
          get() {
            return this.hasAttribute("readonly");
          },
          set(v) {
            this.toggleAttribute("readonly", Boolean(v));
          },
        },
        validity: {
          get() {
            return this.internals ? this.internals.validity : this._bridge?.getInput?.()?.validity;
          },
        },
        validationMessage: {
          get() {
            return this.internals
              ? this.internals.validationMessage
              : this._bridge?.getInput?.()?.validationMessage || "";
          },
        },
      });

      proto.select = function select() {
        const input = this._bridge?.getInput?.();
        if (input && typeof input.select === "function") input.select();
      };
      proto.checkValidity = function checkValidity() {
        const input = this._bridge?.getInput?.();
        return this.internals ? this.internals.checkValidity() : input ? input.checkValidity() : true;
      };
      proto.reportValidity = function reportValidity() {
        const input = this._bridge?.getInput?.();
        return this.internals ? this.internals.reportValidity() : input ? input.reportValidity() : true;
      };
    },
  });
}
