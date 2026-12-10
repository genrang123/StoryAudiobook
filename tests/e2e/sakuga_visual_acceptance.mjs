// Deterministic, fail-closed visual acceptance comparator for:
//   - <sakuga-action> vs authentic unmodified <sakuga-button variant="secondary">
//   - <sakuga-choice-row> (native button[aria-current] and native radio <label>) vs authentic unmodified <sakuga-radio>
// Two independent browser contexts, exact subpixel anchor & geometry parity, seeded RNG, paused fixed-dt
// single-stepping, tight-foreground RGBA/IoU/color/spring metrics (no Pillow), paired PNG sheets, and smoke checks.

import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import http from "node:http";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { withBrowserSession } from "./cdp_harness.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(__dirname, "..", "..");

export const REFERENCE_ASSETS = {
  button: {
    path: join(REPO_ROOT, "src", "story_audiobook", "web", "static", "button.js"),
    sha256: "a44b5b453915ab99dc8f325f51cc11c1d1847fef1f207b6c11f14dbbab3d0fc8",
    bytes: 46708,
    sourceUrl: "https://sakuga-vfx.vercel.app/button/button.js",
  },
  radio: {
    path: join(REPO_ROOT, "vendor", "sakuga-vfx", "radio.js"),
    sha256: "ae88918ed1fb262bc449111e93a47158be51c134f8f20d0e6757b6204dc38f13",
    bytes: 44922,
    sourceUrl: "https://sakuga-vfx.vercel.app/radio/radio.js",
  },
};

const STRICT_CSP =
  "default-src 'self'; media-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'";
const DT = 1 / 60;
const PRESS_HOLD_STEPS = 5;
const RNG_SEED = 0x5a4b5547;
const RELEASE_BEATS = [
  { id: "t+0.05s", steps: 3 },
  { id: "t+0.12s", steps: 8 },
  { id: "t+0.25s", steps: 15 },
  { id: "t+0.45s", steps: 27 },
  { id: "t+0.70s", steps: 42 },
  { id: "t+1.10s", steps: 66 },
];
const VIEWPORTS = [
  { name: "1440", width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
  { name: "390", width: 390, height: 844, deviceScaleFactor: 1, mobile: true },
];
const GEOMETRY = {
  action: {
    1440: { anchorX: 420, anchorY: 240, canvasCrop: { x: 360, y: 180, width: 120, height: 120 }, sheetClip: { x: 270, y: 180, width: 220, height: 120 } },
    390: { anchorX: 250, anchorY: 220, canvasCrop: { x: 190, y: 160, width: 120, height: 120 }, sheetClip: { x: 100, y: 160, width: 220, height: 120 } },
  },
  radio: {
    1440: { anchorX: 260, anchorY: 260, canvasCrop: { x: 164, y: 124, width: 256, height: 216 }, sheetClip: { x: 164, y: 124, width: 256, height: 216 } },
    390: { anchorX: 120, anchorY: 260, canvasCrop: { x: 24, y: 124, width: 256, height: 216 }, sheetClip: { x: 24, y: 124, width: 256, height: 216 } },
  },
};
const RADIO_LATE_BOXES = {
  lettering: { rx0: 15, ry0: -125, rx1: 145, ry1: -25 },
  smoke: { rx0: 50, ry0: -40, rx1: 130, ry1: 35 },
};
const AUTHENTIC_SWATCHES = {
  pink: [255, 95, 168],
  indigo: [90, 79, 216],
  shade: [184, 179, 255],
  darkInk: [29, 26, 74],
  white: [255, 255, 255],
};
const LEGACY_STANDALONE_SCRIPTS = new Set([
  "/assets/components/sakuga-core.js",
  "/assets/components/sakuga-action.js",
  "/assets/components/sakuga-choice-row.js",
  "/assets/components/sakuga-button.js",
  "/assets/components/sakuga-select.js",
  "/assets/components/sakuga-toggle.js",
  "/assets/components/sakuga-checkbox.js",
  "/assets/components/sakuga-slider.js",
  "/assets/components/sakuga-progress.js",
  "/assets/components/sakuga-input.js",
  "/assets/components/sakuga-toast.js",
  "/assets/components/sakuga-tabs.js",
  "/assets/sakuga-feedback.js",
  "/assets/phase-translation.js",
  "/assets/reader.js",
  "/assets/phase-voices.js",
  "/assets/player.js",
  "/assets/omni-batch.js",
  "/assets/app.js",
]);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function loadVerifiedReference(kind) {
  const spec = REFERENCE_ASSETS[kind];
  const bytes = readFileSync(spec.path);
  const sha256 = createHash("sha256").update(bytes).digest("hex");
  if (bytes.length !== spec.bytes || sha256 !== spec.sha256) {
    throw new Error(`Reference mismatch for ${kind} (${spec.path}): expected ${spec.bytes}B ${spec.sha256}, got ${bytes.length}B ${sha256}`);
  }
  return { ...spec, bytes };
}

function startLocalServer(handler) {
  return new Promise((res, rej) => {
    const server = http.createServer(handler);
    server.on("error", rej);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      res({ url: `http://127.0.0.1:${port}`, close: () => new Promise((done) => server.close(() => done())) });
    });
  });
}

function buildHtml({ title, links = [], scripts = [], body, bodyAttrs = "" }) {
  const openBody = bodyAttrs ? `<body ${bodyAttrs}>` : "<body>";
  return [
    "<!doctype html><html lang=\"vi\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">",
    `<title>${title}</title>`,
    ...links.map((h) => `<link rel="stylesheet" href="${h}">`),
    `</head>${openBody}`,
    body,
    ...scripts.map((s) => `<script src="${s}" defer></script>`),
    "</body></html>",
  ].join("\n");
}

function buildDefectJs(defect) {
  return `(() => {
    const fx = window.SakugaFX;
    if (!fx) return;
    const kind = ${JSON.stringify(defect)};
    const clearFront = () => {
      const c = document.querySelector('canvas.sakuga-fx');
      if (!c) return;
      const g = c.getContext('2d');
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.clearRect(0, 0, c.width, c.height);
    };
    const origAdv = fx.advance;
    if (kind === 'omitted') {
      fx.advance = (dt) => { origAdv(dt); clearFront(); };
    } else if (kind === 'delayed') {
      let skipped = 0;
      fx.advance = (dt) => { if (window.__defectArmed && skipped++ < 8) return; origAdv(dt); };
    } else if (kind === 'wrong-color-shifted') {
      fx.P.accent = '#00c853'; fx.P.line = '#00c853';
      fx.advance = (dt) => {
        origAdv(dt);
        const c = document.querySelector('canvas.sakuga-fx');
        if (c) { const g = c.getContext('2d'); const snap = g.getImageData(0, 0, c.width, c.height); g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, c.width, c.height); g.putImageData(snap, 36, 0); }
      };
    } else if (kind === 'palette-mismatch') {
      fx.P.line = '#5d36fe'; fx.P.shade = '#c4b5fd'; fx.P.ink = '#1e193b';
    } else if (kind === 'missing-late-radio') {
      let steps = 0;
      fx.advance = (dt) => { origAdv(dt); if (window.__defectArmed && ++steps >= 33) clearFront(); };
    }
  })();`;
}

