import React, { useEffect, useLayoutEffect, useSyncExternalStore } from "react";
import { TranslationCompareView, TranslationMessageView } from "./components/TranslationView.jsx";
import { createTranslationController } from "./translationController.js";

export function useTranslationSnapshot(store) {
  return useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
}

function createTranslationFeatureComponent(controller) {
  return function TranslationFeatureView({ host = null, embedded = false }) {
    useTranslationSnapshot(controller.store);

    useLayoutEffect(() => {
      if (!embedded) return undefined;
      return controller.registerComponentMount(host);
    }, [embedded, host]);

    useEffect(() => () => {
      controller.stopPreview();
    }, []);

    const { kind, messageProps, compareProps } = controller.getRenderProps();

    if (kind === "message" && messageProps) {
      return <TranslationMessageView {...messageProps} />;
    }
    if (kind === "compare" && compareProps) {
      return <TranslationCompareView {...compareProps} />;
    }
    return null;
  };
}

export function createTranslationFeature(services = {}) {
  let FeatureComponent = null;
  const controller = createTranslationController(
    services,
    (host) => React.createElement(FeatureComponent, { host, embedded: false }),
  );
  FeatureComponent = createTranslationFeatureComponent(controller);

  function EmbeddedTranslationComponent(props) {
    return React.createElement(FeatureComponent, { ...props, embedded: true });
  }

  return {
    sync: controller.sync,
    refreshLocale: controller.refreshLocale,
    stopPreview: controller.stopPreview,
    getState: controller.getState,
    dispose: controller.dispose,
    Component: EmbeddedTranslationComponent,
    store: controller.store,
  };
}
