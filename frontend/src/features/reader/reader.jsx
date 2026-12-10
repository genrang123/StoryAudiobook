import React, { useEffect, useLayoutEffect, useRef, useSyncExternalStore } from "react";
import { ReaderBlockerBar, ReaderCardsWindow, ReaderEmptyState } from "./components/ReaderView.jsx";
import { AvatarSvg, avatars, createAvatarSvg, initialsFor } from "./avatars.js";
import { createReaderController } from "./readerController.js";

export { AvatarSvg, avatars, createAvatarSvg, initialsFor };

export function useReaderSnapshot(store) {
  return useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot);
}

function createSlotComponents(controller) {
  function ReaderBlockerSlot() {
    useReaderSnapshot(controller.store);
    const { blockerProps } = controller.getRenderProps();
    if (!blockerProps) return null;
    return <ReaderBlockerBar {...blockerProps} />;
  }

  function ReaderEmptySlot() {
    useReaderSnapshot(controller.store);
    const { emptyProps } = controller.getRenderProps();
    if (!emptyProps) return null;
    return <ReaderEmptyState {...emptyProps} />;
  }

  function ReaderCardsSlot() {
    useReaderSnapshot(controller.store);
    const { pages, labels, handlers } = controller.getRenderProps();
    if (!pages || pages.length === 0) return null;
    return <ReaderCardsWindow pages={pages} labels={labels} handlers={handlers} />;
  }

  return {
    ReaderBlockerSlot,
    ReaderEmptySlot,
    ReaderCardsSlot,
  };
}

function createReaderFeatureComponent(controller) {
  return function ReaderFeatureView({ scrollRef = null }) {
    useReaderSnapshot(controller.store);
    const blockerRef = useRef(null);
    const emptyRef = useRef(null);
    const spacerTopRef = useRef(null);
    const cardsHostRef = useRef(null);
    const spacerBottomRef = useRef(null);

    useLayoutEffect(() => {
      const cardsEl = cardsHostRef.current;
      const resolvedScroll = (scrollRef && scrollRef.current)
        || (cardsEl && typeof cardsEl.closest === "function" ? cardsEl.closest("#reader-scroll") : null)
        || (typeof document !== "undefined" ? document.getElementById("reader-scroll") : null);

      return controller.registerComponentMount({
        scroll: resolvedScroll,
        blockerBar: blockerRef.current,
        emptyBox: emptyRef.current,
        spacerTop: spacerTopRef.current,
        cardsHost: cardsHostRef.current,
        spacerBottom: spacerBottomRef.current,
      });
    }, [scrollRef]);

    useEffect(() => () => {
      controller.stopPreview();
    }, []);

    const { blockerProps, emptyProps, pages, labels, handlers } = controller.getRenderProps();

    return (
      <>
        <div
          id="reader-blocker-bar"
          ref={blockerRef}
          className="reader-blocker-bar"
          hidden={!blockerProps}
        >
          {blockerProps ? <ReaderBlockerBar {...blockerProps} /> : null}
        </div>
        <div
          id="reader-empty"
          ref={emptyRef}
          className="reader-empty"
          hidden={!emptyProps}
        >
          {emptyProps ? <ReaderEmptyState {...emptyProps} /> : null}
        </div>
        <div
          id="reader-spacer-top"
          ref={spacerTopRef}
          className="reader-spacer"
          aria-hidden="true"
        />
        <div
          id="reader-cards"
          ref={cardsHostRef}
          className="reader-cards"
        >
          {pages.length > 0 ? (
            <ReaderCardsWindow pages={pages} labels={labels} handlers={handlers} />
          ) : null}
        </div>
        <div
          id="reader-spacer-bottom"
          ref={spacerBottomRef}
          className="reader-spacer"
          aria-hidden="true"
        />
      </>
    );
  };
}

export function createReaderFeature(services = {}) {
  let slots = null;
  const controller = createReaderController(services, {
    renderBlockerSlot: () => React.createElement(slots.ReaderBlockerSlot),
    renderEmptySlot: () => React.createElement(slots.ReaderEmptySlot),
    renderCardsSlot: () => React.createElement(slots.ReaderCardsSlot),
  });
  slots = createSlotComponents(controller);
  const Component = createReaderFeatureComponent(controller);

  return {
    init: controller.init,
    loadChapter: controller.loadChapter,
    renderEmptyLibrary: controller.renderEmptyLibrary,
    setTimelineMeta: controller.setTimelineMeta,
    setActiveCue: controller.setActiveCue,
    jumpToOrdinal: controller.jumpToOrdinal,
    refreshLocale: controller.refreshLocale,
    stopPreview: controller.stopPreview,
    getState: controller.getState,
    dispose: controller.dispose,
    Component,
    Slots: slots,
    store: controller.store,
    avatars,
    createAvatarSvg,
    initialsFor,
  };
}
