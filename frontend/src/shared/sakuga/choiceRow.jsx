import React, { useLayoutEffect, useRef } from "react";
import { defineReactSakugaControl, useSakugaHostBridge } from "./shadowAdapter.jsx";

// Authentic upstream Sakuga Radio palette kept local to this component.
const RADIO_PALETTE = {
  fill: "#ffffff",
  shade: "#b8b3ff",
  line: "#5a4fd8",
  accent: "#ff5fa8",
  ink: "#1d1a4a",
};

const CHOICE_ROW_CSS = `
    :host {
      display: block;
      position: relative;
      max-width: 100%;
    }

    .cr-row {
      position: relative;
      display: flex;
      align-items: center;
      width: 100%;
      user-select: none;
      -webkit-user-select: none;
    }

    .dot {
      position: absolute;
      left: var(--cr-dot-left, 0px);
      top: var(--cr-dot-top, 50%);
      transform: var(--cr-dot-transform, translateY(-50%));
      z-index: 1;
      pointer-events: none;
      display: grid;
      place-items: center;
      flex: none;
      width: var(--cr-dot-size, 32px);
      height: var(--cr-dot-size, 32px);
      border: var(--cr-dot-bw, 3.2px) solid var(--cr-dot-line, #1d1a4a);
      border-radius: 50%;
      background: var(--cr-dot-bg, #ffffff);
      box-shadow: var(--cr-dot-sh, none);
      will-change: transform;
    }

    .dot::after {
      content: "";
      width: var(--cr-dot-inner, 19px);
      height: var(--cr-dot-inner, 19px);
      border-radius: 50%;
      background: var(--cr-dot-fill, #8f8df7);
      scale: var(--d, var(--cr-rest-d, 0));
    }

    :host([data-selected]) .dot::after {
      scale: var(--d, var(--cr-rest-d, 1));
    }

    ::slotted(button),
    ::slotted(label) {
      appearance: none;
      position: relative;
      display: inline-flex;
      align-items: center;
      width: 100%;
      min-height: var(--cr-dot-size, 32px);
      padding: 0 0 0 calc(var(--cr-dot-size, 32px) + var(--cr-gap, 12px));
      margin: 0;
      border: 0;
      background: transparent;
      font: inherit;
      color: inherit;
      text-align: left;
      cursor: pointer;
      user-select: none;
      -webkit-user-select: none;
    }

    :host([disabled]) .cr-row {
      opacity: 0.5;
      cursor: not-allowed;
    }

    :host([disabled]) ::slotted(button),
    :host([disabled]) ::slotted(label) {
      cursor: not-allowed;
    }
`;

function matchesDisabled(el) {
  if (!el) return false;
  if (el.disabled || el.getAttribute?.("aria-disabled") === "true") return true;
  if (typeof el.matches === "function") {
    try {
      return el.matches(":disabled");
    } catch (_err) {
      return false;
    }
  }
  return false;
}

function isInViewport(pt) {
  if (!pt || !(pt.w > 0 && pt.h > 0)) return false;
  const sx = window.scrollX || 0;
  const sy = window.scrollY || 0;
  const vw = window.innerWidth || 0;
  const vh = window.innerHeight || 0;
  return pt.x >= sx && pt.x <= sx + vw && pt.y >= sy && pt.y <= sy + vh;
}

function getChoiceControl(host, slotEl) {
  if (slotEl && typeof slotEl.assignedElements === "function") {
    const assigned = slotEl.assignedElements({ flatten: true });
    for (const el of assigned) {
      if (
        el.tagName === "BUTTON" ||
        el.tagName === "LABEL" ||
        (el.tagName === "INPUT" && el.type === "radio")
      ) {
        return el;
      }
    }
    if (assigned.length) return assigned[0];
  }
  return host.querySelector('button, label, input[type="radio"]') || host.firstElementChild || null;
}

function getChoiceRadio(ctrl) {
  if (!ctrl) return null;
  if (ctrl.tagName === "INPUT" && ctrl.type === "radio") return ctrl;
  if (ctrl.tagName === "LABEL") return ctrl.querySelector('input[type="radio"]');
  return null;
}

function readControlSelected(ctrl) {
  if (!ctrl) return false;
  const radio = getChoiceRadio(ctrl);
  if (radio) return Boolean(radio.checked);
  if (ctrl.hasAttribute("aria-selected")) {
    return ctrl.getAttribute("aria-selected") === "true";
  }
  const cur = ctrl.getAttribute("aria-current");
  return Boolean(cur && cur !== "false");
}

