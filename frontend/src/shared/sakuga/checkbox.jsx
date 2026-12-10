import React, { useLayoutEffect, useRef } from "react";
import { defineReactSakugaControl, useSakugaHostBridge } from "./shadowAdapter.jsx";

export function registerSakugaCheckbox(fx) {
  if (!fx) return null;
  const { at, squashy, slash, shards, puff } = fx;

  function SakugaCheckboxShadow({ host, version }) {
    const inputRef = useRef(null);
    const boxRef = useRef(null);
    const pressRef = useRef(null);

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

    const bridgeRef = useRef(null);
    if (!bridgeRef.current) {
      bridgeRef.current = {
        getInput: () => inputRef.current,
        syncFormState,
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
      const input = inputRef.current;
      const box = boxRef.current;
      if (!input || !box) return undefined;

      const initialChecked =
        host._state.pendingChecked !== undefined
          ? Boolean(host._state.pendingChecked)
          : host.hasAttribute("checked");
      const initialIndeterminate =
        host._state.pendingIndeterminate !== undefined
          ? Boolean(host._state.pendingIndeterminate)
          : host.hasAttribute("indeterminate");
      host._state.defaultChecked = host.hasAttribute("checked");
      host._state.pendingChecked = undefined;
      host._state.pendingIndeterminate = undefined;
      input.checked = initialChecked;
      input.indeterminate = initialIndeterminate;
      input.disabled = host.disabled || Boolean(host._state.formDisabled);
      input.required = host.required;
      syncFormState();

      const press = squashy(box, {
        low: 0.8,
        wide: 0.48,
        k: 560,
        d: 15,
        onWake: () => host.wake(),
        isDisabled: () => host.disabled || Boolean(input.disabled),
      });
      pressRef.current = press;

      const onPointerDown = () => {
        if (input.disabled || fx.calm) return;
        press.s.to = 0.8;
        host.wake();
      };
      const onRelease = () => {
        if (press.s.to !== 1) {
          press.s.to = 1;
          if (!fx.calm) host.wake();
        }
      };
      const onChange = () => {
        const on = input.checked;
        syncFormState();
        press.s.to = 1;
        if (!fx.calm) {
          press.pop.x = on ? 1.14 : 0.94;
          host.wake();
          const c = at(box);
          if (c.w > 0 && c.h > 0) {
            if (on) {
              slash(c.x + 8, c.y - 4, { len: 36, ang: -0.65, thick: 5.5, life: 0.3 });
              shards(c.x + 6, c.y - 4, { n: 3, size: 3.2, speed: 105, life: 0.36, dir: -0.8, arc: 1.1, grav: 280 });
            } else {
              puff(c.x, c.y, { n: 3, size: 5.5, vy: -10, life: 0.36 });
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
        press.snap();
        pressRef.current = null;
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
      <label className="cb-label" part="label">
        <span className="cb-control" part="control">
          <input
            type="checkbox"
            ref={inputRef}
            aria-label={label || undefined}
            disabled={effectiveDisabled}
            required={host.required}
          />
          <span className="cb-box" part="box" ref={boxRef}>
            <svg
              className="cb-mark cb-mark-check"
              viewBox="0 0 12 12"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M2.2 6.4 4.8 9l5-5.8" />
            </svg>
            <svg
              className="cb-mark cb-mark-dash"
              viewBox="0 0 12 12"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <path d="M2.5 6h7" />
            </svg>
          </span>
        </span>
        <span className="cb-text" part="text">
          {label}
        </span>
      </label>
    );
  }

  return defineReactSakugaControl(fx, "sakuga-checkbox", {
    formAssociated: true,
    delegates: true,
    observedAttributes: ["checked", "value", "name", "label", "required", "disabled", "indeterminate"],
    Component: SakugaCheckboxShadow,
    initState() {
      return {
        defaultChecked: false,
        pendingChecked: undefined,
        pendingIndeterminate: undefined,
        formDisabled: false,
      };
    },
    onAttributeChanged(host, name) {
      const input = host._bridge?.getInput?.();
      if (!input) return;
      if (name === "checked") {
        input.checked = host.hasAttribute("checked");
        host._bridge.syncFormState();
      } else if (name === "indeterminate") {
        input.indeterminate = host.hasAttribute("indeterminate");
      }
    },
    onFormReset(host) {
      const input = host._bridge?.getInput?.();
      if (input) input.indeterminate = false;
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
            const input = this._bridge?.getInput?.();
            if (input) {
              input.checked = on;
              input.indeterminate = false;
              this._bridge.syncFormState();
            } else {
              this._state.pendingChecked = on;
              this.toggleAttribute("checked", on);
            }
          },
        },
        indeterminate: {
          get() {
            const input = this._bridge?.getInput?.();
            if (input) return input.indeterminate;
            if (this._state?.pendingIndeterminate !== undefined) return Boolean(this._state.pendingIndeterminate);
            return this.hasAttribute("indeterminate");
          },
          set(v) {
            const on = Boolean(v);
            const input = this._bridge?.getInput?.();
            if (input) {
              input.indeterminate = on;
            } else {
              this._state.pendingIndeterminate = on;
              this.toggleAttribute("indeterminate", on);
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
