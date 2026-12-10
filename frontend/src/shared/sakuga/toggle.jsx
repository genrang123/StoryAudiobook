import React, { useLayoutEffect, useRef } from "react";
import { defineReactSakugaControl, useSakugaHostBridge } from "./shadowAdapter.jsx";

const TRAVEL = 18;

export function registerSakugaToggle(fx) {
  if (!fx) return null;
  const { Spring, at, ticks, kira, puff } = fx;

  function SakugaToggleShadow({ host, version }) {
    const controlRef = useRef(null);
    const inputRef = useRef(null);
    const thumbRef = useRef(null);
    const rtRef = useRef(null);

    const syncFormState = () => {
      const input = inputRef.current;
      if (!host.internals || !input) return;
      host.internals.setFormValue(!input.disabled && input.checked ? host.value : null);
      if (input.disabled) {
        host.internals.setValidity({});
      } else {
        host.internals.setValidity(input.validity, input.validationMessage, input);
      }
    };

    const paintThumb = () => {
      const thumb = thumbRef.current;
      const rt = rtRef.current;
      if (!thumb || !rt) return;
      const x = rt.pos.x;
      const v = rt.pos.v;
      const py = rt.press.x;
      const stretch = 1 + Math.min(0.45, Math.abs(v) * 0.06);
      const sx = stretch * (1 + (1 - py) * 0.45);
      const sy = py / Math.sqrt(stretch);
      const px = x * TRAVEL;
      if (Math.abs(sx - 1) < 0.002 && Math.abs(sy - 1) < 0.002) {
        thumb.style.transform = px === 0 ? "" : `translateX(${px.toFixed(2)}px)`;
      } else {
        thumb.style.transform = `translateX(${px.toFixed(2)}px) scale(${sx.toFixed(4)}, ${sy.toFixed(4)})`;
      }
    };

    const bridgeRef = useRef(null);
    if (!bridgeRef.current) {
      bridgeRef.current = {
        getInput: () => inputRef.current,
        setCheckedImmediate(on) {
          const input = inputRef.current;
          const rt = rtRef.current;
          if (!input || !rt) return;
          input.checked = Boolean(on);
          rt.pos.snap(input.checked ? 1 : 0);
          rt.press.snap(1);
          paintThumb();
          syncFormState();
        },
        syncFormState,
        onFrame(dt) {
          const rt = rtRef.current;
          if (!rt) return false;
          if (fx.calm) {
            bridgeRef.current.onReducedMotion();
            return false;
          }
          rt.pos.step(dt);
          rt.press.step(dt);
          const pDone = rt.pos.settled(0.001, 0.01);
          const sDone = rt.press.settled(0.001, 0.01);
          if (pDone) rt.pos.snap();
          if (sDone) rt.press.snap();
          paintThumb();
          return !(pDone && sDone);
        },
        onReducedMotion() {
          const rt = rtRef.current;
          if (rt) {
            rt.pos.snap(host.checked ? 1 : 0);
            rt.press.snap(1);
            paintThumb();
          }
        },
      };
    }
    useSakugaHostBridge(host, bridgeRef.current);

    useLayoutEffect(() => {
      const input = inputRef.current;
      const control = controlRef.current;
      if (!input || !control) return undefined;

      const initialChecked =
        host._state.pendingChecked !== undefined
          ? Boolean(host._state.pendingChecked)
          : host.hasAttribute("checked");
      host._state.defaultChecked = host.hasAttribute("checked");
      host._state.pendingChecked = undefined;
      input.checked = initialChecked;

      const rt = {
        pos: new Spring(input.checked ? 1 : 0, 540, 22),
        press: new Spring(1, 560, 16),
      };
      rtRef.current = rt;

      input.disabled = host.disabled || Boolean(host._state.formDisabled);
      input.required = host.required;
      syncFormState();
      paintThumb();

      const onPointerDown = () => {
        if (input.disabled || fx.calm) return;
        rt.press.to = 0.82;
        host.wake();
      };
      const onRelease = () => {
        if (rt.press.to !== 1) {
          rt.press.to = 1;
          if (!fx.calm) host.wake();
        }
      };
      const onChange = () => {
        const on = input.checked;
        syncFormState();
        rt.press.to = 1;
        if (fx.calm) {
          rt.pos.snap(on ? 1 : 0);
          rt.press.snap(1);
          paintThumb();
        } else {
          rt.pos.to = on ? 1 : 0;
          host.wake();
          const c = at(control, on ? 0.8 : 0.2, 0.5);
          if (c.w > 0 && c.h > 0) {
            if (on) {
              ticks(c.x + 6, c.y - 6, { n: 3, r: 5, len: 9, dir: -0.7, fan: 0.48, life: 0.36 });
              kira(c.x + 10, c.y - 10, { r: 6.5, life: 0.42 });
            } else {
              puff(c.x - 4, c.y - 2, { n: 3, size: 6, vx: -14, vy: -12, life: 0.42 });
            }
          }
        }
        host.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
      };

      input.addEventListener("pointerdown", onPointerDown);
      for (const ev of ["pointerup", "pointerleave", "pointercancel", "blur"]) {
        input.addEventListener(ev, onRelease);
      }
      input.addEventListener("change", onChange);

      return () => {
        input.removeEventListener("pointerdown", onPointerDown);
        for (const ev of ["pointerup", "pointerleave", "pointercancel", "blur"]) {
          input.removeEventListener(ev, onRelease);
        }
        input.removeEventListener("change", onChange);
      };
    }, [host]);

    useLayoutEffect(() => {
      const input = inputRef.current;
      if (!input) return;
      input.disabled = host.disabled || Boolean(host._state.formDisabled);
      input.required = host.required;
      syncFormState();
    }, [host, version]);

    const label = host.getAttribute("label") || "";
    const effectiveDisabled = host.disabled || Boolean(host._state.formDisabled);

    return (
      <label className="tg-label" part="label">
        <span className="tg-control" part="control" ref={controlRef}>
          <input
            type="checkbox"
            role="switch"
            ref={inputRef}
            aria-label={label || undefined}
            disabled={effectiveDisabled}
            required={host.required}
          />
          <span className="tg-track" part="track" />
          <span className="tg-thumb" part="thumb" ref={thumbRef} />
        </span>
        <span className="tg-text" part="text">
          {label}
        </span>
      </label>
    );
  }

  return defineReactSakugaControl(fx, "sakuga-toggle", {
    formAssociated: true,
    delegates: true,
    observedAttributes: ["checked", "value", "name", "label", "required", "disabled"],
    Component: SakugaToggleShadow,
    initState() {
      return {
        defaultChecked: false,
        pendingChecked: undefined,
        formDisabled: false,
      };
    },
    onAttributeChanged(host, name) {
      if (name === "checked" && host._bridge?.setCheckedImmediate) {
        host._bridge.setCheckedImmediate(host.hasAttribute("checked"));
      }
    },
    onFormReset(host) {
      host.checked = host._state.defaultChecked;
    },
    onFormDisabled(host, disabled) {
      host._state.formDisabled = Boolean(disabled);
      const input = host._bridge?.getInput?.();
      if (input) {
        input.disabled = host._state.formDisabled || host.disabled;
        host._bridge.syncFormState();
      }
    },
    onFormStateRestore(host, state) {
      host.checked = state !== null && state !== undefined && state !== "";
    },
    extendPrototype(proto) {
      Object.defineProperties(proto, {
        checked: {
          get() {
            const input = this._bridge?.getInput?.();
            if (input) return input.checked;
            if (this._state?.pendingChecked !== undefined) return Boolean(this._state.pendingChecked);
            return this.hasAttribute("checked");
          },
          set(v) {
            const on = Boolean(v);
            if (this._bridge?.getInput?.()) {
              this._bridge.setCheckedImmediate(on);
            } else {
              this._state.pendingChecked = on;
              this.toggleAttribute("checked", on);
            }
          },
        },
        value: {
          get() {
            return this.getAttribute("value") ?? "on";
          },
          set(v) {
            if (v === null || v === undefined) this.removeAttribute("value");
            else this.setAttribute("value", String(v));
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
        label: {
          get() {
            return this.getAttribute("label") || "";
          },
          set(v) {
            if (v === null || v === undefined) this.removeAttribute("label");
            else this.setAttribute("label", String(v));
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
        disabled: {
          get() {
            return this.hasAttribute("disabled");
          },
          set(v) {
            this.toggleAttribute("disabled", Boolean(v));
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