function startReferenceServer(refButton, refRadio) {
  const baseCss = "html,body{margin:0;padding:0;background:#f8f9fb;overflow:hidden}#stage-slot{position:fixed;left:120px;top:180px}";
  const bodies = {
    action: `<div id="stage-slot"><sakuga-button id="ref-action" variant="secondary">Hủy</sakuga-button></div>`,
    radio: `<div id="stage-slot"><sakuga-radio id="ref-radio" label="Lựa chọn"><option value="a" selected>Chương 1</option><option value="b">Chương 2</option></sakuga-radio></div>`,
  };
  return startLocalServer((req, res) => {
    const u = new URL(req.url, "http://127.0.0.1");
    const defect = u.searchParams.get("defect") || "";
    const send = (type, body) => { res.writeHead(200, { "Content-Type": type, "Cache-Control": "no-store" }); res.end(body); };
    if (u.pathname === "/ref/button.js") return send("text/javascript; charset=utf-8", refButton.bytes);
    if (u.pathname === "/ref/radio.js") return send("text/javascript; charset=utf-8", refRadio.bytes);
    if (u.pathname === "/ref/stage.css") return send("text/css; charset=utf-8", baseCss);
    if (u.pathname === "/ref/defect.js") return send("text/javascript; charset=utf-8", buildDefectJs(defect));
    if (u.pathname === "/ref-action.html") {
      const scripts = defect ? ["/ref/button.js", `/ref/defect.js?defect=${encodeURIComponent(defect)}`] : ["/ref/button.js"];
      return send("text/html; charset=utf-8", buildHtml({ title: "Ref Action", links: ["/ref/stage.css"], scripts, body: bodies.action }));
    }
    if (u.pathname === "/ref-radio.html") {
      const scripts = defect ? ["/ref/radio.js", `/ref/defect.js?defect=${encodeURIComponent(defect)}`] : ["/ref/radio.js"];
      return send("text/html; charset=utf-8", buildHtml({ title: "Ref Radio", links: ["/ref/stage.css"], scripts, body: bodies.radio }));
    }
    res.writeHead(404); res.end("not found");
  });
}

