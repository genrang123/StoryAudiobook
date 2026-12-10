import React, { useLayoutEffect } from "react";
import { createRoot } from "react-dom/client";
import {
  cancelPostFlushTask,
  runOrDeferShadowCommit,
  runSyncCommit,
} from "../react/syncCommit.js";

export function safeFlushSync(fn) {
  return runSyncCommit(fn, { allowFlush: true });
}

/**
 * Shared React hook connecting a React-rendered Shadow DOM control to its custom-element
 * host bridge (frame stepping, reduced-motion snap, reconnect/disconnect lifecycle).
 */
export function useSakugaHostBridge(host, bridge) {
  useLayoutEffect(() => {
    if (!host) return undefined;
    host._bridge = bridge;
    return () => {
      if (host._bridge === bridge) {
        host._bridge = null;
      }
    };
  }, [host, bridge]);
}

/**
 * Shared factory creating a Custom Element subclass of `fx.Base` whose Shadow DOM markup
 * and DOM lifecycle/effects are authored and rendered via React 19, while retaining
 * `SakugaFX`'s native canvas overlay, sleep-when-settled RAF clock, top-layer <dialog>
 * hosting, and FormAssociated internals.
 */
export function createReactSakugaElementClass(fx, spec) {
  const BaseClass = fx.Base;
  const hasStaticCss = typeof spec.css === "string" && spec.css.trim().length > 0;

  class ReactSakugaElement extends BaseClass {
    static delegates = Boolean(spec.delegates);
    static formAssociated = Boolean(spec.formAssociated);
    static fromChildren = Boolean(spec.fromChildren);
    static observedAttributes = Array.isArray(spec.observedAttributes)
      ? spec.observedAttributes.slice()
      : [];

    constructor() {
      super();
      this._reactHost = null;
      this._reactRoot = null;
      this._renderVersion = 0;
      this._disconnectToken = 0;
      this._unmounted = false;
      this._bridge = null;
      this._state = typeof spec.initState === "function" ? spec.initState(this) : {};
      this._flushShadowRender = () => {
        if (this._unmounted || !this._reactRoot) return;
        const Component = spec.Component;
        this._reactRoot.render(
          React.createElement(Component, { host: this, version: this._renderVersion })
        );
      };
    }

    render() {
      return '<div class="sk-react-host"></div>';
    }

    setup() {
      // Keep React-rendered first-party elements distinct from unmodified vendor components
      // so Base.click() and vendor spring auto-snapping do not hijack our explicit React hooks.
      this._isVendorComponent = false;
      // Hydration may set form properties before customElements.define upgrades the host.
      // Replay those values through their accessors so later user input is observable.
      for (const name of ["value", "checked", "disabled", "indeterminate"]) {
        if (Object.hasOwn(this, name) && typeof Object.getOwnPropertyDescriptor(ReactSakugaElement.prototype, name)?.set === "function") {
          const value = this[name];
          delete this[name];
          this[name] = value;
        }
      }
      this._reactHost = this.root ? this.root.querySelector(".sk-react-host") : null;
      if (this._reactHost && !hasStaticCss && this._reactHost.style) {
        this._reactHost.style.display = "contents";
      }
      if (typeof spec.beforeSetup === "function") {
        spec.beforeSetup(this);
      }
      this._mountReact();
      if (typeof spec.afterSetup === "function") {
        spec.afterSetup(this);
      }
    }

    _mountReact() {
      if (!this._reactHost) return;
      if (!this._reactRoot) {
        this._reactRoot = createRoot(this._reactHost);
      }
      this._unmounted = false;
      this._renderVersion += 1;
      runOrDeferShadowCommit(this._flushShadowRender, { sync: true });
    }

    _requestRender(sync = true) {
      if (!this._reactRoot || this._unmounted) return;
      this._renderVersion += 1;
      runOrDeferShadowCommit(this._flushShadowRender, { sync: Boolean(sync) });
    }

    attributeChangedCallback(name, oldVal, newVal) {
      if (typeof spec.onAttributeChanged === "function") {
        spec.onAttributeChanged(this, name, oldVal, newVal);
      }
      if (this.ready && this._reactRoot) {
        this._requestRender(true);
      }
    }

    formResetCallback() {
      if (typeof spec.onFormReset === "function") {
        spec.onFormReset(this);
      }
    }

    formDisabledCallback(disabled) {
      if (typeof spec.onFormDisabled === "function") {
        spec.onFormDisabled(this, Boolean(disabled));
      }
    }

    formStateRestoreCallback(state, mode) {
      if (typeof spec.onFormStateRestore === "function") {
        spec.onFormStateRestore(this, state, mode);
      }
    }

    onReconnect() {
      this._disconnectToken += 1;
      if (this._unmounted || !this._reactRoot) {
        this._mountReact();
      } else {
        if (typeof spec.onReconnect === "function") {
          spec.onReconnect(this);
        }
        if (this._bridge && typeof this._bridge.onReconnect === "function") {
          this._bridge.onReconnect();
        }
      }
    }

    disconnectedCallback() {
      if (typeof spec.onDisconnect === "function") {
        spec.onDisconnect(this);
      }
      if (this._bridge && typeof this._bridge.onDisconnect === "function") {
        this._bridge.onDisconnect();
      }
      super.disconnectedCallback();
      const token = ++this._disconnectToken;
      queueMicrotask(() => {
        if (this._disconnectToken !== token || this.isConnected || !this._reactRoot) {
          return;
        }
        cancelPostFlushTask(this._flushShadowRender);
        const root = this._reactRoot;
        this._reactRoot = null;
        this._unmounted = true;
        runSyncCommit(() => {
          root.unmount();
        });
      });
    }

    frame(dt) {
      if (this._bridge && typeof this._bridge.onFrame === "function") {
        return this._bridge.onFrame(dt);
      }
      if (typeof spec.onFrame === "function") {
        return spec.onFrame(this, dt);
      }
      return false;
    }

    onReducedMotion() {
      if (this._bridge && typeof this._bridge.onReducedMotion === "function") {
        this._bridge.onReducedMotion();
      }
      if (typeof spec.onReducedMotion === "function") {
        spec.onReducedMotion(this);
      }
      super.onReducedMotion();
    }
  }

  if (hasStaticCss) {
    ReactSakugaElement.css = `.sk-react-host{display:contents}\n${spec.css}`;
  }

  if (typeof spec.extendPrototype === "function") {
    spec.extendPrototype(ReactSakugaElement.prototype);
  }

  return ReactSakugaElement;
}

/**
 * Helper to define a React-backed Sakuga custom element (and optional non-shadowing fallback tag).
 */
export function defineReactSakugaControl(fx, tag, spec, fallbackTag = null) {
  if (!fx || typeof fx.define !== "function" || typeof fx.Base !== "function") {
    return null;
  }
  const ElementClass = createReactSakugaElementClass(fx, spec);
  fx.define(tag, ElementClass);
  if (fallbackTag) {
    class FallbackElementClass extends ElementClass {}
    fx.define(fallbackTag, FallbackElementClass);
  }
  return ElementClass;
}
