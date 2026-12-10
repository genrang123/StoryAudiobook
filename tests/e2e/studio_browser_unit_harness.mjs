// Shared real-Chromium CDP runner for Studio frontend unit/integration tests.
// Serves local /assets/*, a clean HTML harness shell, and an in-memory esbuild
// dev-only React fixture ES module (/__fixture/studio-fixture.mjs) over loopback HTTP
// so actual production React 19 modules/factories run in a real browser DOM with zero
// test backdoors in production and zero copied controller code.

import { createServer } from "node:http";
import { existsSync, readFileSync, statSync } from "node:fs";
import { extname, join, resolve, sep } from "node:path";
import { withBrowserSession } from "./cdp_harness.mjs";
import { buildStudioFixtureModule } from "./studio_fixture_builder.mjs";

const MIME_BY_EXT = {
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".html": "text/html; charset=utf-8",
  ".svg": "image/svg+xml",
  ".json": "application/json; charset=utf-8",
  ".woff2": "font/woff2",
  ".woff": "font/woff",
  ".png": "image/png",
  ".mp3": "audio/mpeg",
};

function extractIndexShell(assetsDir, includeStylesheets) {
  const indexPath = join(assetsDir, "index.html");
  const raw = readFileSync(indexPath, "utf8");
  const bodyMatch = raw.match(/<body\b[^>]*>([\s\S]*?)<\/body>/i);
  if (!bodyMatch) {
    throw new Error(`Could not locate <body> in ${indexPath}`);
  }
  const cleanBody = bodyMatch[1].replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, "");

  let styleLinks = "";
  if (includeStylesheets) {
    const headMatch = raw.match(/<head\b[^>]*>([\s\S]*?)<\/head>/i);
    if (headMatch) {
      const links = headMatch[1].match(/<link\b[^>]*rel=["']stylesheet["'][^>]*>/gi) || [];
      styleLinks = links.join("\n  ");
    }
  }
  return { cleanBody, styleLinks };
}

function buildHarnessHtml(assetsDir, testCase) {
  const csrfToken = testCase.csrfToken || "test-csrf-token";
  let bodyContent = "";
  let headExtra = "";
  if (testCase.bodyMode === "index") {
    const { cleanBody, styleLinks } = extractIndexShell(assetsDir, Boolean(testCase.includeStylesheets));
    bodyContent = cleanBody;
    headExtra = styleLinks;
  } else {
    bodyContent = String(testCase.bodyHtml || "");
  }
  return [
    "<!doctype html>",
    '<html lang="vi">',
    "<head>",
    '  <meta charset="utf-8">',
    '  <meta name="viewport" content="width=device-width, initial-scale=1">',
    `  <meta name="csrf-token" content="${csrfToken}">`,
    "  <title>StoryAudiobook Studio Browser Unit Harness</title>",
    headExtra ? `  ${headExtra}` : "",
    "</head>",
    "<body>",
    bodyContent,
    "</body>",
    "</html>",
  ].join("\n");
}

async function prepareFixtureModules(cases) {
  const modulesByPath = new Map();
  let defaultCompiled = null;

  for (let idx = 0; idx < cases.length; idx += 1) {
    const testCase = cases[idx];
    const wantsFixture = testCase.loadProductionBundle !== true && testCase.loadFixture !== false;
    if (!wantsFixture) continue;

    if (testCase.fixtureEntry) {
      const code = await buildStudioFixtureModule({ entryPoint: testCase.fixtureEntry });
      modulesByPath.set(`/__fixture/custom-${idx}.mjs`, code);
    } else {
      if (defaultCompiled === null) {
        defaultCompiled = await buildStudioFixtureModule();
      }
      modulesByPath.set("/__fixture/studio-fixture.mjs", defaultCompiled);
    }
  }

  return modulesByPath;
}

function startAssetServer(assetsDir, cases, fixtureModules) {
  const resolvedAssetsRoot = resolve(assetsDir);
  const server = createServer((req, res) => {
    try {
      const reqUrl = new URL(req.url || "/", "http://127.0.0.1");
      if (reqUrl.pathname === "/favicon.ico") {
        res.writeHead(204);
        res.end();
        return;
      }
      if (reqUrl.pathname === "/harness") {
        const idx = Number(reqUrl.searchParams.get("case") || "0");
        const testCase = cases[idx] || cases[0];
        const html = buildHarnessHtml(resolvedAssetsRoot, testCase);
        res.writeHead(200, { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" });
        res.end(html);
        return;
      }
      if (fixtureModules.has(reqUrl.pathname)) {
        res.writeHead(200, {
          "Content-Type": "text/javascript; charset=utf-8",
          "Cache-Control": "no-store",
        });
        res.end(fixtureModules.get(reqUrl.pathname));
        return;
      }
      if (reqUrl.pathname.startsWith("/assets/")) {
        const rel = decodeURIComponent(reqUrl.pathname.slice("/assets/".length));
        const target = resolve(resolvedAssetsRoot, rel);
        if (target !== resolvedAssetsRoot && !target.startsWith(resolvedAssetsRoot + sep)) {
          res.writeHead(403);
          res.end("Forbidden");
          return;
        }
        if (!existsSync(target) || !statSync(target).isFile()) {
          res.writeHead(404);
          res.end(`Not found: ${rel}`);
          return;
        }
        const mime = MIME_BY_EXT[extname(target).toLowerCase()] || "application/octet-stream";
        res.writeHead(200, { "Content-Type": mime, "Cache-Control": "no-store" });
        res.end(readFileSync(target));
        return;
      }
      res.writeHead(404);
      res.end("Not found");
    } catch (err) {
      res.writeHead(500);
      res.end(String(err && err.stack ? err.stack : err));
    }
  });

  return new Promise((resolveServer, rejectServer) => {
    server.once("error", rejectServer);
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolveServer({
        server,
        baseUrl: `http://127.0.0.1:${addr.port}`,
      });
    });
  });
}

const IN_PAGE_BOOTSTRAP = `(() => {
  const origSetTimeout = window.setTimeout.bind(window);
  const origClearTimeout = window.clearTimeout.bind(window);
  const origRaf = window.requestAnimationFrame.bind(window);

  function deepEqual(a, b) {
    if (Object.is(a, b)) return true;
    if (typeof a !== typeof b || a === null || b === null) return false;
    if (typeof a !== "object") return false;
    if (Array.isArray(a) !== Array.isArray(b)) return false;
    if (Array.isArray(a)) {
      if (a.length !== b.length) return false;
      for (let i = 0; i < a.length; i += 1) {
        if (!deepEqual(a[i], b[i])) return false;
      }
      return true;
    }
    const keysA = Object.keys(a);
    const keysB = Object.keys(b);
    if (keysA.length !== keysB.length) return false;
    for (const k of keysA) {
      if (!Object.prototype.hasOwnProperty.call(b, k)) return false;
      if (!deepEqual(a[k], b[k])) return false;
    }
    return true;
  }

  function fmt(v) {
    try { return JSON.stringify(v); } catch { return String(v); }
  }

  const assert = {
    ok(cond, msg) {
      if (!cond) throw new Error(msg || "Assertion failed: expected truthy value, got " + fmt(cond));
    },
    strictEqual(actual, expected, msg) {
      if (!Object.is(actual, expected) && actual !== expected) {
        throw new Error((msg ? msg + " — " : "") + "Expected " + fmt(expected) + ", got " + fmt(actual));
      }
    },
    notStrictEqual(actual, expected, msg) {
      if (actual === expected) {
        throw new Error((msg ? msg + " — " : "") + "Expected value not strictly equal to " + fmt(expected));
      }
    },
    equal(actual, expected, msg) {
      if (actual !== expected) {
        throw new Error((msg ? msg + " — " : "") + "Expected " + fmt(expected) + ", got " + fmt(actual));
      }
    },
    notEqual(actual, expected, msg) {
      if (actual === expected) {
        throw new Error((msg ? msg + " — " : "") + "Expected value not equal to " + fmt(expected));
      }
    },
    deepStrictEqual(actual, expected, msg) {
      if (!deepEqual(actual, expected)) {
        throw new Error((msg ? msg + " — " : "") + "Expected deep equal " + fmt(expected) + ", got " + fmt(actual));
      }
    },
    match(str, re, msg) {
      if (!re.test(String(str ?? ""))) {
        throw new Error((msg ? msg + " — " : "") + "Expected " + fmt(str) + " to match " + String(re));
      }
    },
    throws(fn, msg) {
      let threw = false;
      try { fn(); } catch (_err) { threw = true; }
      if (!threw) throw new Error(msg || "Expected function to throw");
    },
    async rejects(promiseOrFn, msg) {
      let rejected = false;
      try {
        await (typeof promiseOrFn === "function" ? promiseOrFn() : promiseOrFn);
      } catch (_err) {
        rejected = true;
      }
      if (!rejected) throw new Error(msg || "Expected promise to reject");
    },
  };

  async function flush(ticks = 6) {
    for (let i = 0; i < ticks; i += 1) {
      await Promise.resolve();
      await new Promise((r) => origSetTimeout(r, 0));
    }
    await new Promise((r) => origRaf(() => origSetTimeout(r, 0)));
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = src;
      s.async = false;
      s.onload = () => resolve();
      s.onerror = () => reject(new Error("Failed to load script: " + src));
      document.head.appendChild(s);
    });
  }

  async function loadModule(src) {
    return import(src);
  }

  async function loadFixture(src = "/__fixture/studio-fixture.mjs") {
    const mod = await import(src);
    return window.__studioFixture || mod.fixtureApi || mod.default || mod;
  }

  function deferred() {
    let resolve;
    let reject;
    const promise = new Promise((res, rej) => {
      resolve = res;
      reject = rej;
    });
    return { promise, resolve, reject };
  }

  function jsonResponse(obj, status = 200) {
    return {
      ok: status >= 200 && status < 300,
      status,
      async json() {
        return JSON.parse(JSON.stringify(obj));
      },
    };
  }

  function defineBooleanAttrProp(el, propName, attrName, mutateAttrOnSet) {
    const syncKey = "__sakugaAttrSync_" + propName;
    const desc = Object.getOwnPropertyDescriptor(el, propName);
    if (desc && typeof desc.get === "function" && el[syncKey] === mutateAttrOnSet) return;
    let internalVal = desc && typeof desc.get === "function" ? Boolean(el[propName]) : el.hasAttribute(attrName);
    el[syncKey] = mutateAttrOnSet;
    Object.defineProperty(el, propName, {
      configurable: true,
      get() {
        return mutateAttrOnSet ? el.hasAttribute(attrName) : internalVal;
      },
      set(v) {
        const next = Boolean(v);
        internalVal = next;
        if (mutateAttrOnSet) {
          el.toggleAttribute(attrName, next);
        }
      },
    });
  }

  function hydrateUnregisteredSakugaControls(opts = {}) {
    const setTabIndex = opts.setTabIndex !== false;
    const isUpgraded = (el) => Boolean(window.customElements && window.customElements.get(el.tagName.toLowerCase()));
    for (const el of document.querySelectorAll("sakuga-toggle, sakuga-checkbox")) {
      if (isUpgraded(el)) continue;
      defineBooleanAttrProp(el, "checked", "checked", false);
      defineBooleanAttrProp(el, "disabled", "disabled", setTabIndex);
    }
    for (const el of document.querySelectorAll("sakuga-select, sakuga-slider, sakuga-input")) {
      if (isUpgraded(el)) continue;
      if (typeof el.value !== "string") {
        let initVal = el.getAttribute("value");
        if (initVal === null && el.tagName === "SAKUGA-SELECT") {
          const selOpt = el.querySelector("option[selected]") || el.querySelector("option");
          initVal = selOpt ? (selOpt.getAttribute("value") ?? selOpt.textContent ?? "") : "";
        }
        el.value = initVal ?? "";
      }
      defineBooleanAttrProp(el, "disabled", "disabled", setTabIndex);
      if (setTabIndex && el.tagName === "SAKUGA-INPUT" && el.tabIndex < 0) el.tabIndex = 0;
    }
    for (const el of document.querySelectorAll("sakuga-button")) {
      if (isUpgraded(el)) continue;
      defineBooleanAttrProp(el, "disabled", "disabled", setTabIndex);
      if (setTabIndex && el.tabIndex < 0) el.tabIndex = 0;
    }
    for (const el of document.querySelectorAll("sakuga-tabs")) {
      if (isUpgraded(el)) continue;
      if (typeof el.selected !== "number") el.selected = 0;
      if (typeof el.value !== "string") {
        const firstOpt = el.querySelector("option");
        el.value = firstOpt ? (firstOpt.getAttribute("value") || "") : "";
      }
    }
  }

  function stubAudioElement(audioEl) {
    if (!audioEl || audioEl.__studioAudioStubbed) return audioEl;
    audioEl.__studioAudioStubbed = true;
    const state = {
      src: "",
      volume: 1,
      muted: false,
      paused: true,
      ended: false,
      currentTime: 0,
      duration: 60,
      playbackRate: 1,
      loadCount: 0,
      playCount: 0,
      pauseCount: 0,
    };
    const origSetAttr = audioEl.setAttribute.bind(audioEl);
    const origGetAttr = audioEl.getAttribute.bind(audioEl);
    const origRemAttr = audioEl.removeAttribute.bind(audioEl);
    Object.defineProperties(audioEl, {
      src: {
        configurable: true,
        get() { return state.src; },
        set(v) { state.src = String(v ?? ""); },
      },
      currentSrc: {
        configurable: true,
        get() { return state.src; },
        set(v) { state.src = String(v ?? ""); },
      },
      volume: {
        configurable: true,
        get() { return state.volume; },
        set(v) { state.volume = Number(v); },
      },
      muted: {
        configurable: true,
        get() { return state.muted; },
        set(v) { state.muted = Boolean(v); },
      },
      paused: {
        configurable: true,
        get() { return state.paused; },
        set(v) { state.paused = Boolean(v); },
      },
      ended: {
        configurable: true,
        get() { return state.ended; },
        set(v) { state.ended = Boolean(v); },
      },
      currentTime: {
        configurable: true,
        get() { return state.currentTime; },
        set(v) { state.currentTime = Number(v); },
      },
      duration: {
        configurable: true,
        get() { return state.duration; },
        set(v) { state.duration = Number(v); },
      },
      playbackRate: {
        configurable: true,
        get() { return state.playbackRate; },
        set(v) { state.playbackRate = Number(v); },
      },
      loadCount: { configurable: true, get() { return state.loadCount; } },
      playCount: { configurable: true, get() { return state.playCount; } },
      pauseCount: { configurable: true, get() { return state.pauseCount; } },
    });
    audioEl.setAttribute = (k, v) => {
      if (String(k).toLowerCase() === "src") {
        state.src = String(v ?? "");
        return;
      }
      origSetAttr(k, v);
    };
    audioEl.getAttribute = (k) => {
      if (String(k).toLowerCase() === "src") {
        return state.src || null;
      }
      return origGetAttr(k);
    };
    audioEl.removeAttribute = (k) => {
      if (String(k).toLowerCase() === "src") {
        state.src = "";
        return;
      }
      origRemAttr(k);
    };
    audioEl.play = () => {
      state.paused = false;
      state.playCount += 1;
      return Promise.resolve();
    };
    audioEl.pause = () => {
      state.paused = true;
      state.pauseCount += 1;
    };
    audioEl.load = () => {
      state.loadCount += 1;
    };
    return audioEl;
  }

  function stubAllAudio() {
    for (const el of document.querySelectorAll("audio")) {
      stubAudioElement(el);
    }
    if (!document.__studioAudioCreateElementPatched) {
      document.__studioAudioCreateElementPatched = true;
      const origCreateElement = document.createElement.bind(document);
      document.createElement = (tag, options) => {
        const el = origCreateElement(tag, options);
        if (String(tag).toLowerCase() === "audio") {
          stubAudioElement(el);
        }
        return el;
      };
    }
  }

  function dispatch(el, type, extra) {
    if (!el) throw new Error("Cannot dispatch " + type + " on null element");
    let ev;
    if (extra && Object.prototype.hasOwnProperty.call(extra, "detail")) {
      ev = new CustomEvent(type, { bubbles: true, cancelable: true, detail: extra.detail });
    } else if (type === "contextmenu" || type === "click") {
      ev = new MouseEvent(type, {
        bubbles: true,
        cancelable: true,
        clientX: (extra && extra.clientX) || 0,
        clientY: (extra && extra.clientY) || 0,
      });
    } else {
      ev = new Event(type, { bubbles: true, cancelable: true });
    }
    if (extra && typeof extra === "object") {
      for (const [k, v] of Object.entries(extra)) {
        if (k === "detail" || k === "clientX" || k === "clientY" || k === "preventDefault" || k === "stopPropagation") {
          continue;
        }
        try { ev[k] = v; } catch { /* ignore readonly Event props */ }
      }
    }
    el.dispatchEvent(ev);
    return ev;
  }

  window.__studioTest = {
    assert,
    flush,
    loadScript,
    loadModule,
    loadFixture,
    deferred,
    jsonResponse,
    origSetTimeout,
    origClearTimeout,
    origRaf,
    hydrateUnregisteredSakugaControls,
    stubAudioElement,
    stubAllAudio,
    dispatch,
    byId: (id) => document.getElementById(id),
  };
  return true;
})()`;

async function main() {
  const cfgPath = process.argv[2];
  if (!cfgPath) {
    throw new Error("Config JSON path argument is required");
  }
  const cfg = JSON.parse(readFileSync(cfgPath, "utf8"));
  const cases = Array.isArray(cfg.cases) && cfg.cases.length > 0 ? cfg.cases : [cfg];
  const fixtureModules = await prepareFixtureModules(cases);

  const { server, baseUrl } = await startAssetServer(cfg.assetsDir, cases, fixtureModules);
  try {
    await withBrowserSession(
      {
        chromeBin: cfg.chromeBin,
        viewport: cfg.viewport || { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false },
        reducedMotion: Boolean(cfg.reducedMotion),
        artifactDir: cfg.artifactDir || "",
        sessionLabel: cfg.sessionLabel || "studio-browser-unit",
      },
      async (session) => {
        for (let idx = 0; idx < cases.length; idx += 1) {
          const testCase = cases[idx];
          const caseName = testCase.name || `case-${idx}`;
          const errorsBefore = session.getErrors().length;

          await session.navigate(`${baseUrl}/harness?case=${idx}`);
          await session.waitFor(`document.readyState === "complete"`, {
            timeoutMs: 10000,
            label: `harness page loaded (${caseName})`,
          });

          // Clear localStorage/sessionStorage between cases inside the same session.
          await session.evalJs(`(() => { localStorage.clear(); sessionStorage.clear(); return true; })()`);
          await session.evalJs(IN_PAGE_BOOTSTRAP);

          const preSetup = testCase.preSetupJs || testCase.preReactSetupJs;
          if (preSetup) {
            await session.evalJs(`(async () => {\n${preSetup}\n})()`);
          }

          if (testCase.loadProductionBundle === true) {
            const bundlePath = join(cfg.assetsDir, "studio-react.js");
            if (!existsSync(bundlePath)) {
              throw new Error(
                `Required production React bundle not found at ${bundlePath}. ` +
                "Build /assets/studio-react.js before running production-bundle tests."
              );
            }
            await session.evalJs(`window.__studioTest.loadScript("/assets/studio-react.js")`);
          } else if (testCase.loadFixture !== false) {
            const fixtureUrl = testCase.fixtureEntry
              ? `/__fixture/custom-${idx}.mjs`
              : "/__fixture/studio-fixture.mjs";
            await session.evalJs(`(async () => {
              const fx = await window.__studioTest.loadFixture(${JSON.stringify(fixtureUrl)});
              if (!fx || typeof fx.createStudioEnvironment !== "function") {
                throw new Error("Studio test fixture missing createStudioEnvironment");
              }
              return true;
            })()`);
          }

          if (testCase.hydrateSakugaDefaults !== false && testCase.loadProductionBundle !== true) {
            const setTabIndex = testCase.bodyMode !== "index";
            await session.evalJs(
              `window.__studioTest.hydrateUnregisteredSakugaControls({ setTabIndex: ${JSON.stringify(setTabIndex)} })`,
            );
          }

          const postSetup = testCase.setupJs || testCase.postReactSetupJs;
          if (postSetup) {
            await session.evalJs(`(async () => {\n${postSetup}\n})()`);
          }

          for (const relScript of testCase.scripts || []) {
            await session.evalJs(`window.__studioTest.loadScript(${JSON.stringify(`/assets/${relScript}`)})`);
          }

          if (testCase.testJs) {
            await session.evalJs(`(async () => {\n${testCase.testJs}\n})()`);
          }

          if (!testCase.allowConsoleErrors) {
            const newErrors = session.getErrors().slice(errorsBefore);
            if (newErrors.length > 0) {
              throw new Error(`Unexpected browser errors in ${caseName}: ${newErrors.join(" | ")}`);
            }
          }
        }
      },
    );
  } finally {
    await new Promise((resolveClose) => server.close(() => resolveClose()));
  }
  console.log("STUDIO_BROWSER_UNIT_OK");
}

main().catch((err) => {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