async function startCandidateServer(baseUrl) {
  const cleanBase = baseUrl.replace(/\/+$/, "");
  const indexRes = await fetch(`${cleanBase}/`);
  if (!indexRes.ok) throw new Error(`Failed to fetch production Studio index: HTTP ${indexRes.status}`);
  const html = await indexRes.text();
  const stylesheets = [...html.matchAll(/<link\b[^>]*rel=["']stylesheet["'][^>]*href=["'](\/assets\/[^"']+)["'][^>]*>/gi)].map((m) => m[1]);
  const scripts = [...html.matchAll(/<script\b[^>]*src=["'](\/assets\/[^"']+)["'][^>]*>/gi)].map((m) => m[1]);
  if (!scripts.includes("/assets/studio-react.js")) {
    throw new Error(`Production index.html missing /assets/studio-react.js (found: ${JSON.stringify(scripts)})`);
  }
  const unexpectedLegacy = scripts.filter((s) => LEGACY_STANDALONE_SCRIPTS.has(s));
  if (unexpectedLegacy.length > 0) {
    throw new Error(`Production index.html still links legacy standalone script(s): ${JSON.stringify(unexpectedLegacy)}`);
  }
  const stageApiRequests = [];

  const stageJs = `(() => {
    window.__stageEvents = { actionClicks: 0, disabledActionClicks: 0, choiceChanges: 0, disabledChoiceChanges: 0 };
    document.addEventListener('click', (e) => {
      const btn = e.target && e.target.closest ? e.target.closest('button') : null;
      if (!btn) return;
      if (btn.id === 'cand-action-btn') { if (!btn.disabled) window.__stageEvents.actionClicks += 1; return; }
      if (btn.id === 'cand-action-disabled-btn') { window.__stageEvents.disabledActionClicks += 1; return; }
      if (btn.dataset && btn.dataset.choiceGroup === 'btn-group') {
        if (btn.disabled) { window.__stageEvents.disabledChoiceChanges += 1; return; }
        const wasCur = btn.getAttribute('aria-current') === 'true' || btn.getAttribute('aria-current') === 'page';
        for (const item of document.querySelectorAll('button[data-choice-group="btn-group"]')) {
          if (item === btn) item.setAttribute('aria-current', 'true');
          else item.removeAttribute('aria-current');
        }
        if (!wasCur) window.__stageEvents.choiceChanges += 1;
      }
    });
    document.addEventListener('change', (e) => {
      if (e.target && e.target.tagName === 'INPUT' && e.target.type === 'radio') {
        if (e.target.disabled) window.__stageEvents.disabledChoiceChanges += 1;
        else window.__stageEvents.choiceChanges += 1;
      }
    });
  })();`;

  const bodies = {
    "/candidate-action.html": `<div id="stage-slot"><sakuga-action id="cand-action"><button id="cand-action-btn" type="button">Hủy</button></sakuga-action></div>`,
    "/candidate-choice-button.html": `<div id="stage-slot" class="stage-choices" role="list" aria-label="Danh sách chương">
      <sakuga-choice-row id="cand-choice-a"><button id="cand-choice-btn-a" type="button" data-choice-group="btn-group" aria-current="true">Chương 1</button></sakuga-choice-row>
      <sakuga-choice-row id="cand-choice-b"><button id="cand-choice-btn-b" type="button" data-choice-group="btn-group">Chương 2</button></sakuga-choice-row>
    </div>`,
    "/candidate-choice-radio.html": `<div id="stage-slot" class="stage-choices" role="radiogroup" aria-label="Lựa chọn">
      <sakuga-choice-row id="cand-radio-a"><label><input id="cand-radio-inp-a" type="radio" name="cand-choice" value="a" checked><span>Chương 1</span></label></sakuga-choice-row>
      <sakuga-choice-row id="cand-radio-b"><label><input id="cand-radio-inp-b" type="radio" name="cand-choice" value="b"><span>Chương 2</span></label></sakuga-choice-row>
    </div>`,
    "/candidate-functional.html": `<div id="stage-slot" class="stage-choices">
      <sakuga-action id="cand-action"><button id="cand-action-btn" type="button">Hủy</button></sakuga-action>
      <sakuga-action id="cand-action-disabled"><button id="cand-action-disabled-btn" type="button" disabled>Đã khóa</button></sakuga-action>
      <sakuga-choice-row id="cand-choice-a"><button id="cand-choice-btn-a" type="button" data-choice-group="btn-group" aria-current="true">Chương 1</button></sakuga-choice-row>
      <sakuga-choice-row id="cand-choice-b"><button id="cand-choice-btn-b" type="button" data-choice-group="btn-group">Chương 2</button></sakuga-choice-row>
      <sakuga-choice-row id="cand-choice-disabled" disabled><button id="cand-choice-btn-disabled" type="button" data-choice-group="btn-group" disabled>Chương khóa</button></sakuga-choice-row>
      <sakuga-choice-row id="cand-radio-a"><label><input id="cand-radio-inp-a" type="radio" name="cand-choice" value="a" checked><span>Phạm vi 1</span></label></sakuga-choice-row>
      <sakuga-choice-row id="cand-radio-b"><label><input id="cand-radio-inp-b" type="radio" name="cand-choice" value="b"><span>Phạm vi 2</span></label></sakuga-choice-row>
    </div>`,
  };

  const srv = await startLocalServer(async (req, res) => {
    const u = new URL(req.url, "http://127.0.0.1");
    const sendStrict = (type, body) => {
      res.writeHead(200, { "Content-Type": type, "Content-Security-Policy": STRICT_CSP, "Cache-Control": "no-store" });
      res.end(body);
    };
    if (u.pathname === "/stage.css") {
      const w = Number(u.searchParams.get("w") || 0);
      const h = Number(u.searchParams.get("h") || 0);
      const actionSizeRule = w > 0 && h > 0 ? `#cand-action-btn{box-sizing:border-box;width:${w.toFixed(3)}px;height:${h.toFixed(3)}px;min-height:0;padding:0}` : "";
      const css = `html,body{margin:0;padding:0;background:#f8f9fb;overflow:hidden}#stage-slot{position:fixed;left:120px;top:180px}.stage-choices{display:grid;gap:12px}${actionSizeRule}`;
      return sendStrict("text/css; charset=utf-8", css);
    }
    if (u.pathname === "/stage.js") return sendStrict("text/javascript; charset=utf-8", stageJs);
    if (Object.hasOwn(bodies, u.pathname)) {
      const cssHref = u.search ? `/stage.css${u.search}` : "/stage.css";
      return sendStrict(
        "text/html; charset=utf-8",
        buildHtml({
          title: u.pathname,
          links: [...stylesheets, cssHref],
          scripts: [...scripts, "/stage.js"],
          body: bodies[u.pathname],
          bodyAttrs: 'data-studio-app="controls"',
        }),
      );
    }
    if (u.pathname.startsWith("/api/")) {
      stageApiRequests.push(`${req.method || "GET"} ${u.pathname}`);
      res.writeHead(404, { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" });
      res.end(JSON.stringify({ error: "Studio API must not be called from component-only stage" }));
      return;
    }
    if (u.pathname.startsWith("/assets/")) {
      const upstream = await fetch(`${cleanBase}${u.pathname}`);
      const buf = Buffer.from(await upstream.arrayBuffer());
      res.writeHead(upstream.status, { "Content-Type": upstream.headers.get("content-type") || "application/octet-stream", "Cache-Control": "no-store" });
      res.end(buf);
      return;
    }
    res.writeHead(404); res.end("not found");
  });
  return { ...srv, discoveredScripts: scripts, stageApiRequests };
}

const PAGE_HELPERS = `(() => {
  window.__skSeedRng = (seed) => {
    let a = seed >>> 0;
    Math.random = () => {
      a = (a + 0x6D2B79F5) >>> 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  };
  window.__skShadowStylesReady = () => {
    for (const el of document.querySelectorAll('*')) {
      if (!el.shadowRoot) continue;
      for (const link of el.shadowRoot.querySelectorAll('link[rel="stylesheet"]')) {
        if (!link.sheet) return false;
      }
    }
    return true;
  };
  window.__skParseTransform = (el) => {
    const tr = el ? getComputedStyle(el).transform : 'none';
    const m = tr && tr !== 'none' ? /^matrix\\(([^)]+)\\)$/.exec(tr) : null;
    if (!m) return { raw: tr || 'none', scaleX: 1, scaleY: 1, rotDeg: 0 };
    const [a, b, c, d] = m[1].split(',').map((s) => Number(s.trim()));
    return { raw: tr, scaleX: Math.hypot(a, b), scaleY: Math.hypot(c, d), rotDeg: Math.atan2(b, a) * (180 / Math.PI) };
  };
  window.__skReadDotScale = (dotEl, hostEl) => {
    if (!dotEl) return { dVar: null, computedScale: null, effective: 0 };
    const parseScale = (v) => {
      if (!v || v === 'none') return null;
      const n = Number(String(v).trim().split(/\\s+/)[0]);
      if (Number.isFinite(n)) return n;
      const m = /^matrix\\(([^)]+)\\)$/.exec(v);
      return m ? Math.hypot(...m[1].split(',').slice(0, 2).map(Number)) : null;
    };
    const rawD = dotEl.style.getPropertyValue('--d').trim() || (hostEl ? hostEl.style.getPropertyValue('--d').trim() : '');
    const dVar = rawD !== '' && Number.isFinite(Number(rawD)) ? Number(rawD) : null;
    const after = getComputedStyle(dotEl, '::after');
    const computedScale = parseScale(after.scale) ?? parseScale(after.transform);
    return { dVar, computedScale, effective: dVar ?? computedScale ?? 0 };
  };
  window.__skReadCanvasCrop = (x, y, w, h) => {
    const c = document.querySelector('canvas.sakuga-fx');
    if (!c || c.width <= 0 || c.height <= 0) return { hasCanvas: false, visible: false, rgbaBase64: null };
    const cs = getComputedStyle(c);
    const rect = c.getBoundingClientRect();
    const visible = cs.display !== 'none' && cs.visibility === 'visible' && Number(cs.opacity) > 0.9 && cs.pointerEvents === 'none' && cs.position === 'fixed' && rect.width >= window.innerWidth - 2 && rect.height >= window.innerHeight - 2;
    const dpr = window.devicePixelRatio || 1;
    const tmp = document.createElement('canvas'); tmp.width = w; tmp.height = h;
    const g = tmp.getContext('2d');
    g.drawImage(c, x * dpr, y * dpr, w * dpr, h * dpr, 0, 0, w, h);
    const data = g.getImageData(0, 0, w, h).data;
    let bin = '';
    for (let i = 0; i < data.length; i += 0x8000) bin += String.fromCharCode.apply(null, data.subarray(i, i + 0x8000));
    return { hasCanvas: true, visible, rgbaBase64: btoa(bin) };
  };
})();`;

function buildProbeJs(specKind, role) {
  if (specKind === "action") {
    return role === "reference"
      ? `(() => {
          const btn = document.getElementById('ref-action')?.shadowRoot?.querySelector('button');
          if (!btn) return { ok: false, reason: 'Missing #ref-action button' };
          const r = btn.getBoundingClientRect();
          return { ok: r.width > 0 && r.height > 0, anchorX: r.right, anchorY: r.top, clickX: r.left + r.width / 2, clickY: r.top + r.height / 2, box: { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height }, transform: window.__skParseTransform(btn) };
        })()`
      : `(() => {
          if (!customElements.get('sakuga-action')) return { ok: false, reason: '<sakuga-action> not registered by production scripts' };
          const host = document.getElementById('cand-action');
          const btn = host?.querySelector('button') || host?.shadowRoot?.querySelector('button');
          if (!btn) return { ok: false, reason: 'Missing native <button> inside <sakuga-action>' };
          const r = btn.getBoundingClientRect();
          const tBtn = window.__skParseTransform(btn);
          const tHost = window.__skParseTransform(host);
          return { ok: r.width > 0 && r.height > 0, anchorX: r.right, anchorY: r.top, clickX: r.left + r.width / 2, clickY: r.top + r.height / 2, box: { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height }, transform: tBtn.raw !== 'none' ? tBtn : tHost };
        })()`;
  }
  if (role === "reference") {
    return `(() => {
      const sr = document.getElementById('ref-radio')?.shadowRoot;
      const label = sr?.querySelectorAll('label')[1], dot = sr?.querySelectorAll('.dot')[1];
      if (!label || !dot) return { ok: false, reason: 'Missing #ref-radio option B' };
      const dr = dot.getBoundingClientRect(), lr = label.getBoundingClientRect();
      return { ok: dr.width > 0 && dr.height > 0, anchorX: dr.left + dr.width / 2, anchorY: dr.top + dr.height / 2, clickX: lr.left + Math.min(lr.width / 2, 48), clickY: lr.top + lr.height / 2, box: { left: lr.left, top: lr.top, right: lr.right, bottom: lr.bottom, width: lr.width, height: lr.height }, dotScale: window.__skReadDotScale(dot, sr.host) };
    })()`;
  }
  const hostId = role === "candidate-choice-radio" ? "cand-radio-b" : "cand-choice-b";
  return `(() => {
    if (!customElements.get('sakuga-choice-row')) return { ok: false, reason: '<sakuga-choice-row> not registered by production scripts' };
    const host = document.getElementById(${JSON.stringify(hostId)});
    const dot = host?.shadowRoot?.querySelector('[part="dot"], .dot, [data-sakuga-dot]') || host?.querySelector('[part="dot"], .dot, [data-sakuga-dot]');
    const target = host?.querySelector('label, button') || host?.shadowRoot?.querySelector('label, button');
    if (!dot || !target) return { ok: false, reason: 'Missing dot or native control inside #' + ${JSON.stringify(hostId)} };
    const dr = dot.getBoundingClientRect(), cr = target.getBoundingClientRect();
    return { ok: dr.width > 0 && dr.height > 0 && cr.width > 0 && cr.height > 0, anchorX: dr.left + dr.width / 2, anchorY: dr.top + dr.height / 2, clickX: cr.left + Math.min(cr.width * 0.7, 80), clickY: cr.top + cr.height / 2, box: { left: cr.left, top: cr.top, right: cr.right, bottom: cr.bottom, width: cr.width, height: cr.height }, dotScale: window.__skReadDotScale(dot, host) };
  })()`;
}

async function captureRun({ chromeBin, url, specKind, role, viewport, artifactDir, sessionLabel, enforceStrictCsp }) {
  const geom = GEOMETRY[specKind][viewport.name];
  const probeJs = buildProbeJs(specKind, role);
  return withBrowserSession({ chromeBin, viewport, reducedMotion: false, artifactDir, sessionLabel }, async (session) => {
    await session.navigate(url);
    await session.waitFor(`document.readyState === 'complete' && Boolean(window.SakugaFX)`, { timeoutMs: 10000, label: `${sessionLabel} load` });
    await session.evalJs(PAGE_HELPERS);
    await session.waitFor(`window.__skShadowStylesReady()`, { timeoutMs: 5000, label: `${sessionLabel} shadow stylesheets` });
    await session.evalJs(`document.fonts ? document.fonts.ready : Promise.resolve()`);

    if (enforceStrictCsp) {
      const stageCheck = await session.evalJs(`(() => ({
        head: document.querySelectorAll('head style').length,
        shadow: [...document.querySelectorAll('*')].filter((e) => e.shadowRoot).reduce((n, e) => n + e.shadowRoot.querySelectorAll('style').length, 0),
        hasStudioRoot: Boolean(document.getElementById('studio-app-root')),
        hasStudioGlobal: Boolean(window.StoryAudiobookStudio),
      }))()`);
      assert.equal(stageCheck.head + stageCheck.shadow, 0, `Strict CSP violation (${sessionLabel}): inline <style> found (${JSON.stringify(stageCheck)})`);
      assert.equal(stageCheck.hasStudioRoot, false, `Component-only stage (${sessionLabel}) must not render #studio-app-root`);
      assert.equal(stageCheck.hasStudioGlobal, false, `Component-only stage (${sessionLabel}) must not boot Studio app workflow`);
    }

    const p0 = await session.evalJs(probeJs);
    if (!p0?.ok) throw new Error(`Probe failed (${sessionLabel}): ${p0?.reason || "unknown"}`);

    // Exact fractional/subpixel anchor alignment (no Math.round)
    const aligned = await session.evalJs(`(() => {
      const slot = document.getElementById('stage-slot');
      const p = ${probeJs};
      const curL = parseFloat(getComputedStyle(slot).left) || 0;
      const curT = parseFloat(getComputedStyle(slot).top) || 0;
      slot.style.left = (curL + (${geom.anchorX} - p.anchorX)) + 'px';
      slot.style.top = (curT + (${geom.anchorY} - p.anchorY)) + 'px';
      return ${probeJs};
    })()`);
    if (Math.abs(aligned.anchorX - geom.anchorX) > 0.25 || Math.abs(aligned.anchorY - geom.anchorY) > 0.25) {
      throw new Error(`Subpixel anchor alignment error (${sessionLabel}): wanted (${geom.anchorX},${geom.anchorY}), got (${aligned.anchorX.toFixed(3)},${aligned.anchorY.toFixed(3)})`);
    }

    await session.evalJs(`(() => { window.SakugaFX.paused = true; window.SakugaFX.advance(${DT}); window.__skSeedRng(${RNG_SEED}); })()`);

    const snapBeat = async (id, timeSec) => {
      const state = await session.evalJs(probeJs);
      const canvas = await session.evalJs(`window.__skReadCanvasCrop(${geom.canvasCrop.x}, ${geom.canvasCrop.y}, ${geom.canvasCrop.width}, ${geom.canvasCrop.height})`);
      const shot = await session.send("Page.captureScreenshot", { format: "png", clip: { ...geom.sheetClip, scale: 1 } });
      return {
        id, timeSec, state,
        canvasVisible: canvas.visible,
        rgba: canvas.rgbaBase64 ? Buffer.from(canvas.rgbaBase64, "base64") : Buffer.alloc(geom.canvasCrop.width * geom.canvasCrop.height * 4),
        pngBase64: shot.data,
      };
    };

    const beats = [await snapBeat("rest", -PRESS_HOLD_STEPS * DT)];
    await session.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: aligned.clickX, y: aligned.clickY, button: "none", buttons: 0 });
    await session.send("Input.dispatchMouseEvent", { type: "mousePressed", x: aligned.clickX, y: aligned.clickY, button: "left", buttons: 1, clickCount: 1 });
    await session.evalJs(`for (let i = 0; i < ${PRESS_HOLD_STEPS}; i++) window.SakugaFX.advance(${DT})`);
    beats.push(await snapBeat("press", 0));

    await session.evalJs(`window.__defectArmed = true`);
    await session.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: aligned.clickX, y: aligned.clickY, button: "left", buttons: 0, clickCount: 1 });
    // Yield one microtask turn so MutationObserver-driven native button[aria-current] selection reconciles cleanly
    await session.evalJs(`Promise.resolve()`);

    let stepCur = 0;
    for (const b of RELEASE_BEATS) {
      const delta = b.steps - stepCur;
      await session.evalJs(`for (let i = 0; i < ${delta}; i++) window.SakugaFX.advance(${DT})`);
      stepCur = b.steps;
      beats.push(await snapBeat(b.id, +(b.steps * DT).toFixed(4)));
    }

    const peak = beats.find((b) => b.id === "t+0.12s");
    const compositorCheck = await session.evalJs(`(async () => {
      const load = (d) => new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = 'data:image/png;base64,' + d; });
      const [im1, im2] = await Promise.all([load(${JSON.stringify(beats[0].pngBase64)}), load(${JSON.stringify(peak.pngBase64)})]);
      const w = im1.width, h = im1.height;
      const toData = (im) => { const c = document.createElement('canvas'); c.width = w; c.height = h; const g = c.getContext('2d'); g.drawImage(im, 0, 0); return g.getImageData(0, 0, w, h).data; };
      const d1 = toData(im1), d2 = toData(im2), box = ${JSON.stringify(aligned.box)}, clip = ${JSON.stringify(geom.sheetClip)};
      let outsideChanged = 0;
      for (let py = 0; py < h; py++) for (let px = 0; px < w; px++) {
        const i = (py * w + px) * 4;
        if (Math.abs(d1[i] - d2[i]) + Math.abs(d1[i + 1] - d2[i + 1]) + Math.abs(d1[i + 2] - d2[i + 2]) > 24) {
          const gx = clip.x + px, gy = clip.y + py;
          if (!(gx >= box.left - 6 && gx <= box.right + 6 && gy >= box.top - 6 && gy <= box.bottom + 6)) outsideChanged += 1;
        }
      }
      return { outsideChanged };
    })()`);

    session.assertNoErrors(sessionLabel);
    return {
      role, specKind, viewport,
      controlBox: aligned.box,
      anchor: { targetX: geom.anchorX, targetY: geom.anchorY, actualX: +aligned.anchorX.toFixed(3), actualY: +aligned.anchorY.toFixed(3) },
      canvasCrop: geom.canvasCrop,
      compositorCheck,
      beats,
    };
  });
}

function analyzeRgbaPair(refBuf, candBuf, width, height, subRect = null) {
  const x0 = subRect ? Math.max(0, subRect.x0) : 0;
  const y0 = subRect ? Math.max(0, subRect.y0) : 0;
  const x1 = subRect ? Math.min(width, subRect.x1) : width;
  const y1 = subRect ? Math.min(height, subRect.y1) : height;
  const ALPHA_INK = 16, ALPHA_OPAQUE = 180;

  let refPixels = 0, candPixels = 0, intersection = 0, union = 0, missingPixels = 0, extraPixels = 0, alphaDiffSum = 0;
  let refCx = 0, refCy = 0, refA = 0, candCx = 0, candCy = 0, candA = 0;
  let minX = width, minY = height, maxX = -1, maxY = -1;
  const colorDists = [];
  const swatchAcc = Object.fromEntries(Object.keys(AUTHENTIC_SWATCHES).map((k) => [k, { n: 0, sum: 0 }]));

  const nearestSwatch = (r, g, b) => {
    let best = null, bestD = 28;
    for (const [k, [sr, sg, sb]] of Object.entries(AUTHENTIC_SWATCHES)) {
      const d = Math.hypot(r - sr, g - sg, b - sb);
      if (d <= bestD) { bestD = d; best = k; }
    }
    return best;
  };

  for (let y = y0; y < y1; y++) {
    for (let x = x0; x < x1; x++) {
      const i = (y * width + x) * 4;
      const rr = refBuf[i], rg = refBuf[i + 1], rb = refBuf[i + 2], ra = refBuf[i + 3];
      const cr = candBuf[i], cg = candBuf[i + 1], cb = candBuf[i + 2], ca = candBuf[i + 3];
      const rInk = ra >= ALPHA_INK, cInk = ca >= ALPHA_INK;
      if (rInk) { refPixels++; refCx += x * ra; refCy += y * ra; refA += ra; }
      if (cInk) { candPixels++; candCx += x * ca; candCy += y * ca; candA += ca; }
      if (rInk || cInk) {
        union++;
        alphaDiffSum += Math.abs(ra - ca) / 255;
        if (x < minX) minX = x; if (y < minY) minY = y; if (x > maxX) maxX = x; if (y > maxY) maxY = y;
      }
      if (rInk && cInk) {
        intersection++;
        if (ra >= ALPHA_OPAQUE && ca >= ALPHA_OPAQUE) {
          const dist = Math.hypot(rr - cr, rg - cg, rb - cb);
          colorDists.push(dist);
          const sw = nearestSwatch(rr, rg, rb);
          if (sw) { swatchAcc[sw].n++; swatchAcc[sw].sum += dist; }
        }
      } else if (rInk) missingPixels++;
      else if (cInk) extraPixels++;
    }
  }

  colorDists.sort((a, b) => a - b);
  const meanColorDist = colorDists.length ? +(colorDists.reduce((s, v) => s + v, 0) / colorDists.length).toFixed(2) : null;
  const p90ColorDist = colorDists.length ? +colorDists[Math.min(colorDists.length - 1, Math.floor(colorDists.length * 0.9))].toFixed(2) : null;
  const rgbOver20Ratio = colorDists.length ? +(colorDists.filter((d) => d > 20).length / colorDists.length).toFixed(4) : null;
  const centroidShiftPx = refA > 0 && candA > 0 ? +Math.hypot(candCx / candA - refCx / refA, candCy / candA - refCy / refA).toFixed(3) : null;

  return {
    refPixels, candPixels, intersection, union, missingPixels, extraPixels,
    missingRatio: refPixels > 0 ? +(missingPixels / refPixels).toFixed(4) : 0,
    extraRatio: refPixels > 0 ? +(extraPixels / refPixels).toFixed(4) : (candPixels > 0 ? 1 : 0),
    iou: union > 0 ? +(intersection / union).toFixed(4) : 1,
    alphaResidual: union > 0 ? +(alphaDiffSum / union).toFixed(4) : 0,
    centroidShiftPx,
    tightForegroundBox: maxX >= minX ? { x: minX, y: minY, width: maxX - minX + 1, height: maxY - minY + 1 } : null,
    meanColorDist, p90ColorDist, rgbOver20Ratio,
    swatchColorDist: Object.fromEntries(Object.entries(swatchAcc).map(([k, v]) => [k, { pixels: v.n, meanDist: v.n ? +(v.sum / v.n).toFixed(2) : null }])),
  };
}

export function evaluateParity(refRun, candRun) {
  const { specKind } = refRun;
  const { width, height } = refRun.canvasCrop;
  const activeIds = specKind === "action"
    ? new Set(["t+0.05s", "t+0.12s", "t+0.25s", "t+0.45s"])
    : new Set(["t+0.05s", "t+0.12s", "t+0.25s", "t+0.45s", "t+0.70s"]);
  const emptyIds = specKind === "action"
    ? new Set(["rest", "press", "t+0.70s", "t+1.10s"])
    : new Set(["rest", "press", "t+1.10s"]);

  const failures = [];
  const beatReports = [];
  const swatchLimits = { pink: 6, indigo: 10, shade: 10, darkInk: 10, white: 6 };

  for (let i = 0; i < refRun.beats.length; i++) {
    const rb = refRun.beats[i], cb = candRun.beats[i];
    const rgba = analyzeRgbaPair(rb.rgba, cb.rgba, width, height);
    const bf = [];

    if (emptyIds.has(rb.id)) {
      if (rgba.refPixels !== 0) bf.push(`Reference non-empty at ${rb.id} (${rgba.refPixels} px)`);
      if (rgba.candPixels !== 0) bf.push(`Candidate non-empty at ${rb.id} (${rgba.candPixels} px)`);
    }
    if (activeIds.has(rb.id)) {
      if (rgba.refPixels <= 0) bf.push(`Reference empty at active beat ${rb.id}`);
      if (!cb.canvasVisible) bf.push(`Candidate overlay canvas hidden/unfixed at ${rb.id}`);
      if (rgba.candPixels <= 0) {
        bf.push(`Candidate drew 0 pixels at ${rb.id} (ref=${rgba.refPixels})`);
      } else {
        // Strict <= 1 physical pixel parity thresholds (never normalized away)
        if (rgba.iou < 0.95) bf.push(`IoU ${rgba.iou} < 0.95 at ${rb.id}`);
        if (rgba.alphaResidual > 0.06) bf.push(`Alpha residual ${rgba.alphaResidual} > 0.06 at ${rb.id}`);
        if (rgba.missingRatio > 0.05) bf.push(`Missing ratio ${rgba.missingRatio} > 0.05 at ${rb.id}`);
        if (rgba.extraRatio > 0.05) bf.push(`Extra ratio ${rgba.extraRatio} > 0.05 at ${rb.id}`);
        if (rgba.centroidShiftPx !== null && rgba.centroidShiftPx > 0.75) bf.push(`Centroid shift ${rgba.centroidShiftPx}px > 0.75px at ${rb.id}`);
        if (rgba.meanColorDist !== null && rgba.meanColorDist > 6) bf.push(`Mean RGB dist ${rgba.meanColorDist} > 6 at ${rb.id}`);
        if (rgba.p90ColorDist !== null && rgba.p90ColorDist > 12) bf.push(`P90 RGB dist ${rgba.p90ColorDist} > 12 at ${rb.id}`);
        if (rgba.rgbOver20Ratio !== null && rgba.rgbOver20Ratio > 0.02) bf.push(`RGB>20 ratio ${rgba.rgbOver20Ratio} > 0.02 at ${rb.id}`);
        for (const [sw, maxD] of Object.entries(swatchLimits)) {
          const s = rgba.swatchColorDist[sw];
          if (s && s.pixels >= 12 && s.meanDist !== null && s.meanDist > maxD) {
            bf.push(`Swatch '${sw}' RGB mismatch at ${rb.id}: meanDist=${s.meanDist} > ${maxD} (${s.pixels} px)`);
          }
        }
      }
    }

    let motion;
    if (specKind === "action") {
      const rt = rb.state.transform, ct = cb.state.transform;
      const dScaleX = +Math.abs(ct.scaleX - rt.scaleX).toFixed(4);
      const dScaleY = +Math.abs(ct.scaleY - rt.scaleY).toFixed(4);
      motion = { ref: rt, cand: ct, dScaleX, dScaleY };
      if (dScaleX > 0.015 || dScaleY > 0.015) bf.push(`Spring transform diverged at ${rb.id}: dScale=(${dScaleX},${dScaleY})`);
      if (rb.id === "press" && (ct.scaleY > 0.80 || ct.scaleX < 1.05)) bf.push(`Press squash missing at ${rb.id}: (${ct.scaleX.toFixed(3)},${ct.scaleY.toFixed(3)})`);
      if ((rb.id === "rest" || rb.id === "t+1.10s") && (Math.abs(ct.scaleX - 1) > 0.01 || Math.abs(ct.scaleY - 1) > 0.01)) {
        bf.push(`Transform not settled at ${rb.id}: (${ct.scaleX.toFixed(3)},${ct.scaleY.toFixed(3)})`);
      }
    } else {
      const rd = rb.state.dotScale.effective, cd = cb.state.dotScale.effective;
      const dDot = +Math.abs(cd - rd).toFixed(4);
      motion = { refDot: rd, candDot: cd, dDot };
      if (dDot > 0.015) bf.push(`Dot spring diverged at ${rb.id}: ref=${rd.toFixed(3)}, cand=${cd.toFixed(3)} (delta=${dDot})`);
    }

    let lateSubregions = null;
    if (specKind === "radio" && rb.id === "t+0.70s") {
      const ox = refRun.anchor.targetX - refRun.canvasCrop.x, oy = refRun.anchor.targetY - refRun.canvasCrop.y;
      lateSubregions = {};
      for (const [name, box] of Object.entries(RADIO_LATE_BOXES)) {
        const sub = analyzeRgbaPair(rb.rgba, cb.rgba, width, height, { x0: Math.round(ox + box.rx0), y0: Math.round(oy + box.ry0), x1: Math.round(ox + box.rx1), y1: Math.round(oy + box.ry1) });
        lateSubregions[name] = sub;
        const minPx = name === "lettering" ? 40 : 20;
        const minIou = name === "lettering" ? 0.95 : 0.90;
        if (sub.candPixels < minPx) bf.push(`Missing late ${name} at t+0.70s (ref=${sub.refPixels}, cand=${sub.candPixels})`);
        else if (sub.iou < minIou) bf.push(`Late ${name} IoU ${sub.iou} < ${minIou} at t+0.70s`);
      }
    }

    failures.push(...bf);
    beatReports.push({ id: rb.id, timeSec: rb.timeSec, rgba, motion, lateSubregions, passed: bf.length === 0, failures: bf });
  }

  if (specKind === "radio" && Math.max(...beatReports.map((b) => b.motion.candDot)) < 1.05) {
    failures.push("Candidate radio dot lacked spring overshoot (> 1.05)");
  }
  if (candRun.compositorCheck.outsideChanged < 15) {
    failures.push(`Compositor screenshot outside-control change too low at t+0.12s (${candRun.compositorCheck.outsideChanged} px)`);
  }

  return {
    passed: failures.length === 0,
    specKind,
    viewport: refRun.viewport.name,
    refRole: refRun.role,
    candRole: candRun.role,
    refAnchor: refRun.anchor,
    candAnchor: candRun.anchor,
    compositorCheck: { ref: refRun.compositorCheck, cand: candRun.compositorCheck },
    failures,
    beats: beatReports,
  };
}

async function renderPairedSheet({ chromeBin, refRun, candRun, evaluation, outPath, title }) {
  mkdirSync(dirname(outPath), { recursive: true });
  await withBrowserSession({ chromeBin, viewport: VIEWPORTS[0], reducedMotion: false, artifactDir: "", sessionLabel: "sheet-composer" }, async (session) => {
    await session.navigate("about:blank");
    const payload = {
      title,
      refLabel: `ORIGINAL (${refRun.role})`,
      candLabel: `CANDIDATE (${candRun.role})`,
      frames: refRun.beats.map((rb, i) => ({
        id: rb.id, refPng: rb.pngBase64, candPng: candRun.beats[i].pngBase64,
        iou: evaluation.beats[i].rgba.iou, refPx: evaluation.beats[i].rgba.refPixels, candPx: evaluation.beats[i].rgba.candPixels,
        dRgb: evaluation.beats[i].rgba.meanColorDist, passed: evaluation.beats[i].passed,
      })),
    };
    const dataUrl = await session.evalJs(`(async () => {
      const p = ${JSON.stringify(payload)};
      const load = (d) => new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = rej; im.src = 'data:image/png;base64,' + d; });
      const [refs, cands] = await Promise.all([Promise.all(p.frames.map((f) => load(f.refPng))), Promise.all(p.frames.map((f) => load(f.candPng)))]);
      const fw = refs[0].width, fh = refs[0].height, pad = 10, headH = 40, colH = 38, lblH = 22;
      const c = document.createElement('canvas');
      c.width = pad + p.frames.length * (fw + pad);
      c.height = headH + colH + lblH + fh + pad + lblH + fh + pad;
      const g = c.getContext('2d');
      g.fillStyle = '#18181f'; g.fillRect(0, 0, c.width, c.height);
      g.fillStyle = '#f3f4f6'; g.font = 'bold 15px monospace'; g.fillText(p.title, pad, 25);
      const r1Y = headH + colH + lblH, r2Y = r1Y + fh + pad + lblH;
      g.font = 'bold 12px monospace'; g.fillStyle = '#93c5fd'; g.fillText(p.refLabel, pad, r1Y - 6);
      g.fillStyle = '#f9a8d4'; g.fillText(p.candLabel, pad, r2Y - 6);
      p.frames.forEach((f, i) => {
        const x = pad + i * (fw + pad);
        g.fillStyle = f.passed ? '#86efac' : '#fca5a5'; g.font = 'bold 12px monospace';
        g.fillText(f.id + (f.passed ? ' OK' : ' FAIL'), x, headH + 14);
        g.fillStyle = '#d1d5db'; g.font = '11px monospace';
        g.fillText(('IoU=' + f.iou.toFixed(2) + ' px=' + f.candPx + '/' + f.refPx + (f.dRgb !== null ? ' dRGB=' + f.dRgb.toFixed(0) : '')).slice(0, 32), x, headH + 30);
        g.drawImage(refs[i], x, r1Y, fw, fh); g.strokeStyle = '#3f3f46'; g.strokeRect(x + 0.5, r1Y + 0.5, fw - 1, fh - 1);
        g.drawImage(cands[i], x, r2Y, fw, fh); g.strokeStyle = f.passed ? '#22c55e' : '#ef4444'; g.lineWidth = 2; g.strokeRect(x + 1, r2Y + 1, fw - 2, fh - 2); g.lineWidth = 1;
      });
      return c.toDataURL('image/png');
    })()`);
    writeFileSync(outPath, Buffer.from(dataUrl.split(",")[1], "base64"));
  });
}

async function runFunctionalAndStudioChecks({ chromeBin, candidateUrl, baseUrl, artifactDir }) {
  const sampleCanvasPx = `(() => { const c = document.querySelector('canvas.sakuga-fx'); if (!c || !c.width) return 0; const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 3; i < d.length; i += 4) if (d[i] > 0) n++; return n; })()`;
  const clickAt = async (session, x, y) => {
    await session.send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", buttons: 1, clickCount: 1 });
    await session.send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", buttons: 0, clickCount: 1 });
  };
  const out = {};

  // 1) Normal motion: disabled, keyboard (Enter + Space), touch
  await withBrowserSession({ chromeBin, viewport: VIEWPORTS[0], reducedMotion: false, artifactDir, sessionLabel: "functional-normal" }, async (session) => {
    await session.navigate(`${candidateUrl}/candidate-functional.html`);
    await session.waitFor(`document.readyState === 'complete' && Boolean(window.SakugaFX && customElements.get('sakuga-action') && customElements.get('sakuga-choice-row'))`, { timeoutMs: 10000, label: "functional load" });
    await session.evalJs(`window.SakugaFX.paused = true`);

    const pts = await session.evalJs(`(() => {
      const center = (el) => { const r = el.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; };
      return {
        disAct: center(document.getElementById('cand-action-disabled-btn')),
        disRow: center(document.getElementById('cand-choice-btn-disabled')),
        touchRad: center(document.querySelector('#cand-radio-b label')),
      };
    })()`);

    await clickAt(session, pts.disAct.x, pts.disAct.y);
    await clickAt(session, pts.disRow.x, pts.disRow.y);
    const disRes = await session.evalJs(`(() => { for (let i = 0; i < 8; i++) window.SakugaFX.advance(${DT}); return { ev: window.__stageEvents, px: ${sampleCanvasPx} }; })()`);
    assert.equal(disRes.ev.disabledActionClicks, 0, "Disabled <sakuga-action> must not activate");
    assert.equal(disRes.ev.disabledChoiceChanges, 0, "Disabled <sakuga-choice-row> must not activate");
    assert.equal(disRes.px, 0, "Disabled controls must draw 0 canvas pixels");

    // Keyboard Enter on <sakuga-action> (include text '\r' for native Chromium button activation)
    await session.evalJs(`document.getElementById('cand-action-btn').focus()`);
    await session.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", text: "\r", unmodifiedText: "\r", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
    await session.send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
    const keyAct = await session.evalJs(`(() => { for (let i = 0; i < 8; i++) window.SakugaFX.advance(${DT}); const px = ${sampleCanvasPx}; for (let i = 0; i < 70; i++) window.SakugaFX.advance(${DT}); return { clicks: window.__stageEvents.actionClicks, px }; })()`);
    assert.equal(keyAct.clicks, 1, "Keyboard Enter must activate <sakuga-action>");
    assert.ok(keyAct.px > 20, `Keyboard Enter on <sakuga-action> must paint ticks (got ${keyAct.px} px)`);

    // Keyboard Space on <sakuga-choice-row> native button[aria-current]
    await session.evalJs(`document.getElementById('cand-choice-btn-b').focus()`);
    await session.send("Input.dispatchKeyEvent", { type: "keyDown", key: " ", code: "Space", text: " ", unmodifiedText: " ", windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 });
    await session.send("Input.dispatchKeyEvent", { type: "keyUp", key: " ", code: "Space", windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32 });
    await session.evalJs(`Promise.resolve()`);
    const keyRow = await session.evalJs(`(() => { for (let i = 0; i < 8; i++) window.SakugaFX.advance(${DT}); const px = ${sampleCanvasPx}; for (let i = 0; i < 70; i++) window.SakugaFX.advance(${DT}); return { cur: document.getElementById('cand-choice-btn-b').getAttribute('aria-current'), px }; })()`);
    assert.equal(keyRow.cur, "true", "Keyboard Space must select <sakuga-choice-row> button");
    assert.ok(keyRow.px > 100, `Keyboard Space on <sakuga-choice-row> must paint radio VFX (got ${keyRow.px} px)`);

    // Real touch tap on <sakuga-choice-row> native radio
    await session.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: Math.round(pts.touchRad.x), y: Math.round(pts.touchRad.y), id: 1, radiusX: 6, radiusY: 6, force: 1 }] });
    await sleep(30);
    await session.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    await sleep(40);
    const touchRad = await session.evalJs(`(() => { for (let i = 0; i < 8; i++) window.SakugaFX.advance(${DT}); const px = ${sampleCanvasPx}; for (let i = 0; i < 70; i++) window.SakugaFX.advance(${DT}); return { checked: document.getElementById('cand-radio-inp-b').checked, px, running: window.SakugaFX.isRunning }; })()`);
    assert.equal(touchRad.checked, true, "Touch tap must check native radio inside <sakuga-choice-row>");
    assert.ok(touchRad.px > 100, `Touch tap on <sakuga-choice-row> must paint radio VFX (got ${touchRad.px} px)`);
    assert.equal(touchRad.running, false, "Engine must sleep after settle");
    session.assertNoErrors("functional-normal");
    out.normal = { keyAct, keyRow, touchRad };
  });

  // 2) Reduced motion: 0 canvases, 0 RAF, native state changes still work
  await withBrowserSession({ chromeBin, viewport: VIEWPORTS[0], reducedMotion: true, artifactDir, sessionLabel: "functional-reduced" }, async (session) => {
    await session.navigate(`${candidateUrl}/candidate-functional.html`);
    await session.waitFor(`document.readyState === 'complete' && Boolean(window.SakugaFX && customElements.get('sakuga-action') && customElements.get('sakuga-choice-row'))`, { timeoutMs: 10000, label: "reduced load" });
    const pts = await session.evalJs(`(() => ['cand-action-btn', 'cand-choice-btn-b', 'cand-radio-b'].map((id) => { const el = id === 'cand-radio-b' ? document.querySelector('#cand-radio-b label') : document.getElementById(id); const r = el.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; }))()`);
    for (const pt of pts) await clickAt(session, pt.x, pt.y);
    await sleep(40);
    const st = await session.evalJs(`(() => ({ calm: window.SakugaFX.calm, running: window.SakugaFX.isRunning, canvases: document.querySelectorAll('canvas.sakuga-fx').length, clicks: window.__stageEvents.actionClicks, cur: document.getElementById('cand-choice-btn-b').getAttribute('aria-current'), checked: document.getElementById('cand-radio-inp-b').checked }))()`);
    assert.deepEqual(st, { calm: true, running: false, canvases: 0, clicks: 1, cur: "true", checked: true });
    session.assertNoErrors("functional-reduced");
    out.reducedMotion = st;
  });

  // 3) Real Studio CSP, idle, mount & overflow smoke at 1440 and 390
  out.realStudio = {};
  for (const vp of VIEWPORTS) {
    await withBrowserSession({ chromeBin, viewport: vp, reducedMotion: false, artifactDir, sessionLabel: `studio-smoke-${vp.name}` }, async (session) => {
      await session.navigate(baseUrl);
      await session.waitFor(`document.readyState === 'complete' && Boolean(window.SakugaFX && document.querySelectorAll('#project-list button').length >= 1)`, { timeoutMs: 12000, label: `studio-${vp.name}` });
      await sleep(120);
      const st = await session.evalJs(`(() => ({
        actionDefined: Boolean(customElements.get('sakuga-action')),
        choiceDefined: Boolean(customElements.get('sakuga-choice-row')),
        actionCount: document.querySelectorAll('sakuga-action').length,
        choiceCount: document.querySelectorAll('sakuga-choice-row').length,
        inlineStyles: document.querySelectorAll('head style').length + [...document.querySelectorAll('*')].filter((e) => e.shadowRoot).reduce((n, e) => n + e.shadowRoot.querySelectorAll('style').length, 0),
        running: window.SakugaFX.isRunning,
        canvases: document.querySelectorAll('canvas.sakuga-fx').length,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
      }))()`);
      assert.equal(st.actionDefined && st.choiceDefined, true, `Studio (${vp.name}) must define both elements`);
      assert.ok(st.actionCount >= 1 && st.choiceCount >= 1, `Studio (${vp.name}) must mount both elements (${JSON.stringify(st)})`);
      assert.equal(st.inlineStyles, 0, `Studio (${vp.name}) must have 0 inline <style>`);
      assert.equal(st.running, false, `Studio (${vp.name}) must sleep at idle`);
      assert.equal(st.canvases, 0, `Studio (${vp.name}) must have 0 idle canvases`);
      assert.ok(st.overflow <= 1, `Studio (${vp.name}) overflow ${st.overflow}px > 1px`);
      session.assertNoErrors(`studio-smoke-${vp.name}`);
      out.realStudio[vp.name] = st;
    });
  }
  return out;
}