function isControlBusy(ctrl) {
  return Boolean(ctrl && ctrl.getAttribute("aria-busy") === "true");
}

export function registerSakugaChoiceRow(fx) {
  if (!fx) return null;
  const { Spring, later, at, ticks, lines, puff, sfx } = fx;

  function SakugaChoiceRowShadow({ host, version }) {
    const dotRef = useRef(null);
    const slotRef = useRef(null);
    const rtRef = useRef(null);

    if (!rtRef.current) {
      rtRef.current = {
        s: new Spring(0, 520, 14),
        selected: false,
        armed: false,
        armToken: 0,
        armTimer: 0,
        armedAnchor: null,
        fxGen: 0,
        radio: null,
        radioForm: null,
        onFormReset: null,
        mo: null,
      };
    }

    const isControlDisabled = (ctrl) => {
      if (host.disabled) return true;
      const radio = getChoiceRadio(ctrl);
      return matchesDisabled(radio || ctrl);
    };

    const writeDot = (val) => {
      const dot = dotRef.current;
      if (dot && dot.style) {
        dot.style.setProperty("--d", Math.max(0, val).toFixed(3));
      }
    };

    const clearDotOverride = () => {
      const dot = dotRef.current;
      if (dot && dot.style) {
        dot.style.removeProperty("--d");
      }
    };

    const clearArm = () => {
      const rt = rtRef.current;
      rt.armed = false;
      rt.armToken += 1;
      rt.armedAnchor = null;
      if (rt.armTimer) {
        clearTimeout(rt.armTimer);
        rt.armTimer = 0;
      }
    };

    const snapQuiet = (selected) => {
      const rt = rtRef.current;
      const next = Boolean(selected);
      rt.selected = next;
      host._state.selected = next;
      clearArm();
      host.toggleAttribute("data-selected", next);
      rt.s.snap(next ? 1 : 0);
      clearDotOverride();
      host.sleep();
    };

    const fireFx = (fallbackAnchor) => {
      const dot = dotRef.current;
      if (fx.calm || !dot) return;
      let c = at(dot);
      if (!isInViewport(c) && isInViewport(fallbackAnchor)) {
        c = fallbackAnchor;
      }
      if (!(c.w > 0 && c.h > 0)) return;
      const rt = rtRef.current;
      const gen = ++rt.fxGen;
      ticks(c.x, c.y, { dir: -2.3, n: 4, r: 20, len: 15, fan: 0.36, life: 0.5, col: RADIO_PALETTE.accent });
      lines(c.x - 26, c.y + 18, { n: 3, dir: 2.6, len: 26, spread: 6, col: RADIO_PALETTE.line });
      puff(c.x + 26, c.y - 22, {
        size: 8,
        n: 3,
        vx: 16,
        vy: -14,
        life: 0.7,
        fill: RADIO_PALETTE.fill,
        shade: RADIO_PALETTE.shade,
        line: RADIO_PALETTE.line,
      });
      later(120, () => {
        if (!host.isConnected || fx.calm || gen !== rt.fxGen) return;
        puff(c.x + 78, c.y + 2, {
          size: 7,
          n: 3,
          vx: 10,
          vy: -10,
          life: 0.6,
          fill: RADIO_PALETTE.fill,
          shade: RADIO_PALETTE.shade,
          line: RADIO_PALETTE.line,
        });
      });
      sfx("pon", c.x + 70, c.y - 76, {
        size: 86,
        rot: 0.06,
        life: 0.8,
        col: RADIO_PALETTE.fill,
        edge: RADIO_PALETTE.ink,
      });
    };

    const commitSelection = (selected, userInitiated) => {
      const rt = rtRef.current;
      const next = Boolean(selected);
      const fallbackAnchor = rt.armedAnchor;
      rt.selected = next;
      host._state.selected = next;
      clearArm();
      host.toggleAttribute("data-selected", next);
      if (fx.calm) {
        rt.fxGen += 1;
        rt.s.snap(next ? 1 : 0);
        clearDotOverride();
        host.sleep();
        return;
      }
      if (next && userInitiated) {
        rt.s.to = 1;
        writeDot(rt.s.x);
        host.wake();
        fireFx(fallbackAnchor);
        return;
      }
      if (!next) {
        rt.fxGen += 1;
        rt.s.to = 0;
        writeDot(rt.s.x);
        host.wake();
        return;
      }
      rt.s.snap(1);
      clearDotOverride();
      host.sleep();
    };

    const reconcileButton = () => {
      const rt = rtRef.current;
      const ctrl = getChoiceControl(host, slotRef.current);
      if (!ctrl || rt.radio) return;
      const nowSelected = readControlSelected(ctrl);
      const busy = isControlBusy(ctrl);
      if (nowSelected !== rt.selected) {
        const userInitiated = Boolean(nowSelected && rt.armed && !isControlDisabled(ctrl));
        commitSelection(nowSelected, userInitiated);
      } else if (!nowSelected && !busy && rt.armed && !rt.armTimer) {
        clearArm();
      }
    };

    const armForClick = () => {
      clearArm();
      if (fx.calm) return;
      const rt = rtRef.current;
      rt.armed = true;
      rt.armedAnchor = dotRef.current ? at(dotRef.current) : null;
      const token = ++rt.armToken;
      rt.armTimer = setTimeout(() => {
        if (rt.armToken !== token) return;
        rt.armTimer = 0;
        if (!rt.armed || !host.isConnected) {
          clearArm();
          return;
        }
        const cur = getChoiceControl(host, slotRef.current);
        if (!cur || isControlDisabled(cur)) {
          clearArm();
          return;
        }
        if (readControlSelected(cur)) {
          reconcileButton();
          return;
        }
        if (!isControlBusy(cur)) {
          clearArm();
        }
      }, 0);
    };

    const disarmSiblings = () => {
      const parent = host.parentElement;
      if (!parent) return;
      for (const peer of parent.querySelectorAll("sakuga-choice-row")) {
        if (peer !== host && typeof peer.cancelPending === "function") {
          peer.cancelPending();
        }
      }
    };

    const animateRadioSiblings = () => {
      const rt = rtRef.current;
      if (!rt.radio || !rt.radio.name) return;
      const root = rt.radio.form || host.getRootNode() || document;
      if (!root || typeof root.querySelectorAll !== "function") return;
      for (const peer of root.querySelectorAll("sakuga-choice-row")) {
        if (peer === host || !peer._bridge || typeof peer._bridge.getRadio !== "function") continue;
        const peerRadio = peer._bridge.getRadio();
        if (!peerRadio) continue;
        if (peerRadio.name !== rt.radio.name || peerRadio.form !== rt.radio.form) continue;
        const nowSel = Boolean(peerRadio.checked);
        if (nowSel !== peer.selected) {
          peer._bridge.commitSelection(nowSel, false);
        }
      }
    };

    const detachObservers = () => {
      const rt = rtRef.current;
      if (rt.mo) rt.mo.disconnect();
      if (rt.radioForm && rt.onFormReset) {
        rt.radioForm.removeEventListener("reset", rt.onFormReset);
        rt.radioForm = null;
      }
    };

    const bindControl = () => {
      const rt = rtRef.current;
      detachObservers();
      const ctrl = getChoiceControl(host, slotRef.current);
      rt.radio = getChoiceRadio(ctrl);
      if (rt.radio) {
        if (rt.radio.form) {
          rt.radioForm = rt.radio.form;
          rt.onFormReset ||= () => {
            Promise.resolve().then(() => {
              if (host.isConnected) host.sync();
            });
          };
          rt.radioForm.addEventListener("reset", rt.onFormReset);
        }
      } else if (ctrl && rt.mo) {
        rt.mo.observe(ctrl, {
          attributes: true,
          attributeFilter: ["aria-current", "aria-selected", "aria-busy", "disabled", "aria-disabled"],
        });
      }
      snapQuiet(readControlSelected(ctrl));
    };

    const bridgeRef = useRef(null);
    if (!bridgeRef.current) {
      bridgeRef.current = {
        getRadio: () => rtRef.current.radio,
        commitSelection: (sel, userInit) => commitSelection(sel, userInit),
        cancelPending: () => clearArm(),
        sync: () => {
          const rt = rtRef.current;
          const sel = readControlSelected(getChoiceControl(host, slotRef.current));
          if (sel === rt.selected && !rt.armed) return;
          snapQuiet(sel);
        },
        click: () => {
          const ctrl = getChoiceControl(host, slotRef.current);
          if (!ctrl || isControlDisabled(ctrl)) return;
          const radio = getChoiceRadio(ctrl);
          if (radio) radio.click();
          else if (typeof ctrl.click === "function") ctrl.click();
        },
        onFrame(dt) {
          const rt = rtRef.current;
          if (fx.calm) {
            rt.s.snap(rt.selected ? 1 : 0);
            clearDotOverride();
            return false;
          }
          const v = rt.s.step(dt);
          writeDot(v);
          if (rt.s.settled(0.001, 0.01)) {
            rt.s.snap();
            clearDotOverride();
            return false;
          }
          return true;
        },
        onReducedMotion() {
          const rt = rtRef.current;
          rt.fxGen += 1;
          clearArm();
          if (rt.s) rt.s.snap(rt.selected ? 1 : 0);
          clearDotOverride();
        },
        onReconnect() {
          bindControl();
        },
        onDisconnect() {
          const rt = rtRef.current;
          rt.fxGen += 1;
          clearArm();
          detachObservers();
        },
      };
    }
    useSakugaHostBridge(host, bridgeRef.current);

    useLayoutEffect(() => {
      const rt = rtRef.current;
      const slot = slotRef.current;
      if (typeof MutationObserver === "function") {
        rt.mo = new MutationObserver(() => reconcileButton());
      }

      const onSlotChange = () => bindControl();
      const onClickCapture = () => {
        const ctrl = getChoiceControl(host, slot);
        if (!ctrl || rt.radio || isControlDisabled(ctrl)) {
          clearArm();
          return;
        }
        disarmSiblings();
        if (readControlSelected(ctrl)) {
          clearArm();
          return;
        }
        armForClick();
      };
      const onClickBubble = () => {
        if (rt.radio || !rt.armed) return;
        const ctrl = getChoiceControl(host, slot);
        if (!ctrl || isControlDisabled(ctrl)) {
          clearArm();
          return;
        }
        if (readControlSelected(ctrl)) {
          reconcileButton();
        }
      };
      const onChangeCapture = (e) => {
        const ctrl = getChoiceControl(host, slot);
        const radio = rt.radio;
        if (!radio || e.target !== radio || isControlDisabled(ctrl)) return;
        const nowChecked = Boolean(radio.checked);
        if (nowChecked && !rt.selected) {
          commitSelection(true, true);
          animateRadioSiblings();
        } else if (!nowChecked && rt.selected) {
          commitSelection(false, false);
        }
      };

      bindControl();
      slot?.addEventListener?.("slotchange", onSlotChange);
      host.addEventListener("click", onClickCapture, true);
      host.addEventListener("click", onClickBubble, false);
      host.addEventListener("change", onChangeCapture, true);

      return () => {
        slot?.removeEventListener?.("slotchange", onSlotChange);
        host.removeEventListener("click", onClickCapture, true);
        host.removeEventListener("click", onClickBubble, false);
        host.removeEventListener("change", onChangeCapture, true);
        rt.fxGen += 1;
        clearArm();
        detachObservers();
        rt.mo = null;
      };
    }, [host]);

    useLayoutEffect(() => {
      const rt = rtRef.current;
      const ctrl = getChoiceControl(host, slotRef.current);
      if (rt.radio) rt.radio.disabled = host.disabled;
      else if (ctrl && "disabled" in ctrl) ctrl.disabled = host.disabled;
      if (host.disabled) clearArm();
    }, [host, version]);

    return (
      <div className="cr-row" part="row">
        <span className="dot" part="dot" aria-hidden="true" ref={dotRef} />
        <slot ref={slotRef} />
      </div>
    );
  }

  return defineReactSakugaControl(fx, "sakuga-choice-row", {
    observedAttributes: ["disabled"],
    css: CHOICE_ROW_CSS,
    Component: SakugaChoiceRowShadow,
    initState() {
      return { selected: false };
    },
    extendPrototype(proto) {
      Object.defineProperties(proto, {
        disabled: {
          get() {
            return this.hasAttribute("disabled");
          },
          set(v) {
            this.toggleAttribute("disabled", Boolean(v));
          },
        },
        selected: {
          get() {
            return Boolean(this._state?.selected);
          },
        },
      });

      proto.cancelPending = function cancelPending() {
        this._bridge?.cancelPending?.();
      };

      proto.sync = function sync() {
        if (!this.ready) return;
        this._bridge?.sync?.();
      };

      proto.click = function click() {
        if (this._bridge?.click) {
          this._bridge.click();
          return;
        }
        const ctrl = getChoiceControl(this, this.root?.querySelector("slot"));
        if (!ctrl || this.disabled) return;
        const radio = getChoiceRadio(ctrl);
        if (radio) radio.click();
        else if (typeof ctrl.click === "function") ctrl.click();
      };
    },
  });
}
