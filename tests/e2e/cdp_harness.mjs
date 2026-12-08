// Shared Node 22+ Chromium/Edge CDP session helper for StoryAudiobook web E2E tests.
// Uses --remote-debugging-port=0 + DevToolsActivePort and strictly cleans up temp profiles.

import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function sanitizeFilePart(name) {
  return String(name || "capture").replace(/[^a-zA-Z0-9._-]+/g, "_").slice(0, 80);
}

async function waitForDevToolsPort(profileDir, chromeProc, timeoutMs = 15000) {
  const portFile = join(profileDir, "DevToolsActivePort");
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (chromeProc.exitCode !== null) {
      throw new Error(`Headless browser exited prematurely with code ${chromeProc.exitCode}`);
    }
    try {
      const contents = readFileSync(portFile, "utf8");
      const port = Number(/^(\d+)\r?\n/.exec(contents)?.[1]);
      if (Number.isInteger(port) && port > 0 && port <= 65535) {
        return port;
      }
    } catch (error) {
      // Chromium may still be creating the file or holding its Windows write lock.
      if (error.code !== "ENOENT" && error.code !== "EBUSY") {
        throw error;
      }
    }
    await sleep(50);
  }
  throw new Error(`Timed out waiting for DevToolsActivePort in ${profileDir}`);
}

