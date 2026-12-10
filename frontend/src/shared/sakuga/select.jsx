import React, { useLayoutEffect, useRef } from "react";
import { defineReactSakugaControl, useSakugaHostBridge } from "./shadowAdapter.jsx";

function supportsBaseSelect() {
  return (
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("appearance", "base-select")
  );
}

function scanLightDomOptions(host) {
  const sigParts = [];
  const items = [];
  let defaultSelectedVal = null;

  const parseOption = (node, idx) => {
    const val = node.hasAttribute("value") ? node.getAttribute("value") : node.textContent;
    const text = node.textContent || "";
    const disabled = Boolean(node.disabled || node.hasAttribute("disabled"));
    const isDefaultSelected = Boolean(node.hasAttribute("selected") || node.defaultSelected);
    if (isDefaultSelected) {
      defaultSelectedVal = val;
    }
    sigParts.push(["O", val, text, disabled ? 1 : 0, isDefaultSelected ? 1 : 0]);
    return {
      kind: "option",
      key: `o-${idx}-${val}`,
      value: val,
      text,
      disabled,
      defaultSelected: isDefaultSelected,
    };
  };

  let idx = 0;
  for (const child of host.children) {
    if (child.tagName === "OPTGROUP") {
      const label = child.getAttribute("label") || "";
      const disabled = Boolean(child.disabled || child.hasAttribute("disabled"));
      sigParts.push(["G", label, disabled ? 1 : 0]);
      const groupOptions = [];
      for (const sub of child.children) {
        if (sub.tagName === "OPTION") {
          groupOptions.push(parseOption(sub, idx++));
        }
      }
      items.push({
        kind: "optgroup",
        key: `g-${idx}-${label}`,
        label,
        disabled,
        options: groupOptions,
      });
    } else if (child.tagName === "OPTION") {
      items.push(parseOption(child, idx++));
    }
  }

  return {
    sig: JSON.stringify(sigParts),
    items,
    defaultSelectedVal,
  };
}

function flattenOptionSpecs(items) {
  const flat = [];
  for (const item of items) {
    if (item.kind === "optgroup") {
      for (const opt of item.options) flat.push(opt);
    } else if (item.kind === "option") {
      flat.push(item);
    }
  }
  return flat;
}

function applyFormResetSelection(host, sel, st) {
  const opts = Array.from(sel.options);
  if (opts.length === 0) {
    sel.selectedIndex = -1;
    st.hasSelection = false;
    return;
  }
  let resetOpt = null;
  for (const opt of opts) {
    if (opt.defaultSelected) resetOpt = opt;
  }
  if (resetOpt) {
    sel.value = resetOpt.value;
  } else if (host.hasAttribute("value") && opts.some((o) => o.value === host.getAttribute("value"))) {
    sel.value = host.getAttribute("value");
  } else if (
    st.initialValue !== undefined &&
    opts.some((o) => o.value === st.initialValue)
  ) {
    sel.value = st.initialValue;
  } else {
    const firstEnabled = opts.find(
      (o) => !o.disabled && !(o.parentElement && o.parentElement.tagName === "OPTGROUP" && o.parentElement.disabled)
    );
    sel.selectedIndex = firstEnabled ? opts.indexOf(firstEnabled) : 0;
  }
  st.hasSelection = true;
}