async function runAcceptanceMode({ chromeBin, baseUrl, artifactDir }) {
  const refButton = loadVerifiedReference("button");
  const refRadio = loadVerifiedReference("radio");
  const refServer = await startReferenceServer(refButton, refRadio);
  const candServer = await startCandidateServer(baseUrl);
  const report = {
    mode: "acceptance", seed: RNG_SEED, dt: DT,
    references: {
      button: { path: refButton.path, sha256: refButton.sha256, bytes: refButton.bytes, sourceUrl: refButton.sourceUrl },
      radio: { path: refRadio.path, sha256: refRadio.sha256, bytes: refRadio.bytes, sourceUrl: refRadio.sourceUrl },
    },
    discoveredProductionScripts: candServer.discoveredScripts,
    stageApiRequests: candServer.stageApiRequests,
    comparisons: [], sheets: [], functionalAndStudio: null,
  };

  try {
    const pairs = [
      { name: "action", specKind: "action", refPath: "/ref-action.html", candPath: "/candidate-action.html", candRole: "candidate-action" },
      { name: "choice-row-button", specKind: "radio", refPath: "/ref-radio.html", candPath: "/candidate-choice-button.html", candRole: "candidate-choice-button" },
      { name: "choice-row-radio", specKind: "radio", refPath: "/ref-radio.html", candPath: "/candidate-choice-radio.html", candRole: "candidate-choice-radio" },
    ];
    const refCache = new Map();
    const allFailures = [];

    for (const vp of VIEWPORTS) {
      for (const pair of pairs) {
        const refKey = `${pair.specKind}:${vp.name}`;
        let refRun = refCache.get(refKey);
        if (!refRun) {
          refRun = await captureRun({ chromeBin, url: `${refServer.url}${pair.refPath}`, specKind: pair.specKind, role: "reference", viewport: vp, artifactDir, sessionLabel: `ref-${pair.specKind}-${vp.name}`, enforceStrictCsp: false });
          refCache.set(refKey, refRun);
        }
        // Match action button dimensions to reference button so squash transform-origin produces identical corner geometry
        const sizeQuery = pair.specKind === "action" ? `?w=${refRun.controlBox.width.toFixed(3)}&h=${refRun.controlBox.height.toFixed(3)}` : "";
        try {
          const candRun = await captureRun({ chromeBin, url: `${candServer.url}${pair.candPath}${sizeQuery}`, specKind: pair.specKind, role: pair.candRole, viewport: vp, artifactDir, sessionLabel: `cand-${pair.name}-${vp.name}`, enforceStrictCsp: true });
          const evaluation = evaluateParity(refRun, candRun);
          const sheetPath = join(artifactDir, `sakuga-parity-${pair.name}-${vp.name}.png`);
          await renderPairedSheet({ chromeBin, refRun, candRun, evaluation, outPath: sheetPath, title: `${pair.name} vs authentic ${pair.specKind} (${vp.width}x${vp.height} dpr=1)` });
          evaluation.sheetPath = sheetPath;
          report.comparisons.push(evaluation);
          report.sheets.push(sheetPath);
          if (!evaluation.passed) allFailures.push(`[${pair.name}@${vp.name}] ${evaluation.failures.join("; ")}`);
        } catch (err) {
          const msg = err?.message || String(err);
          report.comparisons.push({ passed: false, specKind: pair.specKind, viewport: vp.name, candRole: pair.candRole, failures: [msg], beats: [] });
          allFailures.push(`[${pair.name}@${vp.name}] ${msg}`);
        }
      }
    }

    try {
      report.functionalAndStudio = await runFunctionalAndStudioChecks({ chromeBin, candidateUrl: candServer.url, baseUrl, artifactDir });
    } catch (err) {
      const msg = err?.message || String(err);
      report.functionalAndStudio = { passed: false, error: msg };
      allFailures.push(`[functional-studio] ${msg}`);
    }

    if (candServer.stageApiRequests.length > 0) {
      allFailures.push(`[stage-network] Component-only stage issued Studio API requests: ${JSON.stringify(candServer.stageApiRequests)}`);
    }

    const metricsPath = join(artifactDir, "sakuga-visual-acceptance-metrics.json");
    mkdirSync(artifactDir, { recursive: true });
    writeFileSync(metricsPath, JSON.stringify(report, null, 2), "utf8");
    console.log(`METRICS_JSON=${metricsPath}`);
    for (const s of report.sheets) console.log(`PAIR_SHEET=${s}`);
    if (allFailures.length) throw new Error(`Visual acceptance failed:\n- ${allFailures.join("\n- ")}`);
    console.log("SAKUGA_VISUAL_ACCEPTANCE_OK");
  } finally {
    await refServer.close();
    await candServer.close();
  }
}

