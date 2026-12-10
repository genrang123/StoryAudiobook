import { flushSync } from "react-dom";

const MAX_POST_FLUSH_PASSES = 16;

const scheduleMicrotask =
  typeof queueMicrotask === "function"
    ? queueMicrotask
    : (fn) => Promise.resolve().then(fn);

let flushDepth = 0;
const activeLifecycleTokens = new Set();
const postFlushTasks = new Set();

function canUseDomFlushSync() {
  return (
    typeof flushSync === "function" &&
    typeof window !== "undefined" &&
    typeof document !== "undefined"
  );
}

/**
 * Returns true while an app-initiated synchronous React commit or a marked
 * React lifecycle phase (layout/passive effects) is executing.
 */
export function isReactCommitActive() {
  return flushDepth > 0 || activeLifecycleTokens.size > 0;
}

/**
 * Returns true while an outer `runSyncCommit` frame is currently on the stack.
 */
export function isSyncFlushActive() {
  return flushDepth > 0;
}

/**
 * Mark an active React lifecycle phase, with a microtask cleanup fallback in
 * case an exception aborts the matching exit call.
 */
export function enterReactLifecycle() {
  const token = {};
  activeLifecycleTokens.add(token);
  scheduleMicrotask(() => {
    activeLifecycleTokens.delete(token);
  });
  return token;
}

export function exitReactLifecycle(token) {
  if (token) {
    activeLifecycleTokens.delete(token);
  }
}

/**
 * Run `fn` inside a marked React lifecycle phase so nested synchronous commit
 * requests do not invoke `flushSync` during an active effect or callback.
 */
export function runInReactLifecycle(fn) {
  if (typeof fn !== "function") return undefined;
  const token = enterReactLifecycle();
  try {
    return fn();
  } finally {
    exitReactLifecycle(token);
  }
}

/**
 * Cancel a previously queued post-flush task (for example, when a custom
 * element disconnects before the outer synchronous commit exits).
 */
export function cancelPostFlushTask(task) {
  if (typeof task === "function") {
    postFlushTasks.delete(task);
  }
}

function drainPostFlushTasks() {
  let passes = 0;
  while (postFlushTasks.size > 0 && passes < MAX_POST_FLUSH_PASSES) {
    passes += 1;
    const batch = Array.from(postFlushTasks);
    postFlushTasks.clear();

    if (isReactCommitActive() || !canUseDomFlushSync()) {
      for (const task of batch) {
        task();
      }
      break;
    }

    flushDepth += 1;
    try {
      flushSync(() => {
        for (const task of batch) {
          task();
        }
      });
    } finally {
      flushDepth = Math.max(0, flushDepth - 1);
    }
  }

  if (postFlushTasks.size > 0) {
    const remaining = Array.from(postFlushTasks);
    postFlushTasks.clear();
    for (const task of remaining) {
      task();
    }
  }
}

/**
 * Reentrancy-safe synchronous React commit helper shared across all React roots,
 * external stores, i18n locale commits, and React-backed custom elements.
 *
 * - Outside any active React commit/lifecycle: executes `fn` inside `flushSync`,
 *   keeping the outer commit marked across render/mutation/layout phases and
 *   synchronously draining any queued nested shadow-root renders right after
 *   the outer `flushSync` exits.
 * - Inside an active React commit/lifecycle (or when `allowFlush` is false / SSR):
 *   invokes `fn` once directly without nesting `flushSync`.
 */
export function runSyncCommit(fn, { allowFlush = true } = {}) {
  if (typeof fn !== "function") return undefined;

  const canFlush = allowFlush && !isReactCommitActive() && canUseDomFlushSync();
  if (!canFlush) {
    return fn();
  }

  flushDepth += 1;
  let result;
  let threw = false;
  try {
    flushSync(() => {
      result = fn();
    });
  } catch (err) {
    threw = true;
    throw err;
  } finally {
    flushDepth = Math.max(0, flushDepth - 1);
    if (flushDepth === 0 && postFlushTasks.size > 0) {
      if (threw) {
        const remaining = Array.from(postFlushTasks);
        postFlushTasks.clear();
        for (const task of remaining) {
          try {
            task();
          } catch (_ignored) {
            // Never mask the original outer exception.
          }
        }
      } else {
        drainPostFlushTasks();
      }
    }
  }
  return result;
}

/**
 * Commit a custom-element Shadow DOM React render:
 * - Standalone (outside any active React commit/lifecycle): runs synchronously via `runSyncCommit`.
 * - Inside an outer `runSyncCommit`: coalesces by `task` identity and flushes synchronously
 *   right after the outer `flushSync` exits (zero nested `flushSync`, synchronous caller view).
 * - Inside a marked non-flush lifecycle phase (e.g. passive `useEffect`): invokes `task()`
 *   normally without `flushSync`.
 */
export function runOrDeferShadowCommit(task, { sync = true } = {}) {
  if (typeof task !== "function") return;
  if (!sync) {
    postFlushTasks.delete(task);
    task();
    return;
  }
  if (flushDepth > 0) {
    postFlushTasks.add(task);
    return;
  }
  if (activeLifecycleTokens.size > 0) {
    postFlushTasks.delete(task);
    task();
    return;
  }
  postFlushTasks.delete(task);
  runSyncCommit(task, { allowFlush: true });
}