export function registerSakugaSelect(fx) {
  if (!fx) return null;
  const { at, squashy, ticks } = fx;

  function SakugaSelectShadow({ host, version }) {
    const wrapRef = useRef(null);
    const selRef = useRef(null);
    const chevRef = useRef(null);
    const pressRef = useRef(null);
    const moRef = useRef(null);
    const baseSelectEnabled = useRef(supportsBaseSelect()).current;

    const st = host._state;
    const renderedOptionsVersion = st.optionsVersion;

    const isOptionsCommitPending = () =>
      !selRef.current || Boolean(st.pendingReconcile) || st.committedOptionsVersion !== st.optionsVersion;

    const isEffectivelyDisabled = () =>
      host.disabled || Boolean(st.formDisabled) || Boolean(selRef.current && selRef.current.disabled);

    const syncFormState = () => {
      const sel = selRef.current;
      if (!host.internals || !sel) return;
      host.internals.setFormValue(sel.disabled ? null : sel.value);
      if (sel.disabled) {
        host.internals.setValidity({});
      } else {
        host.internals.setValidity(sel.validity, sel.validationMessage, sel);
      }
    };

    const reconcileSelectionAfterOptions = (targetOptionsVersion) => {
      const sel = selRef.current;
      if (!sel) return;
      if (targetOptionsVersion !== st.optionsVersion) {
        return;
      }
      st.committedOptionsVersion = targetOptionsVersion;
      const flatSpecs = flattenOptionSpecs(st.optionsModel);
      const opts = Array.from(sel.options);
      for (let i = 0; i < opts.length && i < flatSpecs.length; i += 1) {
        opts[i].defaultSelected = Boolean(flatSpecs[i].defaultSelected);
      }

      const prev = st.pendingReconcile || { prevCount: 0, prevSelectedIndex: -1, prevValue: "" };
      st.pendingReconcile = null;
      const hasPendingFormReset = Boolean(st.pendingFormReset);
      st.pendingFormReset = false;
      const hasPending = st.pendingValue !== undefined;
      const pendingVal = st.pendingValue;
      const pendingSource = st.pendingValueSource;
      const hasPendingSelectedIndex = st.pendingSelectedIndex !== undefined;
      const pendingIndex = st.pendingSelectedIndex;
      const defaultSelectedVal = st.defaultSelectedVal;
      const hasOptionValue = (val) => opts.some((o) => o.value === val);

      if (opts.length === 0) {
        sel.selectedIndex = -1;
        st.pendingSelectedIndex = undefined;
        if (hasPendingFormReset) {
          st.hasSelection = false;
        }
        if (hasPending && prev.prevCount > 0 && pendingSource !== "attribute") {
          st.pendingValue = undefined;
          st.pendingValueSource = null;
        }
        syncFormState();
        return;
      }

      if (hasPendingFormReset) {
        applyFormResetSelection(host, sel, st);
        syncFormState();
        return;
      }

      if (hasPendingSelectedIndex) {
        sel.selectedIndex = pendingIndex;
        st.hasSelection = true;
        st.pendingSelectedIndex = undefined;
      } else if (hasPending) {
        sel.value = String(pendingVal);
        st.hasSelection = true;
        st.pendingValue = undefined;
        st.pendingValueSource = null;
      } else if (st.hasSelection) {
        if (prev.prevSelectedIndex >= 0 && hasOptionValue(prev.prevValue)) {
          sel.value = prev.prevValue;
        } else if (prev.prevCount > 0 && prev.prevSelectedIndex === -1 && defaultSelectedVal === null) {
          sel.selectedIndex = -1;
        } else if (defaultSelectedVal !== null) {
          sel.value = defaultSelectedVal;
        }
      } else if (host.hasAttribute("value") && hasOptionValue(host.getAttribute("value"))) {
        sel.value = host.getAttribute("value");
        st.hasSelection = true;
      } else if (defaultSelectedVal !== null) {
        sel.value = defaultSelectedVal;
        st.hasSelection = true;
      } else {
        st.hasSelection = true;
      }

      if (st.initialValue === undefined && opts.length > 0) {
        st.initialValue = sel.value;
      }
      syncFormState();
    };

    const syncOptionsIfNeeded = (force = false) => {
      const scanned = scanLightDomOptions(host);
      if (!force && scanned.sig === st.lastSig) {
        return false;
      }
      const sel = selRef.current;
      if (!st.pendingReconcile) {
        st.pendingReconcile = sel
          ? {
              prevCount: sel.options.length,
              prevSelectedIndex: sel.selectedIndex,
              prevValue: sel.selectedIndex >= 0 ? sel.value : "",
            }
          : { prevCount: 0, prevSelectedIndex: -1, prevValue: "" };
      }
      st.lastSig = scanned.sig;
      st.optionsModel = scanned.items;
      st.defaultSelectedVal = scanned.defaultSelectedVal;
      st.optionsVersion += 1;
      host._requestRender(true);
      return true;
    };

    const observeOptions = () => {
      if (!moRef.current) return;
      moRef.current.observe(host, {
        childList: true,
        subtree: true,
        attributes: true,
        attributeFilter: ["value", "disabled", "selected", "label"],
        characterData: true,
      });
    };

    const bridgeRef = useRef(null);
    if (!bridgeRef.current) {
      bridgeRef.current = {
        getSelect: () => selRef.current,
        isOptionsCommitPending,
        syncOptionsIfNeeded,
        syncFormState,
        onFrame(dt) {
          return pressRef.current ? pressRef.current.step(dt) : false;
        },
        onReducedMotion() {
          if (pressRef.current) pressRef.current.snap();
        },
        onReconnect() {
          observeOptions();
          syncOptionsIfNeeded(false);
        },
        onDisconnect() {
          if (moRef.current) moRef.current.disconnect();
        },
      };
    }
    useSakugaHostBridge(host, bridgeRef.current);

    // Mount effect: wire squashy, native select events, MutationObserver, and initial fieldset disabled detection.
    useLayoutEffect(() => {
      const wrap = wrapRef.current;
      const sel = selRef.current;
      if (!wrap || !sel) return undefined;

      st.formDisabled =
        Boolean(st.formDisabled) ||
        (typeof host.matches === "function" && !host.disabled && host.matches(":disabled"));
      if (
        st.pendingValue === undefined &&
        st.pendingSelectedIndex === undefined &&
        !st.hasSelection &&
        host.hasAttribute("value")
      ) {
        st.pendingValue = host.getAttribute("value");
        st.pendingValueSource = "attribute";
      }

      const press = squashy(wrap, {
        low: 0.94,
        wide: 0.25,
        k: 560,
        d: 18,
        onWake: () => host.wake(),
        isDisabled: isEffectivelyDisabled,
      });
      pressRef.current = press;

      const onInput = () => {
        st.hasSelection = true;
        st.pendingValue = undefined;
        st.pendingValueSource = null;
        st.pendingSelectedIndex = undefined;
        st.pendingFormReset = false;
        syncFormState();
      };
      const onChange = (e) => {
        if (e && e.composed) e.stopPropagation();
        st.hasSelection = true;
        st.pendingValue = undefined;
        st.pendingValueSource = null;
        st.pendingSelectedIndex = undefined;
        st.pendingFormReset = false;
        press.releaseUp();
        syncFormState();
        if (!fx.calm) {
          press.pop.x = 1.03;
          host.wake();
          const chev = chevRef.current;
          const c = chev ? at(chev) : null;
          if (c && c.w > 0 && c.h > 0) {
            ticks(c.x + 8, c.y - 6, { n: 3, r: 5, len: 8, dir: -0.65, fan: 0.45, life: 0.34 });
          } else {
            const b = at(wrap || sel, 1, 0);
            if (b.w > 0 && b.h > 0) {
              ticks(b.x - 6, b.y + 4, { n: 3, r: 5, len: 8, dir: -0.65, fan: 0.45, life: 0.34 });
            }
          }
        }
        host.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
      };

      sel.addEventListener("input", onInput);
      sel.addEventListener("change", onChange);

      if (typeof MutationObserver === "function") {
        moRef.current = new MutationObserver((records) => {
          if (!Array.isArray(records) || records.length === 0) return;
          const relevant = records.some((rec) => {
            if (rec.type === "attributes") {
              if (rec.target === host) return false;
              const tag = rec.target && rec.target.tagName;
              return tag === "OPTION" || tag === "OPTGROUP";
            }
            return true;
          });
          if (relevant) syncOptionsIfNeeded(false);
        });
        observeOptions();
      }

      // Catch light-DOM <option> children appended between constructor and React commit.
      syncOptionsIfNeeded(false);

      return () => {
        st.committedOptionsVersion = -1;
        press.snap();
        pressRef.current = null;
        sel.removeEventListener("input", onInput);
        sel.removeEventListener("change", onChange);
        if (moRef.current) {
          moRef.current.disconnect();
          moRef.current = null;
        }
      };
    }, [host]);

    // Reconcile option selection whenever the scanned light-DOM options commit.
    useLayoutEffect(() => {
      reconcileSelectionAfterOptions(renderedOptionsVersion);
    }, [host, renderedOptionsVersion]);

    // Sync disabled/required/aria-label/form state on attribute updates without disturbing open picker.
    useLayoutEffect(() => {
      const sel = selRef.current;
      if (!sel) return;
      const nextDisabled = host.disabled || Boolean(st.formDisabled);
      if (sel.disabled !== nextDisabled) {
        sel.disabled = nextDisabled;
      }
      const nextRequired = host.required;
      if (sel.required !== nextRequired) {
        sel.required = nextRequired;
      }
      const lbl = host.getAttribute("label");
      if (lbl) {
        if (sel.getAttribute("aria-label") !== lbl) sel.setAttribute("aria-label", lbl);
      } else if (sel.hasAttribute("aria-label")) {
        sel.removeAttribute("aria-label");
      }
      syncFormState();
    }, [host, version]);

    const label = host.getAttribute("label") || undefined;
    const effectiveDisabled = host.disabled || Boolean(st.formDisabled);

    return (
      <div className="sel-wrap" part="control" ref={wrapRef}>
        <select
          part="select"
          ref={selRef}
          disabled={effectiveDisabled}
          required={host.required}
          aria-label={label}
        >
          {baseSelectEnabled ? (
            <button type="button" className="sel-btn" part="button">
              <selectedcontent className="sel-val" />
            </button>
          ) : null}
          {st.optionsModel.map((item) =>
            item.kind === "optgroup" ? (
              <optgroup key={item.key} label={item.label} disabled={item.disabled}>
                {item.options.map((opt) => (
                  <option key={opt.key} value={opt.value} disabled={opt.disabled}>
                    {opt.text}
                  </option>
                ))}
              </optgroup>
            ) : (
              <option key={item.key} value={item.value} disabled={item.disabled}>
                {item.text}
              </option>
            )
          )}
        </select>
        <span className="sel-chev" part="chevron" aria-hidden="true" ref={chevRef}>
          <svg
            viewBox="0 0 16 16"
            width="14"
            height="14"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="m4 6 4 4 4-4" />
          </svg>
        </span>
      </div>
    );
  }

  return defineReactSakugaControl(fx, "sakuga-select", {
    formAssociated: true,
    delegates: true,
    fromChildren: true,
    observedAttributes: ["name", "value", "label", "required", "disabled"],
    Component: SakugaSelectShadow,
    initState(host) {
      const scanned = scanLightDomOptions(host);
      const hasAttrValue = host.hasAttribute("value");
      return {
        lastSig: scanned.sig,
        optionsModel: scanned.items,
        defaultSelectedVal: scanned.defaultSelectedVal,
        optionsVersion: 0,
        committedOptionsVersion: -1,
        pendingReconcile: null,
        pendingFormReset: false,
        pendingSelectedIndex: undefined,
        initialValue: undefined,
        hasSelection: false,
        formDisabled: false,
        pendingValue: hasAttrValue ? host.getAttribute("value") : undefined,
        pendingValueSource: hasAttrValue ? "attribute" : null,
      };
    },
    beforeSetup(host) {
      const scanned = scanLightDomOptions(host);
      host._state.lastSig = scanned.sig;
      host._state.optionsModel = scanned.items;
      host._state.defaultSelectedVal = scanned.defaultSelectedVal;
    },
    afterSetup(host) {
      // Ensure light-DOM options parsed after constructor (e.g. HTML parser upgrade) are reflected.
      host._bridge?.syncOptionsIfNeeded?.(false);
    },
    onAttributeChanged(host, name, oldVal, newVal) {
      if (name !== "value" || oldVal === newVal) return;
      const sel = host._bridge?.getSelect?.();
      if (!sel) {
        host._state.pendingValue = newVal === null ? "" : newVal;
        host._state.pendingValueSource = "attribute";
        host._state.pendingSelectedIndex = undefined;
        host._state.pendingFormReset = false;
        return;
      }
      const next = newVal === null ? "" : newVal;
      host._state.pendingValue = next;
      host._state.pendingValueSource = "attribute";
      host._state.pendingSelectedIndex = undefined;
      host._state.pendingFormReset = false;
      host._bridge.syncOptionsIfNeeded(false);
      if (host._bridge.isOptionsCommitPending()) {
        return;
      }
      if (sel.options.length > 0) {
        if (sel.value !== next) {
          sel.value = next;
        }
        host._state.hasSelection = true;
        host._state.pendingValue = undefined;
        host._state.pendingValueSource = null;
      }
      host._bridge.syncFormState();
    },
    onFormReset(host) {
      host._state.pendingValue = undefined;
      host._state.pendingValueSource = null;
      host._state.pendingSelectedIndex = undefined;
      const sel = host._bridge?.getSelect?.();
      if (!sel) {
        host._state.pendingFormReset = true;
        return;
      }
      host._bridge.syncOptionsIfNeeded(false);
      if (host._bridge.isOptionsCommitPending()) {
        host._state.pendingFormReset = true;
        return;
      }
      host._state.pendingFormReset = false;
      applyFormResetSelection(host, sel, host._state);
      host._bridge.syncFormState();
    },
    onFormDisabled(host, disabled) {
      host._state.formDisabled = Boolean(disabled);
      const sel = host._bridge?.getSelect?.();
      if (!sel) return;
      sel.disabled = host.disabled || host._state.formDisabled;
      host._bridge.syncFormState();
    },
    onFormStateRestore(host, state) {
      if (typeof state === "string") host.value = state;
    },
    extendPrototype(proto) {
      Object.defineProperties(proto, {
        form: {
          get() {
            return this.internals ? this.internals.form : null;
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
        options: {
          get() {
            this._bridge?.syncOptionsIfNeeded?.(false);
            const sel = this._bridge?.getSelect?.();
            return sel ? sel.options : [];
          },
        },
        selectedIndex: {
          get() {
            this._bridge?.syncOptionsIfNeeded?.(false);
            const sel = this._bridge?.getSelect?.();
            return sel ? sel.selectedIndex : -1;
          },
          set(i) {
            this._bridge?.syncOptionsIfNeeded?.(false);
            this._state.hasSelection = true;
            this._state.pendingValue = undefined;
            this._state.pendingValueSource = null;
            this._state.pendingFormReset = false;
            const sel = this._bridge?.getSelect?.();
            if (!sel || this._bridge.isOptionsCommitPending()) {
              this._state.pendingSelectedIndex = i;
              return;
            }
            this._state.pendingSelectedIndex = undefined;
            if (sel.selectedIndex !== i) {
              sel.selectedIndex = i;
            }
            this._bridge.syncFormState();
          },
        },
        value: {
          get() {
            this._bridge?.syncOptionsIfNeeded?.(false);
            const sel = this._bridge?.getSelect?.();
            if (sel) return sel.value;
            return this._state?.pendingValue !== undefined
              ? this._state.pendingValue
              : this.getAttribute("value") ?? "";
          },
          set(v) {
            const str = v === null || v === undefined ? "" : String(v);
            this._state.pendingValue = str;
            this._state.pendingValueSource = "property";
            this._state.pendingSelectedIndex = undefined;
            this._state.pendingFormReset = false;
            const sel = this._bridge?.getSelect?.();
            if (sel) {
              this._bridge.syncOptionsIfNeeded(false);
              this._state.hasSelection = true;
              if (this._bridge.isOptionsCommitPending()) {
                return;
              }
              if (sel.value !== str) {
                sel.value = str;
              }
              this._state.pendingValue = undefined;
              this._state.pendingValueSource = null;
              this._bridge.syncFormState();
            }
          },
        },
        validity: {
          get() {
            return this.internals ? this.internals.validity : this._bridge?.getSelect?.()?.validity;
          },
        },
        validationMessage: {
          get() {
            return this.internals
              ? this.internals.validationMessage
              : this._bridge?.getSelect?.()?.validationMessage || "";
          },
        },
      });

      proto._syncOptionsIfNeeded = function _syncOptionsIfNeeded(force = false) {
        return Boolean(this._bridge?.syncOptionsIfNeeded?.(force));
      };
      proto.checkValidity = function checkValidity() {
        const sel = this._bridge?.getSelect?.();
        return this.internals ? this.internals.checkValidity() : sel ? sel.checkValidity() : true;
      };
      proto.reportValidity = function reportValidity() {
        const sel = this._bridge?.getSelect?.();
        return this.internals ? this.internals.reportValidity() : sel ? sel.reportValidity() : true;
      };
    },
  });
}