async function waitForPageTarget(port, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/list`);
      if (res.ok) {
        const list = await res.json();
        const target = Array.isArray(list)
          ? list.find((item) => item && item.type === "page" && item.webSocketDebuggerUrl)
          : null;
        if (target) {
          return target;
        }
      }
    } catch {
      // Browser DevTools HTTP endpoint may still be starting up.
    }
    await sleep(75);
  }
  throw new Error(`Timed out waiting for page target on CDP port ${port}`);
}

/**
 * Launch an isolated headless Chrome/Edge browser via CDP and invoke `fn(session)`.
 * Always closes WebSocket, terminates the browser process, and deletes the temp profile.
 */
export async function withBrowserSession(options, fn) {
  const {
    chromeBin,
    viewport = { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false },
    reducedMotion = false,
    artifactDir = "",
    sessionLabel = "session",
  } = options;

  if (!chromeBin) {
    throw new Error("chromeBin is required for CDP browser session");
  }
  if (typeof WebSocket !== "function") {
    throw new Error("Node 22+ native WebSocket is required");
  }

  const profileDir = mkdtempSync(join(tmpdir(), "story-e2e-profile-"));
  const chrome = spawn(
    chromeBin,
    [
      "--headless=new",
      "--remote-debugging-port=0",
      `--user-data-dir=${profileDir}`,
      "--no-first-run",
      "--no-default-browser-check",
      "--disable-background-timer-throttling",
      "--disable-renderer-backgrounding",
      "--autoplay-policy=no-user-gesture-required",
      "--mute-audio",
      "about:blank",
    ],
    { stdio: "ignore" },
  );

  let ws = null;
  const errors = [];
  const savedScreenshots = [];

  try {
    const port = await waitForDevToolsPort(profileDir, chrome);
    const target = await waitForPageTarget(port);

    ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      ws.addEventListener("open", resolve, { once: true });
      ws.addEventListener("error", (err) => reject(new Error(`CDP WebSocket error: ${err.message || err}`)), {
        once: true,
      });
    });

    let msgId = 0;
    const pending = new Map();

    ws.addEventListener("message", (evt) => {
      const msg = JSON.parse(String(evt.data));
      if (msg.id && pending.has(msg.id)) {
        const { resolve, reject } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) {
          reject(new Error(`CDP ${msg.error.code || ""} ${msg.error.message || "error"}`.trim()));
        } else {
          resolve(msg.result);
        }
        return;
      }

      if (msg.method === "Runtime.exceptionThrown") {
        errors.push("EXCEPTION: " + JSON.stringify(msg.params.exceptionDetails));
      } else if (msg.method === "Log.entryAdded") {
        const entry = msg.params.entry || {};
        const url = entry.url || "";
        if (url.endsWith("/favicon.ico") && /404/.test(entry.text || "")) {
          return;
        }
        if (entry.level === "error" || /Content Security Policy/i.test(entry.text || "")) {
          errors.push(`LOG[${entry.level}]: ${entry.text} (${url})`);
        }
      } else if (msg.method === "Runtime.consoleAPICalled" && msg.params.type === "error") {
        errors.push("CONSOLE_ERROR: " + JSON.stringify(msg.params.args));
      }
    });

    const send = (method, params = {}) =>
      new Promise((resolve, reject) => {
        const id = ++msgId;
        pending.set(id, { resolve, reject });
        ws.send(JSON.stringify({ id, method, params }));
      });

    const evalJs = async (expression) => {
      const out = await send("Runtime.evaluate", {
        expression,
        awaitPromise: true,
        returnByValue: true,
      });
      if (out.exceptionDetails) {
        throw new Error("Eval exception: " + JSON.stringify(out.exceptionDetails));
      }
      return out.result ? out.result.value : undefined;
    };

    const waitFor = async (expression, { timeoutMs = 10000, intervalMs = 50, label = "condition" } = {}) => {
      const deadline = Date.now() + timeoutMs;
      let lastValue;
      while (Date.now() < deadline) {
        lastValue = await evalJs(expression);
        if (lastValue) {
          return lastValue;
        }
        await sleep(intervalMs);
      }
      throw new Error(`Timed out after ${timeoutMs}ms waiting for ${label} (lastValue=${JSON.stringify(lastValue)})`);
    };

    const setViewport = async ({ width, height, deviceScaleFactor = 1, mobile = false }) => {
      await send("Emulation.setDeviceMetricsOverride", {
        width,
        height,
        deviceScaleFactor,
        mobile,
      });
    };

    const setReducedMotion = async (enabled) => {
      await send("Emulation.setEmulatedMedia", {
        features: [{ name: "prefers-reduced-motion", value: enabled ? "reduce" : "no-preference" }],
      });
    };

    const navigate = async (url) => {
      await send("Page.navigate", { url });
    };

    const reload = async () => {
      const marker = `__e2e_prev_${Date.now()}_${Math.random()}`;
      await evalJs(`window[${JSON.stringify(marker)}] = true`);
      await send("Page.reload", { ignoreCache: false });
      await waitFor(`window[${JSON.stringify(marker)}] === undefined && document.readyState === "complete"`, {
        timeoutMs: 10000,
        label: "page reload complete",
      });
    };

    const setFileInput = async (selector, files) => {
      const doc = await send("DOM.getDocument", { depth: -1 });
      const node = await send("DOM.querySelector", {
        nodeId: doc.root.nodeId,
        selector,
      });
      if (!node || !node.nodeId) {
        throw new Error(`File input selector not found: ${selector}`);
      }
      await send("DOM.setFileInputFiles", {
        nodeId: node.nodeId,
        files,
      });
    };

    const captureScreenshot = async (name) => {
      if (!artifactDir) {
        return null;
      }
      mkdirSync(artifactDir, { recursive: true });
      const filePath = join(artifactDir, `${sanitizeFilePart(sessionLabel)}-${sanitizeFilePart(name)}.png`);
      const res = await send("Page.captureScreenshot", { format: "png" });
      if (res && res.data) {
        writeFileSync(filePath, Buffer.from(res.data, "base64"));
        savedScreenshots.push(filePath);
        return filePath;
      }
      return null;
    };

    const assertNoErrors = (context = sessionLabel) => {
      if (errors.length > 0) {
        throw new Error(`Unexpected console/CSP/runtime errors (${context}): ${errors.join(" | ")}`);
      }
    };

    await send("Page.enable");
    await send("Runtime.enable");
    await send("Log.enable");
    await send("DOM.enable");
    await setViewport(viewport);
    await setReducedMotion(reducedMotion);

    const session = {
      send,
      evalJs,
      waitFor,
      setViewport,
      setReducedMotion,
      navigate,
      reload,
      setFileInput,
      captureScreenshot,
      assertNoErrors,
      getErrors: () => errors.slice(),
      getSavedScreenshots: () => savedScreenshots.slice(),
    };

    try {
      return await fn(session);
    } catch (err) {
      if (artifactDir) {
        try {
          const path = await captureScreenshot("failure");
          if (path && err && typeof err.message === "string") {
            err.message += ` (failure screenshot: ${path})`;
          }
        } catch {
          // Best-effort failure screenshot only.
        }
      }
      throw err;
    }
  } finally {
    try {
      if (ws) {
        ws.close();
      }
    } catch {
      // Ignore close errors.
    }
    try {
      if (chrome.exitCode === null) {
        chrome.kill();
      }
    } catch {
      // Ignore kill errors.
    }
    // Wait briefly for Windows to release profile file locks before cleanup.
    for (let i = 0; i < 15; i++) {
      if (chrome.exitCode !== null) {
        break;
      }
      await sleep(50);
    }
    for (let i = 0; i < 5; i++) {
      try {
        rmSync(profileDir, { recursive: true, force: true });
        break;
      } catch {
        await sleep(100);
      }
    }
  }
}
