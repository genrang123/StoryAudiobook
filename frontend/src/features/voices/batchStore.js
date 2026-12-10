import { createExternalStore } from "./featureStore.js";

function createInitialSnapshot() {
  return {
    open: false,
    sessionSeq: 0,
    rows: [],
    busy: false,
    progress: { current: 0, total: 0, activeName: "" },
    banner: null,
    dirSupported: true,
    localeTick: 0,
  };
}

export function createBatchStore() {
  const runtime = {
    host: null,
    initialized: false,
    dialogEl: null,
    ownedSubtreeId: null,
    viewRefs: null,
    originCtx: { origin: "settings" },
    focusedVoiceSelectOnClose: false,
    disposed: false,
  };

  return createExternalStore(createInitialSnapshot, runtime);
}