async function runNegativeControlMode({ chromeBin, artifactDir }) {
  const refButton = loadVerifiedReference("button");
  const refRadio = loadVerifiedReference("radio");
  const refServer = await startReferenceServer(refButton, refRadio);
  const report = { mode: "negative-control", seed: RNG_SEED, dt: DT, selfParity: [], negativeControls: [], sheets: [] };

  try {
    const refCache = new Map();
    for (const vp of VIEWPORTS) {
      for (const specKind of ["action", "radio"]) {
        const url = `${refServer.url}${specKind === "action" ? "/ref-action.html" : "/ref-radio.html"}`;
        const runA = await captureRun({ chromeBin, url, specKind, role: "reference", viewport: vp, artifactDir, sessionLabel: `selfA-${specKind}-${vp.name}`, enforceStrictCsp: false });
        const runB = await captureRun({ chromeBin, url, specKind, role: "reference", viewport: vp, artifactDir, sessionLabel: `selfB-${specKind}-${vp.name}`, enforceStrictCsp: false });
        refCache.set(`${specKind}:${vp.name}`, runA);
        const ev = evaluateParity(runA, runB);
        const sheetPath = join(artifactDir, `sakuga-self-parity-${specKind}-${vp.name}.png`);
        await renderPairedSheet({ chromeBin, refRun: runA, candRun: runB, evaluation: ev, outPath: sheetPath, title: `SELF-PARITY authentic ${specKind} (${vp.width}x${vp.height})` });
        ev.sheetPath = sheetPath;
        report.selfParity.push(ev);
        report.sheets.push(sheetPath);
        assert.equal(ev.passed, true, `Self-parity ${specKind}@${vp.name} failed: ${ev.failures.join("; ")}`);
      }
    }

    const defects = [
      { name: "action-omitted", specKind: "action", path: "/ref-action.html?defect=omitted" },
      { name: "action-delayed", specKind: "action", path: "/ref-action.html?defect=delayed" },
      { name: "action-wrong-color-shifted", specKind: "action", path: "/ref-action.html?defect=wrong-color-shifted" },
      { name: "radio-omitted", specKind: "radio", path: "/ref-radio.html?defect=omitted" },
      { name: "radio-delayed", specKind: "radio", path: "/ref-radio.html?defect=delayed" },
      { name: "radio-palette-mismatch", specKind: "radio", path: "/ref-radio.html?defect=palette-mismatch" },
      { name: "radio-missing-late-smoke-lettering", specKind: "radio", path: "/ref-radio.html?defect=missing-late-radio" },
    ];
    for (const d of defects) {
      const badRun = await captureRun({ chromeBin, url: `${refServer.url}${d.path}`, specKind: d.specKind, role: "reference", viewport: VIEWPORTS[0], artifactDir, sessionLabel: `neg-${d.name}`, enforceStrictCsp: false });
      const ev = evaluateParity(refCache.get(`${d.specKind}:1440`), badRun);
      assert.equal(ev.passed, false, `Negative control '${d.name}' FALSELY PASSED!`);
      report.negativeControls.push({ name: d.name, rejectedAsExpected: true, failureCount: ev.failures.length, sampleFailures: ev.failures.slice(0, 4) });
    }

    const metricsPath = join(artifactDir, "sakuga-negative-control-metrics.json");
    mkdirSync(artifactDir, { recursive: true });
    writeFileSync(metricsPath, JSON.stringify(report, null, 2), "utf8");
    console.log(`NEGATIVE_CONTROL_METRICS_JSON=${metricsPath}`);
    for (const s of report.sheets) console.log(`SELF_PARITY_SHEET=${s}`);
    console.log("SAKUGA_NEGATIVE_CONTROL_OK");
  } finally {
    await refServer.close();
  }
}

const isMain = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const argv = process.argv.slice(2);
  const get = (k, d = "") => { const i = argv.indexOf(`--${k}`); return i >= 0 ? argv[i + 1] : d; };
  const opts = { mode: get("mode", "acceptance"), chromeBin: get("chrome"), baseUrl: get("base-url"), artifactDir: get("artifact-dir") };
  if (!opts.chromeBin || !opts.artifactDir || (opts.mode === "acceptance" && !opts.baseUrl)) {
    console.error("Usage: node sakuga_visual_acceptance.mjs --mode acceptance|negative-control --chrome <bin> --artifact-dir <dir> [--base-url <url>]");
    process.exit(2);
  }
  (opts.mode === "negative-control" ? runNegativeControlMode(opts) : runAcceptanceMode(opts)).catch((err) => {
    console.error(err);
    process.exit(1);
  });
}
