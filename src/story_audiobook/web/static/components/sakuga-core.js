/*
 * Sakuga VFX Shared Core for StoryAudiobook
 * Derived from Sakuga VFX (core.js)
 * Upstream: https://github.com/finktheartist/sakuga-vfx
 * Commit:   58e1fae697fde98957d4bdad21e9ae8184bed7bf
 *
 * MIT License
 *
 * Copyright (c) 2026 Justin Finkelman
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 *
 * StoryAudiobook local adaptations:
 * - Zero runtime inline <style> injection (strict `style-src 'self'` CSP): Shadow DOM
 *   controls load external `/assets/components/sakuga-controls.css` via `<link>`.
 * - Sleep-when-settled clock: idle controls register 0 RAF callbacks and 0 local canvases;
 *   instances call `wake()` on interaction and sleep immediately once springs settle.
 * - Unified engine exported identically as `window.SakugaFX` and `window.StoryAudiobookSakugaFX`.
 * - Top-layer `<dialog open>` overlay hosting so modal effects paint above dialogs.
 * - Strict `prefers-reduced-motion: reduce` (initial + live toggle snaps springs, cancels
 *   timers/RAF, and removes overlay + back canvases immediately).
 * - Safe no-op guards for Node test harnesses and missing browser APIs.
 */
(() => {
'use strict';
if (typeof window === 'undefined' || typeof document === 'undefined') return;
if (window.SakugaFX && window.StoryAudiobookSakugaFX === window.SakugaFX) return;

const TAU = Math.PI * 2;
const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const lerp = (a, b, t) => a + (b - a) * t;
const rnd = (a = 1, b) => (b === undefined ? Math.random() * a : a + Math.random() * (b - a));
const out = (t) => 1 - (1 - t) ** 3;
const inn = (t) => t * t * t;
const back = (t) => 1 + 2.70158 * (t - 1) ** 3 + 1.70158 * (t - 1) ** 2;

const DEFAULT_CONTROLS_CSS = '/assets/components/sakuga-controls.css';
const getControlsCssUrl = () => (
  typeof window.SAKUGA_CONTROLS_CSS_URL === 'string' && window.SAKUGA_CONTROLS_CSS_URL.trim()
    ? window.SAKUGA_CONTROLS_CSS_URL.trim()
    : DEFAULT_CONTROLS_CSS
);

const UPSTREAM_BASE_CSS = `:host{display:inline-block;position:relative;isolation:isolate;vertical-align:middle;color:var(--sk-ink);font:500 15px/1.4 -apple-system,BlinkMacSystemFont,"Inter","Segoe UI",system-ui,sans-serif;-webkit-tap-highlight-color:transparent}
:host([hidden]){display:none}*{box-sizing:border-box}button,input{font:inherit;color:inherit;-webkit-tap-highlight-color:transparent}
:focus-visible{outline:2.5px solid var(--sk-acc);outline-offset:3px}.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
canvas.back{position:absolute;left:-160px;top:-160px;width:calc(100% + 320px);height:calc(100% + 320px);pointer-events:none;z-index:-1}`;
const UPSTREAM_REDUCED_MOTION_CSS = `@media (prefers-reduced-motion:reduce){.btn.inv{background:var(--sk-card);color:var(--sk-ink);box-shadow:var(--sk-btn-sh)}button{transition:none}}`;
const staticSheetCache = new WeakMap();
let activeVendorSetupOwner = null;
let activePersistOwner = null;
let activeCompactProgressOwner = null;
let activeCompactSfxWrapped = false;
let suppressProgressFx = false;
let inCalmTimer = false;

function getStaticStyleSheet(ctor, staticCss) {
  if (typeof CSSStyleSheet !== 'function') return null;
  let sheet = staticSheetCache.get(ctor);
  if (!sheet) {
    sheet = new CSSStyleSheet();
    if (typeof sheet.replaceSync === 'function') {
      sheet.replaceSync(`${UPSTREAM_BASE_CSS}\n${staticCss}\n${UPSTREAM_REDUCED_MOTION_CSS}`);
    }
    staticSheetCache.set(ctor, sheet);
  }
  return sheet;
}

// A spring: overshoot and settle instead of stopping dead.
class Spring {
  constructor(x = 0, k = 300, d = 20) {
    this._x = x;
    this._v = 0;
    this._to = x;
    this.k = k;
    this.d = d;
    this._stepping = false;
    this._owner = activeVendorSetupOwner;
    if (this._owner) this._owner._trackedSprings.push(this);
  }
  get x() { return this._x; }
  set x(val) {
    this._x = val;
    if (this._owner && !this._stepping && !this.settled()) this._owner._wakeVendor();
  }
  get v() { return this._v; }
  set v(val) {
    this._v = val;
    if (this._owner && !this._stepping && !this.settled()) this._owner._wakeVendor();
  }
  get to() { return this._to; }
  set to(val) {
    const changed = this._to !== val;
    this._to = val;
    if (this._owner && !this._stepping && (changed || !this.settled())) this._owner._wakeVendor();
  }
  step(dt) {
    if (!(dt > 0)) return this._x;
    this._stepping = true;
    for (let n = Math.ceil(dt / 0.008), h = dt / n; n--;) {
      this._v += (-this.k * (this._x - this._to) - this.d * this._v) * h;
      this._x += this._v * h;
    }
    this._stepping = false;
    return this._x;
  }
  settled(epsX = 0.001, epsV = 0.01) {
    return Math.abs(this._x - this._to) < epsX && Math.abs(this._v) < epsV;
  }
  snap(target) {
    if (target !== undefined) this._to = target;
    this._x = this._to;
    this._v = 0;
    return this._x;
  }
}

// ───────── the palette (light studio theme harmonized with indigo/pink accents) ─────────
const P = {
  fill: '#ffffff',
  shade: '#c4b5fd',
  line: '#5d36fe',
  accent: '#ff5fa8',
  ink: '#1e193b',
  sfx: ['#1e193b', '#ffffff'],
};

const reduce = typeof window.matchMedia === 'function'
  ? window.matchMedia('(prefers-reduced-motion: reduce)')
  : null;
let calm = Boolean(reduce && reduce.matches);

// ───────── layers ─────────
let g = null;
let dpr = 1;
const front = { c: null, g: null, live: [], dirty: false, isFront: true };
const layers = [front];
const mountedInstances = new Set();

function canRender() {
  if (!document.body) return false;
  if (typeof window.requestAnimationFrame !== 'function') return false;
  if (typeof Path2D !== 'function') return false;
  return true;
}

function size() {
  const ratio = (typeof window.devicePixelRatio === 'number' && window.devicePixelRatio > 0)
    ? window.devicePixelRatio
    : 1;
  dpr = Math.min(2.5, ratio);
  if (front.c) {
    front.c.width = Math.max(1, Math.round((window.innerWidth || 0) * dpr));
    front.c.height = Math.max(1, Math.round((window.innerHeight || 0) * dpr));
  }
}

function resolveTopOpenDialog() {
  if (typeof document.querySelectorAll === 'function') {
    const dialogs = document.querySelectorAll('dialog[open]');
    if (dialogs && dialogs.length) {
      let topDialog = null;
      for (let i = dialogs.length - 1; i >= 0; i--) {
        const d = dialogs[i];
        if (!d || d.isConnected === false) continue;
        try {
          if (typeof d.matches === 'function' && d.matches(':modal')) {
            topDialog = d;
            break;
          }
        } catch (_err) {
          // Ignore environments without :modal selector support.
        }
        if (!topDialog) topDialog = d;
      }
      if (topDialog) return topDialog;
    }
  }
  return null;
}

function resolveOverlayHost() {
  return resolveTopOpenDialog() || document.body || null;
}

function attachCanvasToHost(canvas, host) {
  if (!canvas || !host || canvas.parentNode === host) return;
  if (typeof host.appendChild === 'function') {
    host.appendChild(canvas);
  } else if (typeof host.append === 'function') {
    host.append(canvas);
  }
  if (host.tagName === 'DIALOG' && typeof host.addEventListener === 'function') {
    host.addEventListener('close', syncOverlayParent, { once: true });
  }
}

function syncOverlayParent() {
  if (!front.c) return;
  const host = resolveOverlayHost();
  if (host) attachCanvasToHost(front.c, host);
}

function ensureFront() {
  if (front.c && front.g && front.c.isConnected !== false) {
    syncOverlayParent();
    return true;
  }
  if (!canRender()) return false;
  const canvas = document.createElement('canvas');
  if (!canvas || typeof canvas.getContext !== 'function') return false;
  const ctx = canvas.getContext('2d');
  if (!ctx) return false;
  canvas.className = 'sakuga-fx story-audiobook-sakuga-fx';
  canvas.setAttribute('aria-hidden', 'true');
  const host = resolveOverlayHost();
  if (!host) return false;
  attachCanvasToHost(canvas, host);
  front.c = canvas;
  front.g = ctx;
  size();
  return true;
}

if (typeof window.addEventListener === 'function') {
  window.addEventListener('resize', size);
}

function removeBackLayer(L) {
  if (!L || L === front) return;
  L.live = [];
  L.dirty = false;
  if (L.c && L.c.parentNode && typeof L.c.parentNode.removeChild === 'function') {
    L.c.parentNode.removeChild(L.c);
  }
  L.c = null;
  L.g = null;
  const idx = layers.indexOf(L);
  if (idx >= 0) layers.splice(idx, 1);
}

function ensureBackLayer(L) {
  if (!L || L === front) return false;
  if (L.c && L.g && L.c.isConnected !== false) {
    if (layers.indexOf(L) < 0) layers.push(L);
    return true;
  }
  const owner = L.owner;
  if (!owner || !owner.root || owner.isConnected === false) return false;
  const c = document.createElement('canvas');
  if (!c || typeof c.getContext !== 'function') return false;
  const ctx = c.getContext('2d');
  if (!ctx) return false;
  c.className = 'back';
  c.setAttribute('aria-hidden', 'true');
  if (typeof owner.root.prepend === 'function') {
    owner.root.prepend(c);
  } else if (typeof owner.root.insertBefore === 'function') {
    owner.root.insertBefore(c, owner.root.firstChild);
  }
  L.c = c;
  L.g = ctx;
  if (layers.indexOf(L) < 0) layers.push(L);
  return true;
}

function backLayer(canvas, owner = null) {
  if (!canvas || typeof canvas.getContext !== 'function') return null;
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  const L = { c: canvas, g: ctx, live: [], dirty: false, isFront: false, owner };
  layers.push(L);
  return L;
}

const add = (life, draw, L) => {
  let drawFn = draw;
  let compactRef = null;
  if (activeCompactProgressOwner && life !== Infinity) {
    const wrapped = vendorProgressAdapter.wrapCompactDraw(activeCompactProgressOwner, draw, {
      prePositioned: activeCompactSfxWrapped,
    });
    drawFn = wrapped.wrapped;
    compactRef = wrapped.entryRef;
  }
  const p = { t: 0, life, draw: drawFn };
  if (compactRef) compactRef.p = p;
  if (calm || inCalmTimer || suppressProgressFx) return p;
  L = L || front;
  if (L === front) {
    if (!ensureFront()) return p;
  } else if (!ensureBackLayer(L)) {
    return p;
  }
  if (!L.c || !L.g) return p;
  L.live.push(p);
  start();
  return p;
};

const persist = (draw, layer) => {
  if (activePersistOwner && vendorProgressAdapter.matches(activePersistOwner)) {
    const p = { t: 0, life: Infinity, draw, dead: false, _managed: true, _owner: activePersistOwner };
    activePersistOwner._persistEntry = p;
    return p;
  }
  return add(Infinity, draw, layer);
};

function tick(dt) {
  const sx = window.scrollX || 0;
  const sy = window.scrollY || 0;
  const snapshot = layers.slice();
  for (const L of snapshot) {
    if (!L.c || !L.g) continue;
    if (!L.live.length && !L.dirty) {
      if (L === front) syncOverlayParent();
      continue;
    }
    let ox = sx;
    let oy = sy;
    if (L !== front) {
      if (!L.c.isConnected) {
        removeBackLayer(L);
        continue;
      }
      const r = L.c.getBoundingClientRect();
      const w = Math.max(1, Math.round(r.width * dpr));
      const h = Math.max(1, Math.round(r.height * dpr));
      if (L.c.width !== w) L.c.width = w;
      if (L.c.height !== h) L.c.height = h;
      ox += r.left;
      oy += r.top;
    } else {
      syncOverlayParent();
    }
    g = L.g;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, L.c.width / dpr, L.c.height / dpr);
    g.translate(-ox, -oy);
    g.lineJoin = g.lineCap = 'round';
    L.live = L.live.filter((p) => !p.dead && (p.t += dt) < p.life);
    for (const p of L.live) {
      g.save();
      p.draw(p.t / p.life, p.t, dt);
      g.restore();
    }
    L.dirty = L.live.length > 0;
    if (!L.dirty) {
      if (L !== front && L.owner) {
        removeBackLayer(L);
      } else if (L === front) {
        syncOverlayParent();
      }
    }
  }
}

// ───────── the clock (sleep-when-settled) ─────────
let now = 0;
let last = 0;
let running = false;
let rafId = 0;
let isPaused = false;
let advanceStepId = 0;
let inAdvanceStep = false;
const frames = new Set();
const timers = [];

function nowMs() {
  return (typeof performance !== 'undefined' && typeof performance.now === 'function')
    ? performance.now()
    : Date.now();
}

function hasPendingWork() {
  return frames.size > 0 || timers.length > 0 || layers.some((L) => L.live.length > 0 || L.dirty);
}

const later = (ms, f) => {
  if (typeof f !== 'function') return;
  if (calm) {
    if (typeof window.setTimeout === 'function') {
      window.setTimeout(() => {
        const prev = inCalmTimer;
        inCalmTimer = true;
        try {
          f();
        } catch (_err) {
          // Never break reduced-motion cleanup callbacks.
        } finally {
          inCalmTimer = prev;
        }
      }, Math.max(0, Number(ms) || 0));
    }
    return;
  }
  if (!canRender()) return;
  timers.push({ at: now + ms / 1000, f });
  start();
};

function advance(dt) {
  advanceStepId += 1;
  const prevInStep = inAdvanceStep;
  inAdvanceStep = true;
  try {
    now += dt;
    const due = timers.filter((q) => q.at <= now).sort((a, b) => a.at - b.at);
    if (due.length) {
      for (const q of due) {
        const idx = timers.indexOf(q);
        if (idx >= 0) timers.splice(idx, 1);
      }
    }
    for (const q of due) q.f();
    for (const f of Array.from(frames)) {
      const keep = f(dt);
      if (keep === false) frames.delete(f);
    }
    tick(dt);
  } finally {
    inAdvanceStep = prevInStep;
  }
}

function stop() {
  if (rafId && typeof window.cancelAnimationFrame === 'function') {
    window.cancelAnimationFrame(rafId);
  }
  rafId = 0;
  running = false;
}

function clear(removeCanvas = false) {
  timers.length = 0;
  frames.clear();
  for (const L of layers.slice()) {
    if (L !== front) {
      if (removeCanvas) {
        removeBackLayer(L);
      } else {
        L.live = [];
        L.dirty = false;
        if (L.g && L.c) {
          L.g.setTransform(dpr, 0, 0, dpr, 0, 0);
          L.g.clearRect(0, 0, L.c.width / dpr, L.c.height / dpr);
        }
      }
    } else {
      L.live = [];
      L.dirty = false;
      if (L.g && L.c) {
        L.g.setTransform(dpr, 0, 0, dpr, 0, 0);
        L.g.clearRect(0, 0, L.c.width / dpr, L.c.height / dpr);
      }
    }
  }
  stop();
  if (removeCanvas && front.c) {
    if (front.c.parentNode && typeof front.c.parentNode.removeChild === 'function') {
      front.c.parentNode.removeChild(front.c);
    }
    front.c = null;
    front.g = null;
  }
}

function loop(ms) {
  if (!running) return;
  rafId = 0;
  if (calm) {
    snapAllInstances();
    clear(true);
    return;
  }
  if (isPaused) {
    running = false;
    return;
  }
  const dt = clamp((ms - last) / 1000, 0, 0.034);
  last = ms;
  advance(dt);
  if (!hasPendingWork()) {
    running = false;
    return;
  }
  rafId = window.requestAnimationFrame(loop);
}

function start() {
  if (running || calm || isPaused || !canRender()) return;
  running = true;
  last = nowMs();
  rafId = window.requestAnimationFrame(loop);
}

function snapAllInstances() {
  for (const inst of mountedInstances) {
    try {
      if (typeof inst.onReducedMotion === 'function') inst.onReducedMotion();
    } catch (_err) {
      // Never break cleanup on a component hook error.
    }
  }
}

function handleReducedMotionChange(event) {
  const nextCalm = Boolean(event && event.matches);
  const prevCalm = calm;
  calm = nextCalm;
  if (calm) {
    snapAllInstances();
    clear(true);
  } else if (prevCalm) {
    for (const inst of mountedInstances) {
      try {
        if (vendorToastAdapter.matches(inst)) {
          vendorToastAdapter.onResumeMotion(inst);
        } else if (vendorProgressAdapter.matches(inst)) {
          vendorProgressAdapter.onResumeMotion(inst);
        }
      } catch (_err) {
        // Never break preference change on a component hook error.
      }
    }
  }
}

if (reduce) {
  if (typeof reduce.addEventListener === 'function') {
    reduce.addEventListener('change', handleReducedMotionChange);
  } else if (typeof reduce.addListener === 'function') {
    reduce.addListener(handleReducedMotionChange);
  }
}

// ───────── the effects (2 flat tones + 1 outline, shrink/thin out, never fade) ─────────
function blob(cs, lw = 1.5, _, { lx = -1, arcs = false, deep = 1, line = P.line, shade = P.shade, fill = P.fill } = {}) {
  const u = new Path2D();
  for (const [x, y, r] of cs) if (r > 0.3) { u.moveTo(x + r, y); u.arc(x, y, r, 0, TAU); }
  g.save(); g.lineWidth = lw * 2; g.strokeStyle = line; g.stroke(u); g.restore();
  g.save(); g.clip(u); g.fillStyle = shade; g.fillRect(-1e4, -1e4, 2e4, 2e4);
  const r = cs[0] ? cs[0][2] : 8;
  g.save(); g.translate(lx * r * 0.2 * deep, -r * 0.26 * deep); g.fillStyle = fill; g.fill(u); g.restore();
  if (arcs) {
    g.strokeStyle = line; g.lineWidth = lw * 0.75; g.beginPath();
    for (const [x, y, rr] of cs) if (rr > 3) {
      g.moveTo(x + Math.cos(-2.7) * rr, y + Math.sin(-2.7) * rr);
      g.arc(x, y, rr, -2.7, -0.5);
    }
    g.stroke();
  }
  g.restore();
}

function shape(path, lw = 1.5, off = 3, fill = P.fill, line = P.line, shade = P.shade) {
  g.save(); g.lineWidth = lw * 2; g.strokeStyle = line; g.stroke(path); g.restore();
  g.save(); g.clip(path); g.fillStyle = shade; g.fillRect(-1e4, -1e4, 2e4, 2e4);
  g.translate(-off * 0.7, -off); g.fillStyle = fill; g.fill(path); g.restore();
}

function puff(x, y, { n = 5, size = 13, vx = 0, vy = -18, life = 0.8, spread = 1, layer, line = P.line, shade = P.shade, fill = P.fill } = {}) {
  const lobes = Array.from({ length: n }, (_, i) => ({
    a: (i / n) * TAU + rnd(0.6),
    d: rnd(0.25, 0.9) * size * spread,
    r: rnd(0.55, 1) * size,
    ph: rnd(TAU),
    sp: rnd(0.6, 1.3),
  }));
  lobes.unshift({ a: 0, d: 0, r: size, ph: 0, sp: 1 });
  add(life, (k, t) => {
    const grow = back(clamp(t / 0.22));
    const die = 1 - inn(clamp((k - 0.55) / 0.45));
    const px = x + vx * out(k) * life;
    const py = y + vy * out(k) * life;
    blob(lobes.map((l) => [
      px + Math.cos(l.a + t * 0.9 * l.sp) * l.d * (0.5 + out(k) * 0.9),
      py + Math.sin(l.a + t * 0.9 * l.sp) * l.d * (0.5 + out(k) * 0.9) - out(k) * 5 * l.sp,
      l.r * grow * die * (1 + Math.sin(t * 9 + l.ph) * 0.05),
    ]), 1.5, true, { lx: 0.5, arcs: size > 6.5, deep: 1.5, line, shade, fill });
  }, layer);
}

function burst(x, y, { r = 44, spikes = 13, life = 0.34, layer, accent = P.accent, shade = P.shade, line = P.line, fill = P.fill } = {}) {
  const j = Array.from({ length: spikes * 2 }, (_, i) => (i % 2 ? rnd(0.34, 0.5) : rnd(0.75, 1.15)));
  const rot = rnd(TAU);
  const pins = Array.from({ length: 8 }, (_, i) => ({ a: i / 8 * TAU + rnd(0.5), l: rnd(1.25, 1.75), w: rnd(0.03, 0.055) }));
  const star = (R, turn, inner = 1) => {
    const p = new Path2D();
    j.forEach((m, i) => {
      const a = rot + turn + (i / j.length) * TAU;
      const rr = R * (i % 2 ? m * inner : m);
      p[i ? 'lineTo' : 'moveTo'](x + Math.cos(a) * rr, y + Math.sin(a) * rr);
    });
    p.closePath();
    return p;
  };
  add(life, (k) => {
    const R = r * out(clamp(k / 0.3));
    const hollow = 1 + inn(clamp((k - 0.35) / 0.65)) * 1.3;
    const r0 = R * 0.6 * Math.min(1.9, hollow);
    g.save();
    g.fillStyle = accent;
    g.beginPath();
    for (const n of pins) {
      const l = R * n.l;
      if (l <= r0) continue;
      g.moveTo(x + Math.cos(n.a - n.w) * r0, y + Math.sin(n.a - n.w) * r0);
      g.lineTo(x + Math.cos(n.a) * l, y + Math.sin(n.a) * l);
      g.lineTo(x + Math.cos(n.a + n.w) * r0, y + Math.sin(n.a + n.w) * r0);
    }
    g.fill();
    g.restore();
    const big = star(R * 1.16, 0.19, hollow);
    g.save(); g.fillStyle = shade; g.fill(big); g.strokeStyle = line; g.lineWidth = 1.2; g.stroke(big); g.restore();
    shape(star(R * 0.84, 0, hollow), 1.4, 3, fill, line, shade);
  }, layer);
}

function shards(x, y, { n = 7, speed = 190, size = 5, life = 0.75, dir = -Math.PI / 2, arc = Math.PI, grav = 420, layer, fill = P.fill, shade = P.shade, line = P.line } = {}) {
  for (let i = 0; i < n; i++) {
    const a = dir + rnd(-arc, arc) / 2;
    const v = speed * rnd(0.5, 1.15);
    const s = size * rnd(0.6, 1.4);
    const spin = rnd(-7, 7);
    const pts = [[-1.4, 0.1], [-0.6, -0.7], [1.2, -0.45], [1.5, 0.15], [0.4, 0.75]].map(([px, py]) => [px * rnd(0.8, 1.2), py * rnd(0.8, 1.2)]);
    add(life * rnd(0.7, 1), (k, t) => {
      const px = x + Math.cos(a) * v * t;
      const py = y + Math.sin(a) * v * t + grav * t * t;
      const sc = s * (1 - inn(clamp((k - 0.6) / 0.4)));
      g.translate(px, py);
      g.rotate(spin * t + a);
      const p = new Path2D();
      pts.forEach(([u, w], q) => p[q ? 'lineTo' : 'moveTo'](u * sc, w * sc));
      p.closePath();
      shape(p, 1.1, sc * 0.45, fill, line, shade);
      if (sc > 2.5) {
        g.strokeStyle = line; g.lineWidth = 0.9; g.beginPath();
        g.moveTo(pts[1][0] * sc, pts[1][1] * sc);
        g.lineTo(pts[4][0] * sc, pts[4][1] * sc);
        g.stroke();
      }
    }, layer);
  }
}

function ring(x, y, { rx = 40, ry = 12, life = 0.5, w = 5, layer, col = P.fill, line = P.line } = {}) {
  add(life, (k) => {
    const s = out(k);
    const lw = w * (1 - k);
    g.beginPath();
    g.ellipse(x, y, rx * (0.3 + s), ry * (0.3 + s), 0, 0, TAU);
    g.strokeStyle = line; g.lineWidth = lw + 2.4; g.stroke();
    g.strokeStyle = col; g.lineWidth = lw;
    if (lw > 0.3) g.stroke();
  }, layer);
}

function splash(x, y, { w = 34, h = 26, life = 0.7, layer } = {}) {
  const n = 7;
  const ts = Array.from({ length: n }, (_, i) => ({
    u: i / (n - 1) - 0.5,
    h: h * rnd(0.55, 1.1) * (1 - Math.abs(i / (n - 1) - 0.5) * 0.7),
    lean: rnd(-0.4, 0.4),
    d: rnd(0, 0.14),
  }));
  add(life, (k) => {
    const p = new Path2D();
    const tips = [];
    p.moveTo(x - w * 0.62, y);
    ts.forEach((s) => {
      const kk = clamp((k - s.d) / 0.8);
      const up = Math.sin(kk * Math.PI) * s.h * (1 - kk * 0.25);
      const bx = x + s.u * w;
      const half = w / n * 0.62;
      const tx = bx + (s.u * 1.6 + s.lean) * up * 0.5;
      tips.push([tx, y - up, up]);
      p.quadraticCurveTo(bx - half, y - up * 0.25, tx, y - up);
      p.quadraticCurveTo(bx + half * 0.5, y - up * 0.3, bx + half, y);
    });
    p.lineTo(x + w * 0.62, y);
    p.closePath();
    g.save(); g.lineWidth = 2.8; g.strokeStyle = P.line; g.stroke(p); g.restore();
    g.fillStyle = P.shade; g.fill(p);
    g.save(); g.clip(p); g.fillStyle = P.fill;
    for (const [tx, ty, up] of tips) if (up > 4) {
      g.beginPath(); g.ellipse(tx, ty + up * 0.2, up * 0.2 + 1.4, up * 0.34, 0, 0, TAU); g.fill();
    }
    g.restore();
  }, layer);
  for (let i = 0; i < 7; i++) {
    const a = -Math.PI / 2 + rnd(-1.1, 1.1);
    const v = rnd(100, 210);
    const r0 = rnd(2, 4);
    add(life * rnd(0.8, 1.15), (k, t) => {
      const px = x + Math.cos(a) * v * t;
      const py = y - 6 + Math.sin(a) * v * t + 520 * t * t;
      const r = r0 * (1 - inn(clamp((k - 0.6) / 0.4)));
      const ang = Math.atan2(Math.sin(a) * v + 1040 * t, Math.cos(a) * v);
      const d = new Path2D();
      g.translate(px, py); g.rotate(ang);
      d.moveTo(-r * 2.6, 0);
      d.quadraticCurveTo(-r * 0.6, -r * 1.05, r * 0.5, -r * 0.9);
      d.arc(r * 0.4, 0, r * 0.95, -1.4, 1.4);
      d.quadraticCurveTo(-r * 0.6, r * 1.05, -r * 2.6, 0);
      if (r > 0.5) shape(d, 1, r * 0.5);
    }, layer);
  }
}

function slash(x, y, { len = 110, ang = -0.5, life = 0.42, thick = 15, col, layer } = {}) {
  const R = len * 0.9;
  const cx = x - Math.cos(ang - Math.PI / 2) * R * 0.86;
  const cy = y - Math.sin(ang - Math.PI / 2) * R * 0.86;
  const a0 = ang - Math.PI / 2 - 0.62;
  const sweep = 1.24;
  const c = col || P.accent;
  add(life, (k) => {
    const head = out(clamp(k / 0.42));
    const tail = inn(clamp((k - 0.22) / 0.78));
    if (head - tail < 0.01) return;
    const cres = (T) => {
      const p = new Path2D();
      const N = 26;
      for (let i = 0; i <= N; i++) {
        const u = lerp(tail, head, i / N);
        const a = a0 + sweep * u;
        p[i ? 'lineTo' : 'moveTo'](cx + Math.cos(a) * R, cy + Math.sin(a) * R);
      }
      for (let i = N; i >= 0; i--) {
        const q = i / N;
        const u = lerp(tail, head, q);
        const a = a0 + sweep * u;
        const rr = R - T * Math.sin(q * Math.PI) ** 0.7;
        p.lineTo(cx + Math.cos(a) * rr, cy + Math.sin(a) * rr);
      }
      p.closePath();
      return p;
    };
    g.save(); g.fillStyle = c; g.fill(cres(thick)); g.restore();
    g.fillStyle = P.fill; g.fill(cres(thick * 0.42));
    g.strokeStyle = P.line; g.lineWidth = 1.3; g.stroke(cres(thick));
  }, layer);
}

function lines(x, y, { n = 7, dir = Math.PI, len = 46, spread = 26, life = 0.3, layer, col = P.line } = {}) {
  for (let i = 0; i < n; i++) {
    const o = rnd(-spread, spread);
    const l = len * rnd(0.5, 1.3);
    const d = rnd(0, 0.25);
    const w = rnd(1, 2.6);
    add(life, (k) => {
      const kk = clamp((k - d) / (1 - d));
      const a = out(kk);
      const b = inn(kk);
      const px = x - Math.sin(dir) * o;
      const py = y + Math.cos(dir) * o;
      g.strokeStyle = col; g.lineWidth = w * (1 - b); g.beginPath();
      g.moveTo(px + Math.cos(dir) * l * b * 1.4, py + Math.sin(dir) * l * b * 1.4);
      g.lineTo(px + Math.cos(dir) * l * (0.2 + a * 1.2), py + Math.sin(dir) * l * (0.2 + a * 1.2));
      if (kk > 0) g.stroke();
    }, layer);
  }
}

function ticks(x, y, { n = 3, r = 16, len = 9, dir = -0.9, life = 0.4, fan = 0.42, col = P.accent, layer } = {}) {
  add(life, (k) => {
    const a = out(clamp(k / 0.5));
    const b = inn(clamp((k - 0.4) / 0.6));
    g.save(); g.fillStyle = col; g.beginPath();
    for (let i = 0; i < n; i++) {
      const an = dir + (i - (n - 1) / 2) * fan;
      const r0 = r + len * b * 1.25;
      const r1 = r + len * a * 1.25;
      const hw = 0.07 + 2.2 / (r1 + 8);
      if (r1 - r0 < 0.6) continue;
      g.moveTo(x + Math.cos(an) * r0, y + Math.sin(an) * r0);
      g.lineTo(x + Math.cos(an - hw) * r1, y + Math.sin(an - hw) * r1);
      g.lineTo(x + Math.cos(an + hw) * r1, y + Math.sin(an + hw) * r1);
      g.closePath();
    }
    g.fill(); g.restore();
  }, layer);
}

function donut(x, y, { r = 20, vx = 30, vy = -50, life = 1, tilt = -0.25, layer } = {}) {
  const ph = rnd(TAU);
  add(life, (k, t) => {
    const s = back(clamp(t / 0.22)) * (1 - inn(clamp((k - 0.6) / 0.4)));
    const px = x + vx * out(k) * life;
    const py = y + vy * out(k) * life;
    const hole = 0.42 + 0.22 * k;
    const p = new Path2D();
    if (s < 0.03) return;
    for (const [m, bump] of [[1, 0.09], [hole, 0.05]]) {
      for (let i = 0; i <= 48; i++) {
        const a = i / 48 * TAU;
        const rr = r * s * m * (1 + bump * Math.sin(a * 9 + ph + t * 2));
        const ex = Math.cos(a) * rr;
        const ey = Math.sin(a) * rr * 0.52;
        p[i ? 'lineTo' : 'moveTo'](
          px + ex * Math.cos(tilt) - ey * Math.sin(tilt),
          py + ex * Math.sin(tilt) + ey * Math.cos(tilt)
        );
      }
    }
    g.save(); g.lineWidth = 3; g.strokeStyle = P.line; g.stroke(p); g.restore();
    g.save(); g.clip(p, 'evenodd'); g.fillStyle = P.shade; g.fillRect(-1e4, -1e4, 2e4, 2e4);
    g.translate(r * 0.06, -r * 0.2); g.fillStyle = P.fill; g.fill(p, 'evenodd'); g.restore();
  }, layer);
}

function wob(x, y, { dir = 1, r = 16, life = 0.45, layer } = {}) {
  add(life, (k) => {
    g.strokeStyle = P.line; g.lineWidth = 2.2 * (1 - k);
    if (g.lineWidth < 0.2) return;
    g.beginPath();
    for (const d of [0, 7]) {
      const rr = r + d + out(k) * 8;
      const c = dir > 0 ? 0 : Math.PI;
      g.moveTo(x - dir * r + Math.cos(c - 0.45) * rr, y + Math.sin(c - 0.45) * rr);
      g.arc(x - dir * r, y, rr, c - 0.45, c + 0.45);
    }
    g.stroke();
  }, layer);
}

function kira(x, y, { r = 9, life = 0.6, col, edge, layer } = {}) {
  add(life, (k, t) => {
    const s = r * Math.sin(k * Math.PI) ** 0.6;
    const q = s * 0.16;
    const p = new Path2D();
    g.translate(x, y);
    g.rotate(Math.sin(t * 3) * 0.2);
    p.moveTo(0, -s);
    p.quadraticCurveTo(q, -q, s * 0.7, 0);
    p.quadraticCurveTo(q, q, 0, s);
    p.quadraticCurveTo(-q, q, -s * 0.7, 0);
    p.quadraticCurveTo(-q, -q, 0, -s);
    g.save(); g.fillStyle = col || P.fill; g.fill(p); g.restore();
    g.strokeStyle = edge || P.accent; g.lineWidth = 2; g.stroke(p);
  }, layer);
}

// ───────── the lettering (upstream traced paths) ─────────
const WORDS = {"don":[520,297,"M3 290C4 287 6 283 7 281C9 277 18 252 19 248C20 246 19 246 15 250C13 253 11 255 11 254C12 253 15 242 19 230C24 218 30 195 34 180C38 165 43 144 46 133C49 122 51 113 51 113C50 113 50 110 51 107C52 104 52 98 52 94C53 86 57 69 63 54C69 41 69 40 70 41C71 42 72 42 74 40L76 38L75 40C75 43 76 42 85 34C90 28 94 24 95 24C95 24 94 27 92 30C87 40 88 40 100 28C106 22 111 18 111 18C111 18 110 20 109 22C107 28 108 28 114 23C123 15 124 15 122 19C120 21 120 22 121 21C124 20 132 14 136 10C141 5 141 5 136 14C132 23 132 23 135 23C136 22 136 22 135 24C133 29 131 36 132 36C132 36 133 35 135 34C136 32 138 31 138 31C138 31 136 39 132 48C123 71 97 147 98 148C98 148 101 147 105 145C108 144 116 141 122 138C128 136 141 131 150 128C179 117 232 98 234 98C235 98 233 101 229 104C226 108 223 111 223 111C224 111 222 114 219 117C213 124 213 124 216 123C218 123 218 124 214 128C209 133 205 139 204 142C203 143 203 143 205 142C208 140 208 141 204 147C201 150 200 152 201 152C204 151 203 152 197 159C193 163 192 166 194 166C196 166 192 169 182 173C176 175 172 177 170 176C169 176 166 177 163 178C157 180 144 185 143 185C143 185 143 184 144 184C144 183 144 183 143 183C142 183 137 185 132 186C122 189 99 198 90 201L85 204L80 216C73 232 61 258 59 261C57 263 57 263 58 258L58 252L55 255C54 256 52 259 51 260C50 261 49 262 50 261C51 258 48 261 43 267C37 274 36 274 39 268C40 265 41 262 41 262C41 261 36 266 29 273C23 280 18 285 17 285C17 284 18 282 19 279C23 271 22 272 14 281C10 286 5 291 4 292L1 296L3 290ZM223 274C222 274 221 273 220 273C219 273 218 272 218 271C218 266 214 260 212 260C211 261 210 260 210 258C208 251 208 247 208 247C208 246 208 246 207 246C207 246 206 243 207 239C207 234 207 232 206 232C205 233 205 232 206 227C207 225 210 222 214 218C222 213 223 212 220 217C218 221 220 220 233 211C244 203 247 201 243 205C242 207 241 208 241 208C242 210 296 172 333 144C343 137 352 131 353 130C356 129 382 110 397 98C403 94 408 90 408 90C408 91 403 99 397 107C393 112 393 116 396 111C397 111 398 110 398 110C398 111 394 116 390 122C379 135 379 136 382 134C384 133 384 133 383 134C379 140 373 148 372 149C371 151 371 151 381 143C385 140 388 138 389 138C389 138 386 142 382 147C378 151 375 155 375 156C377 158 353 182 344 189C342 191 332 199 323 206C304 222 280 241 277 242C276 242 273 244 269 247C259 255 226 276 225 276C225 276 224 275 223 274ZM373 264C372 264 372 263 372 262C372 261 371 259 370 259C369 257 369 257 370 252C373 244 372 243 370 246C366 249 366 248 369 243C373 237 378 226 378 225C378 222 386 217 398 211C411 204 415 202 413 204C412 205 412 206 412 207C413 207 429 203 432 202C434 201 435 200 429 212C425 222 425 222 432 217C436 214 436 214 428 226C424 231 420 238 418 242L414 249L403 255C397 258 391 261 389 263C384 266 384 266 385 263C385 261 383 261 378 264C375 265 374 265 373 264ZM392 199C392 196 438 54 441 46C444 41 453 28 458 23C463 18 463 18 462 21C461 23 460 25 459 27L458 29L461 27C462 26 467 22 470 19C477 13 477 13 473 21C471 24 470 27 470 27C471 27 476 24 483 20C496 12 497 11 495 14C491 17 494 16 505 9C512 5 517 2 517 2C518 2 515 6 512 10C507 17 500 29 502 29C502 29 504 28 506 26C509 25 511 23 512 23C514 22 514 21 507 32C499 44 497 49 502 44C505 41 504 44 498 55C488 70 483 79 477 92C473 98 470 103 470 104C467 107 455 132 456 131C460 128 459 131 450 145C446 153 438 166 434 174C425 190 425 191 426 184L426 179L420 184C416 188 412 191 411 193C409 196 408 194 410 189C411 185 410 185 405 191C403 193 401 195 401 194C402 191 401 192 396 196C394 199 392 200 392 199ZM226 147C228 140 228 140 226 141C225 141 225 140 227 136C232 128 235 122 234 121C234 120 235 118 237 115C245 103 245 103 242 104C241 105 241 104 244 102C250 96 260 88 264 87C268 86 282 87 281 88C281 89 283 89 285 89C287 89 289 90 289 90C289 91 294 92 299 94C304 95 309 96 309 97C310 98 319 102 325 102C331 103 331 103 326 108C325 110 323 113 323 113C323 114 320 118 316 121C312 125 309 129 309 129C310 129 307 132 304 136L299 142L290 142C279 141 265 142 245 148C235 150 226 152 225 153L223 153L226 147ZM133 121C133 103 157 28 160 39C160 41 161 41 166 35C173 28 174 28 173 32C171 36 172 36 180 32C184 30 188 28 188 29C189 29 192 28 195 26C201 22 202 22 199 29C197 31 196 36 195 39C192 46 167 99 165 101C164 102 164 102 164 100C164 99 163 100 158 104C153 109 153 109 153 107L153 104L149 107C147 108 143 112 139 116C136 120 133 122 133 121ZM180 104C180 97 192 64 203 43C210 29 220 16 218 22L218 25L225 21C231 16 233 15 231 18C226 25 230 23 245 13C251 10 255 7 255 8C255 8 253 12 251 15C246 22 245 25 248 22C251 20 250 22 246 30C241 38 240 39 243 38C245 37 245 36 228 62C212 85 208 91 209 87C209 85 208 84 207 86C206 86 204 88 202 90L198 93L199 90C200 87 198 88 188 98C184 102 180 105 180 104Z"],"gogo":[520,288,"M1 284C1 281 1 274 1 268L2 257L15 253C22 250 32 247 37 246C42 245 46 244 46 243C47 243 50 217 49 216C48 215 31 222 19 228C4 235 6 235 6 231C7 229 7 229 6 229C4 230 4 231 6 220C8 215 9 208 10 206C10 202 10 201 13 201C15 200 24 197 34 194C43 190 51 187 52 187C52 187 52 189 52 192C52 198 53 199 60 196C66 193 79 190 80 190C80 191 79 198 77 207C73 225 70 242 70 254C69 263 72 261 44 270C28 275 18 279 1 288C0 288 0 286 1 284ZM84 281C84 280 85 273 87 263C88 254 89 245 89 243L88 239L102 234C109 232 122 228 129 226C136 224 143 222 143 222C143 221 149 189 149 187C149 185 148 186 133 192C119 197 105 204 97 209L93 211L93 207C94 203 94 202 93 203C91 203 91 202 93 198C98 186 102 173 102 169C102 167 103 166 103 166C109 164 125 159 137 154C145 151 151 149 152 149C152 149 153 152 154 156C154 160 154 163 155 163C155 163 159 161 164 159C171 156 190 152 191 153C191 153 189 164 185 178C179 205 174 231 174 240L174 245L163 248C157 250 148 253 142 255C131 258 101 271 90 278C85 281 84 281 84 281ZM191 269C191 268 192 260 193 251C195 241 196 230 196 225L196 217L200 216C203 215 217 211 233 206C249 200 263 196 265 196C267 195 268 194 269 194C269 193 276 149 276 148C275 147 241 160 230 166C226 168 219 172 214 175C201 182 202 183 205 165C206 159 208 147 209 140L211 126L215 125C217 125 231 121 247 116C263 110 276 106 278 106C280 105 280 105 281 114C281 122 281 123 283 123C284 122 289 120 294 118C307 113 327 109 327 112C327 113 324 125 321 139C312 173 305 212 307 219L307 223L298 226C293 228 283 231 276 232C259 237 209 259 196 267C192 269 192 269 191 269ZM321 255C321 253 333 202 333 201C334 201 333 199 332 197C330 192 331 191 338 191C342 190 357 187 372 184C387 180 404 176 410 175C415 174 420 173 420 172C421 172 433 117 433 115C433 113 430 114 418 118C396 124 369 136 353 146C348 150 344 152 343 152C343 151 343 148 344 144C346 137 346 136 343 138C340 139 340 139 344 124C349 108 352 94 352 88C352 83 353 81 356 81C359 81 381 75 402 69C421 63 436 59 437 59C437 60 437 65 438 70C438 76 439 81 439 82C440 82 446 80 454 77C466 72 469 72 481 70C500 68 498 68 496 73C496 76 493 84 491 92C489 99 485 112 483 119C478 132 470 167 469 178C468 182 467 187 466 191C465 195 465 200 465 203L464 209L455 211C450 212 441 215 435 216C429 218 420 221 415 223C395 228 372 237 353 246C332 257 332 257 332 254C333 251 331 251 326 254C322 257 321 258 321 255ZM55 179L56 164L64 160C69 158 74 156 74 157C74 157 73 164 71 173L67 188L62 191C59 193 56 194 56 194C55 194 55 187 55 179ZM72 188C72 186 78 162 79 161C80 160 93 155 94 155C95 155 93 162 89 173L85 184L79 186C73 188 72 188 72 188ZM157 140C157 130 157 121 156 119C156 116 156 115 159 115C160 114 166 112 171 109C176 107 181 105 181 106C182 106 181 111 179 116C178 122 176 132 175 138C174 145 173 151 173 151C172 151 158 158 158 158C157 158 157 150 157 140ZM178 149C178 146 185 115 186 114C187 113 202 107 204 107C206 107 205 113 199 131L195 146L188 148C184 149 180 150 179 150C179 150 178 150 178 149ZM285 103C285 95 285 84 285 78C285 67 285 67 288 66C293 65 300 63 308 59C320 54 319 54 315 69C311 81 308 93 306 102C305 108 305 109 302 109C301 110 296 112 292 114C288 115 285 117 285 117C284 117 284 111 285 103ZM311 106C311 105 313 97 316 87C318 77 320 68 321 67C321 66 322 65 323 64C325 63 345 56 346 56C348 56 347 62 341 78C332 104 334 102 323 105C318 106 313 107 312 108C312 108 311 107 311 106ZM443 74C442 73 442 15 442 14C443 14 445 13 447 13C450 13 458 10 466 6C474 3 481 0 481 1C482 1 480 10 478 20C475 30 472 45 470 52C469 60 467 66 467 66C466 66 461 68 455 71C442 76 443 75 443 74ZM475 64C475 64 478 52 481 37L487 11L503 5C512 2 519 0 519 1C521 2 505 55 502 59C502 59 497 61 490 62C484 63 478 64 477 65C476 65 475 65 475 64Z"],"kachi":[520,295,"M28 292C28 290 53 225 68 186C72 175 75 167 75 167C73 167 30 186 15 193C8 196 2 199 1 199C1 198 25 138 26 137C26 136 41 132 59 127C76 122 91 118 92 118C92 117 97 103 102 85C108 68 113 53 114 53C114 52 118 51 122 51C126 50 138 48 147 46C157 45 166 43 166 44C168 45 167 49 156 74C149 89 144 101 144 102C144 103 171 94 195 86C218 78 216 78 220 84C221 87 224 92 227 96L231 102L221 122C208 150 203 160 188 196C163 260 160 265 148 265C143 265 139 262 125 247C114 235 111 231 102 228C97 226 97 226 111 223C117 223 125 221 130 220L139 218L141 213C143 208 168 136 168 135C167 135 157 138 145 142L124 149L108 180C90 219 84 232 82 236C80 241 79 243 73 246C70 248 60 259 49 270C26 295 28 294 28 292ZM258 263C258 261 271 217 281 187C287 168 292 152 292 151C291 151 235 175 220 183C214 186 210 188 209 188C209 187 217 151 219 145C220 142 221 142 262 126C285 117 304 110 304 110C304 109 310 81 310 80C309 80 289 89 263 101C252 106 244 110 243 110C243 109 245 106 247 102C252 92 252 92 245 92C242 92 239 92 239 92C240 88 378 1 383 1C384 1 383 3 382 5C379 10 379 11 384 15C387 17 387 18 387 20C386 25 388 28 395 35L402 42L399 43C396 44 358 60 357 60C357 61 347 94 347 95C347 96 359 92 373 87C403 77 428 69 429 69C429 69 425 75 419 82C413 89 406 98 403 101C398 109 401 108 362 124C348 129 336 134 336 134C336 135 333 141 330 150C307 205 308 203 301 210C297 214 292 221 288 226C273 245 258 264 258 263ZM427 204C427 199 485 90 490 84C491 84 494 84 500 85C505 86 512 87 514 87C517 88 519 89 520 90C520 90 510 105 497 124L475 156L451 180C438 194 427 204 427 204ZM406 136C407 124 408 114 408 113C409 112 433 98 435 98C436 98 437 96 432 121L427 143L417 150C412 155 407 158 406 158C406 158 406 148 406 136ZM439 135C440 124 445 90 445 89C447 88 469 80 470 81C470 81 468 91 465 103L460 124L450 134C445 139 440 143 440 143C439 143 439 140 439 135Z"],"pon":[520,297,"M323 296C302 290 292 271 300 254C305 244 313 239 330 234C383 222 420 197 456 149C473 126 477 123 490 123C502 123 515 131 518 142C527 165 495 216 452 248C410 280 348 303 323 296ZM154 295C141 292 137 288 134 273C132 265 125 222 120 190C116 160 116 163 113 164C112 164 99 168 85 172C41 186 32 187 19 183C4 179-3 162 2 147C10 127 29 118 84 107C96 104 107 102 107 101C107 101 106 98 105 94C99 74 97 61 101 53C107 40 128 29 147 29C169 29 177 40 177 73C177 83 177 88 178 88C179 88 185 86 193 84L207 81L204 76C191 56 197 29 217 14C242-4 271-4 289 15C314 42 302 84 266 96L260 98L260 105C259 125 245 133 191 145C180 148 180 147 182 159C186 175 192 223 194 242C197 276 193 286 175 293C169 295 157 296 154 295ZM42 292C26 286 21 269 27 246C35 221 50 196 62 189C69 185 86 185 93 189C109 197 110 213 97 249C85 281 74 292 55 293C48 293 44 293 42 292ZM240 251C227 246 218 234 203 204C192 183 192 175 203 165C220 149 242 154 266 178C284 196 288 209 282 227C276 243 253 256 240 251ZM366 172C350 167 309 151 303 147C289 136 289 116 303 100C316 85 333 83 360 94C389 106 404 122 404 138C404 160 386 177 366 172ZM256 63C268 57 270 40 258 34C244 26 226 43 234 56C238 64 248 67 256 63Z"],"shu":[520,266,"M8 258C11 255 14 252 14 251C14 251 15 250 16 249C17 248 19 244 19 242C19 242 20 241 20 240C22 237 22 236 19 238C16 239 16 238 21 234C25 231 26 229 26 227C26 226 27 225 27 224C28 223 29 222 28 222C28 221 60 197 61 198C62 198 86 181 120 157C144 140 146 138 171 118C216 81 246 58 270 42C277 37 277 37 256 58C235 78 217 98 182 138C139 187 131 194 76 230C56 242 57 242 63 236C66 233 68 230 68 230C67 230 67 230 51 240C45 244 38 249 36 250L32 252L36 247L42 242L37 245C35 246 31 249 28 250C24 253 22 254 24 252C24 251 24 251 23 252C22 252 17 255 12 258L2 264L8 258ZM24 221C28 216 42 207 40 209C38 212 30 218 24 221L20 223L24 221ZM192 189C192 188 194 187 197 185C202 182 203 180 200 181C199 182 202 179 206 175C210 171 213 168 212 168C211 168 211 168 212 166C216 161 216 160 213 161C211 162 209 162 209 162C209 161 217 156 218 156C218 156 220 155 222 153C227 149 250 140 277 132C287 129 290 128 291 127C291 125 294 118 298 109C301 101 304 94 304 93C304 93 291 99 276 106C261 113 247 119 244 120L240 122L242 120C243 118 244 117 244 116C244 116 245 115 246 114C246 113 247 112 247 111C246 111 247 109 247 108C249 106 248 103 246 103C245 104 246 102 248 100C253 94 253 94 249 94C247 95 245 95 245 95C245 94 257 88 258 88C258 89 262 87 266 86C282 78 340 57 341 58C341 59 340 60 338 62C335 67 336 67 344 64C347 63 349 62 350 62C350 62 346 68 342 74C333 88 313 122 314 123C314 123 325 121 336 118C361 111 367 110 366 111C366 112 365 112 364 112C363 112 363 112 364 113C365 114 366 115 365 115C365 116 368 116 373 116L380 115L376 117C373 118 360 123 348 127C336 132 323 136 321 138C319 139 300 146 280 154C259 162 233 172 222 177C192 189 192 189 192 189ZM38 158C43 153 46 150 46 150C45 150 46 148 46 146C47 145 47 143 47 143C46 143 46 142 47 141C48 139 48 139 47 139C45 140 45 139 47 137L49 133L44 136L40 138L46 132C54 124 55 120 48 124C43 127 42 127 46 122C53 115 77 103 108 91C123 85 138 79 150 73C156 71 163 68 166 68C168 67 172 66 174 65C180 62 180 63 172 69C164 76 160 80 164 79C165 78 164 79 162 81C161 82 160 84 160 84C159 85 155 89 149 93C138 100 132 105 135 103C145 98 108 124 82 139C63 150 61 151 66 147C71 143 68 144 56 151C50 155 45 158 44 158C43 158 40 159 36 161L30 165L38 158ZM379 158C380 157 386 149 392 141C411 116 432 84 453 48C463 32 471 22 472 22C472 23 475 22 477 20C480 18 482 17 483 17C483 17 487 15 492 13C497 11 501 9 502 9C503 10 513 5 516 3C526-6 468 68 451 84C441 95 413 124 392 146C384 154 378 160 379 158ZM380 93C380 90 380 81 380 73C381 55 384 41 386 45C386 46 388 45 390 43C392 41 393 40 393 41C393 41 394 41 395 40C396 39 398 38 399 37C400 37 403 36 405 34C407 33 409 32 410 32C410 32 412 30 415 28C417 26 419 25 419 25C419 29 398 75 395 78C394 79 392 82 390 84C388 86 386 89 385 90C384 91 383 93 382 95C379 99 379 99 380 93ZM46 88C57 78 59 76 62 73C63 71 66 69 67 68C69 66 69 66 66 68C62 69 61 69 64 67C66 65 67 62 65 63C63 65 64 62 67 58L70 53L67 54C65 54 62 55 61 55C60 56 61 54 65 52C69 50 72 47 74 46C80 40 154 13 159 15C160 15 160 15 160 14C159 13 159 13 160 14C161 14 167 12 174 9C186 5 189 4 184 7C174 14 168 21 172 21C173 21 171 24 167 28C164 32 162 34 164 34C168 32 160 38 147 45C140 49 132 54 128 57C124 59 115 64 107 69C99 73 90 78 86 80C82 82 80 82 81 82C81 81 82 80 82 80C82 80 83 79 84 78C85 76 82 77 73 82C66 86 60 89 60 89C59 89 60 88 64 81C65 79 64 80 58 82C55 85 49 87 47 89L42 91L46 88ZM412 83C412 82 416 59 418 50C420 41 425 30 426 31C426 32 432 28 433 26C434 25 439 23 451 17C453 16 456 14 457 13C461 10 461 10 448 35C434 60 433 61 425 69C421 73 416 78 415 80C413 84 412 85 412 83Z"],"zuza":[520,287,"M3 282C6 279 27 251 63 203C78 183 99 155 109 141C119 128 128 115 129 113C130 111 131 110 131 110C130 108 61 142 35 157C28 161 22 164 22 164C22 163 23 161 25 158C31 146 40 118 40 112C40 111 39 109 38 108C38 107 37 106 37 106C37 105 48 101 67 94C82 89 92 85 155 61C177 53 195 46 195 46C195 46 195 52 193 60C192 67 190 79 189 85L188 97L166 126C153 142 143 155 143 156C143 156 148 159 154 162C172 171 213 194 215 196C215 197 213 199 211 202C203 210 189 236 189 241C189 242 189 243 188 243C188 243 152 217 132 201L119 191L101 207C79 226 53 248 52 248C52 248 52 247 53 247C53 246 54 245 54 245C54 244 52 245 26 266C16 275 6 282 4 283L2 285L3 282ZM287 256C297 230 308 203 314 189C326 161 340 127 340 126C339 126 307 137 306 138C306 138 303 147 299 158L293 176L285 183C281 187 274 193 271 197C268 201 266 204 265 204C265 204 270 173 273 154C273 151 273 148 273 148C270 148 223 167 211 173C203 177 202 177 205 171C207 167 217 136 217 134C217 133 216 131 216 130C214 128 214 128 247 119C265 114 280 110 280 110C280 109 281 102 283 93C290 64 289 66 295 63C303 59 336 45 336 45C337 45 334 52 330 61C322 81 316 99 316 100C317 100 325 98 334 95L351 90L356 77C363 57 368 44 370 42C372 39 412 20 413 21C413 22 411 28 408 35C400 52 391 78 391 79C391 80 395 80 407 77C416 75 428 72 434 71L445 68L443 71C417 103 415 105 410 106C407 107 399 109 393 111L381 114L372 136C354 181 351 186 344 194C340 197 333 205 328 212C323 218 311 231 302 242C293 252 286 261 285 261C285 261 286 259 287 256ZM424 202C426 200 436 184 447 166C459 147 472 126 477 119L486 105L493 103C502 100 517 97 518 97C519 97 516 102 512 107C508 112 498 126 489 138C474 159 473 160 458 173C450 180 439 190 435 194C431 197 426 201 425 203L423 204L424 202ZM411 154C411 146 412 136 412 131L412 123L426 115C442 107 443 107 442 110C438 130 431 152 428 153C427 155 422 158 418 162L410 168L411 154ZM442 145C449 108 449 108 454 104C459 101 478 91 479 91C479 91 468 117 462 132C461 134 457 137 452 141C441 149 442 149 442 145ZM193 104C193 103 195 89 198 74C204 36 204 33 207 31C211 28 241 11 242 11C243 11 242 14 240 19C239 23 234 37 229 49C223 68 221 72 218 76C208 88 196 102 194 104L192 106L193 104ZM223 87C223 85 243 31 246 24C247 21 250 19 256 15C270 7 282 1 282 2C281 3 278 11 274 20C270 29 264 42 261 50L256 62L248 68C244 71 237 76 232 81C227 85 223 88 223 87ZM408 70C408 66 425 22 429 18C431 15 457 1 458 2C458 3 453 13 446 26C435 48 434 50 429 54C426 56 420 61 416 65C411 68 408 71 408 70ZM437 63C444 43 455 20 458 18C462 14 488 0 489 1C489 2 470 37 465 44C464 45 458 50 451 54C436 66 436 66 437 63Z"]};

const shapes = {};
const baked = new Map();
const word = (name) => {
  if (typeof Path2D !== 'function') return null;
  return shapes[name] || (WORDS[name] && (shapes[name] = { w: WORDS[name][0], h: WORDS[name][1], p: new Path2D(WORDS[name][2]) }));
};

function bake(name, fc, oc, dots) {
  const key = name + fc + oc + dots;
  let c = baked.get(key);
  if (c) return c;
  const s = word(name);
  if (!s) return null;
  const pad = 24;
  const e = s.w * 0.035;
  c = document.createElement('canvas');
  if (!c || typeof c.getContext !== 'function') return null;
  c.width = s.w + pad * 2;
  c.height = s.h + pad * 2;
  const x = c.getContext('2d');
  if (!x) return null;
  x.translate(pad, pad);
  x.lineJoin = 'round';
  x.strokeStyle = x.fillStyle = oc;
  x.lineWidth = e * 2;
  x.stroke(s.p);
  x.fill(s.p);
  if (dots) {
    const t = document.createElement('canvas');
    t.width = 22;
    t.height = 44;
    const y = t.getContext('2d');
    if (y) {
      y.fillStyle = '#fff';
      y.fillRect(0, 0, 22, 44);
      y.fillStyle = oc;
      y.beginPath();
      for (const [px, py] of [[0, 0], [22, 0], [0, 44], [22, 44], [11, 22]]) {
        y.moveTo(px + 5.2, py);
        y.arc(px, py, 5.2, 0, TAU);
      }
      y.fill();
      x.fillStyle = x.createPattern(t, 'repeat');
    } else {
      x.fillStyle = fc;
    }
  } else {
    x.fillStyle = fc;
  }
  x.fill(s.p);
  baked.set(key, c);
  return c;
}

function sfx(name, x, y, { size = 64, rot = -0.14, life = 0.95, col, edge, dots, layer } = {}) {
  if (calm || inCalmTimer || !canRender() || !word(name)) return;
  let useCompactSfx = false;
  if (activeCompactProgressOwner) {
    const lane = vendorProgressAdapter.computeCompactLane(activeCompactProgressOwner);
    if (!lane) return;
    const sx = window.scrollX || 0;
    const sy = window.scrollY || 0;
    const dims = WORDS[name];
    const ratio = dims && dims[0] > 0 ? dims[1] / dims[0] : 0.56;
    const maxH = Math.max(16, (lane.height - 4) * 0.84);
    const maxW = Math.max(44, lane.width * 0.54);
    size = Math.min(size, maxW, maxH / ratio);
    x = lane.left + lane.width / 2 + sx;
    y = lane.top + lane.height / 2 + sy;
    useCompactSfx = true;
  }
  const s = new Spring(0.2, 520, 17);
  s.to = 1;
  let lastT = 0;
  const c = bake(name, col || P.sfx[0], edge || P.sfx[1], !!dots);
  if (!c) return;
  const k0 = size / WORDS[name][0];
  const prevCompactSfx = activeCompactSfxWrapped;
  if (useCompactSfx) activeCompactSfxWrapped = true;
  try {
    add(life, (k, t) => {
      const sc = s.step(t - lastT) * (1 - inn(clamp((k - 0.86) / 0.14))) * k0;
      lastT = t;
      g.translate(x + Math.sin(t * 31) * 0.8, y + Math.cos(t * 27) * 0.8);
      g.rotate(rot + Math.sin(t * 6) * 0.03);
      g.drawImage(c, -c.width / 2 * sc, -c.height / 2 * sc, c.width * sc, c.height * sc);
    }, layer);
  } finally {
    activeCompactSfxWrapped = prevCompactSfx;
  }
}

const hollow = () => ({ col: P.fill, edge: P.ink });
const dotted = () => ({ dots: true, edge: P.ink });

// ───────── helpers for components ─────────
const at = (el, fx = 0.5, fy = 0.5) => {
  if (!el || typeof el.getBoundingClientRect !== 'function') return { x: 0, y: 0, w: 0, h: 0 };
  const b = el.getBoundingClientRect();
  return {
    x: b.left + (window.scrollX || 0) + b.width * fx,
    y: b.top + (window.scrollY || 0) + b.height * fy,
    w: b.width,
    h: b.height,
  };
};

const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);

function squashy(el, { low = 0.82, k = 520, d = 15, wide = 0.55, onWake, isDisabled } = {}) {
  const s = new Spring(1, k, d);
  const pop = new Spring(1, 300, 12);
  const tilt = new Spring(0, 260, 10);

  const pressDown = () => {
    if (!el || el.disabled || el.getAttribute?.('aria-disabled') === 'true' || (typeof isDisabled === 'function' && isDisabled()) || calm) return;
    s.to = low;
    if (typeof onWake === 'function') onWake();
  };
  const releaseUp = () => {
    if (s.to !== 1) {
      s.to = 1;
      if (!calm && typeof onWake === 'function') onWake();
    }
  };

  if (el && typeof el.addEventListener === 'function') {
    el.addEventListener('pointerdown', pressDown);
    for (const ev of ['pointerup', 'pointerleave', 'pointercancel', 'blur']) {
      el.addEventListener(ev, releaseUp);
    }
  }

  const api = {
    s,
    pop,
    tilt,
    pressDown,
    releaseUp,
    snap() {
      s.snap(1);
      pop.snap(1);
      tilt.snap(0);
      if (el && el.style) el.style.transform = '';
    },
    step(dt) {
      if (calm) {
        this.snap();
        return false;
      }
      s.step(dt);
      pop.step(dt);
      tilt.step(dt);
      const sDone = s.settled(0.001, 0.01);
      const pDone = pop.settled(0.001, 0.01);
      const tDone = tilt.settled(0.02, 0.05);
      if (sDone) s.snap();
      if (pDone) pop.snap();
      if (tDone) tilt.snap();

      const y = s.x;
      const p = pop.x;
      const r = tilt.x;
      const atRest = Math.abs(y - 1) < 0.001 && Math.abs(p - 1) < 0.001 && Math.abs(r) < 0.02;
      if (el && el.style) {
        el.style.transform = atRest ? '' : `rotate(${r.toFixed(3)}deg) scale(${((1 + (1 - y) * wide) * p).toFixed(4)}, ${(y * p).toFixed(4)})`;
      }
      return !(sDone && pDone && tDone);
    },
  };
  if (activeVendorSetupOwner) activeVendorSetupOwner._trackedSquashies.push(api);
  return api;
}

const HostBase = typeof HTMLElement === 'function' ? HTMLElement : class {};

function i18nT(source, fallbackWhenAbsent) {
  const i18n = typeof window !== 'undefined' && window.StudioI18n ? window.StudioI18n : null;
  if (i18n && typeof i18n.t === 'function') {
    return i18n.t(source);
  }
  return fallbackWhenAbsent !== undefined ? fallbackWhenAbsent : source;
}

function i18nPercent(n) {
  const i18n = typeof window !== 'undefined' && window.StudioI18n ? window.StudioI18n : null;
  if (i18n && typeof i18n.number === 'function') {
    return `${i18n.number(n)}%`;
  }
  return `${n}%`;
}

// Dedicated lifecycle adapter scoped exclusively to upstream <sakuga-toast> (/assets/toast.js).
// Bridges its frame(dt) state machine (state 2 hold timer) with StoryAudiobook's sleep-when-settled
// clock, reduced-motion toggles (including reduced -> normal -> reduced), and modal reparenting
// without modifying the vendored asset or affecting any other component.
const vendorToastAdapter = {
  matches(inst) {
    return Boolean(
      inst &&
      inst._isVendorComponent &&
      typeof inst.tagName === 'string' &&
      inst.tagName.toUpperCase() === 'SAKUGA-TOAST' &&
      typeof inst.state === 'number' &&
      inst.toast &&
      typeof inst.show === 'function' &&
      typeof inst.hide === 'function'
    );
  },

  durationSec(inst) {
    const raw = typeof inst.getAttribute === 'function' ? inst.getAttribute('duration') : null;
    const sec = (+raw || 2.6);
    return Number.isFinite(sec) ? Math.max(0, sec) : 2.6;
  },

  clearTimer(inst) {
    inst._calmHoldGen = (inst._calmHoldGen || 0) + 1;
    inst._calmHoldDeadline = 0;
    if (inst._calmHoldTimer) {
      if (typeof window.clearTimeout === 'function') window.clearTimeout(inst._calmHoldTimer);
      inst._calmHoldTimer = null;
    }
  },

  scheduleHoldUntil(inst, deadlineMs) {
    this.clearTimer(inst);
    if (!inst.isConnected || typeof window.setTimeout !== 'function') return;
    const nowTime = nowMs();
    const delayMs = Math.max(0, Math.round(deadlineMs - nowTime));
    const gen = inst._calmHoldGen;
    inst._calmHoldDeadline = nowTime + delayMs;
    inst._calmHoldTimer = window.setTimeout(() => {
      if (inst._calmHoldGen !== gen) return;
      inst._calmHoldTimer = null;
      inst._calmHoldDeadline = 0;
      if (!inst.isConnected) return;
      if (inst.state === 2 && typeof inst.hide === 'function') {
        inst.hide();
      }
    }, delayMs);
  },

  onWakeVendor(inst) {
    this.clearTimer(inst);
    inst._pendingReconnectDeadline = 0;
    if (!calm && !inCalmTimer) return false;
    if (inst.state === 3) {
      for (const sq of inst._trackedSquashies) sq.snap();
      for (const sp of inst._trackedSprings) sp.snap();
      try {
        inst.frame(0);
      } catch (_err) {
        // Ignore frame snap errors during reduced motion.
      }
      return true;
    }
    if (!inst._calmSyncPending) {
      inst._calmSyncPending = true;
      Promise.resolve().then(() => {
        inst._calmSyncPending = false;
        if (!inst.isConnected) return;
        if (!calm) {
          if (inst.state > 0) inst.wake();
          return;
        }
        if (inst.state === 1 || inst.state === 2) {
          for (const sq of inst._trackedSquashies) sq.snap();
          for (const sp of inst._trackedSprings) sp.snap();
          try {
            inst.frame(0);
          } catch (_err) {
            // Ignore frame snap errors during reduced motion.
          }
          if (inst.state === 2) {
            if (inst.toast && inst.toast.style) inst.toast.style.transform = '';
            const durMs = Math.round(this.durationSec(inst) * 1000);
            this.scheduleHoldUntil(inst, nowMs() + durMs);
          }
        }
      });
    }
    return true;
  },

  onTick(inst) {
    if (inst.state > 0) return true;
    for (const sq of inst._trackedSquashies) sq.snap();
    for (const sp of inst._trackedSprings) sp.snap();
    return false;
  },

  onReducedMotion(inst) {
    const existingDeadline = inst._calmHoldDeadline || 0;
    this.clearTimer(inst);
    inst._pendingReconnectDeadline = 0;
    for (const sq of inst._trackedSquashies) sq.snap();
    for (const sp of inst._trackedSprings) sp.snap();
    try {
      inst.frame(0);
    } catch (_err) {
      // Ignore frame cleanup errors.
    }
    if (inst.state === 2) {
      if (inst.toast && inst.toast.style) inst.toast.style.transform = '';
      if (existingDeadline > 0) {
        this.scheduleHoldUntil(inst, existingDeadline);
      } else {
        const dur = this.durationSec(inst);
        const elapsed = (typeof inst.t === 'number' && typeof inst.at0 === 'number')
          ? Math.max(0, inst.t - inst.at0)
          : 0;
        const remainingMs = Math.round(Math.max(0, dur - elapsed) * 1000);
        this.scheduleHoldUntil(inst, nowMs() + remainingMs);
      }
    }
  },

  onResumeMotion(inst) {
    if (!inst.isConnected || inst.state <= 0) return;
    if (inst.state === 2 && inst._calmHoldDeadline > 0) {
      const remainingMs = Math.max(0, inst._calmHoldDeadline - nowMs());
      const dur = this.durationSec(inst);
      const elapsedSec = Math.max(0, dur - remainingMs / 1000);
      if (typeof inst.t === 'number') {
        inst.at0 = inst.t - elapsedSec;
      }
      this.clearTimer(inst);
      inst.wake();
    } else if (inst.state === 1 || inst.state === 3) {
      this.clearTimer(inst);
      inst.wake();
    }
  },

  onDisconnect(inst) {
    inst._pendingReconnectDeadline = inst._calmHoldDeadline || 0;
    this.clearTimer(inst);
  },

  syncLocale(inst) {
    if (!inst || typeof inst.$ !== 'function') return;
    const closeBtn = inst.$('.x');
    if (!closeBtn) return;
    const label = i18nT('Đóng thông báo', 'Dismiss');
    if (closeBtn.getAttribute('aria-label') !== label) {
      closeBtn.setAttribute('aria-label', label);
    }
  },

  onReconnect(inst) {
    this.syncLocale(inst);
    const pendingDeadline = inst._pendingReconnectDeadline || 0;
    inst._pendingReconnectDeadline = 0;
    if (inst.state <= 0) return;
    if (calm) {
      if (inst.state === 3) {
        for (const sq of inst._trackedSquashies) sq.snap();
        for (const sp of inst._trackedSprings) sp.snap();
        try {
          inst.frame(0);
        } catch (_err) {
          // Ignore frame snap errors on reconnect.
        }
      } else if (inst.state === 2) {
        if (pendingDeadline > 0) {
          this.scheduleHoldUntil(inst, pendingDeadline);
        } else {
          const dur = this.durationSec(inst);
          const elapsed = (typeof inst.t === 'number' && typeof inst.at0 === 'number')
            ? Math.max(0, inst.t - inst.at0)
            : 0;
          this.scheduleHoldUntil(inst, nowMs() + Math.round(Math.max(0, dur - elapsed) * 1000));
        }
      }
    } else {
      inst.wake();
    }
  },
};

// Dedicated lifecycle adapter scoped exclusively to upstream <sakuga-tabs> (/assets/tabs.js).
// Coordinates quiet programmatic sync (.selected / ResizeObserver), clears prior pending landing VFX
// before quiet or reduced-motion paint, and prevents synchronous mid-go spring snapping from writing
// landing bounce state under prefers-reduced-motion without modifying the vendored asset.
const vendorTabsAdapter = {
  isClassMatch(tag, cls) {
    return Boolean(
      typeof tag === 'string' &&
      tag.toLowerCase() === 'sakuga-tabs' &&
      cls &&
      typeof cls.css === 'string' &&
      cls.css.trim() &&
      cls.prototype &&
      typeof cls.prototype.go === 'function'
    );
  },

  matches(inst) {
    return Boolean(
      inst &&
      inst._isVendorComponent &&
      typeof inst.tagName === 'string' &&
      inst.tagName.toUpperCase() === 'SAKUGA-TABS' &&
      typeof inst.go === 'function'
    );
  },

  resolveAriaLabel(inst, rawLabel) {
    const raw = rawLabel !== undefined
      ? rawLabel
      : (inst && typeof inst.getAttribute === 'function' ? inst.getAttribute('label') : '');
    return raw || i18nT('Thẻ', 'Tabs');
  },

  wrapClass(cls) {
    if (!cls || !cls.prototype || cls._vendorTabsWrapped) return;
    cls._vendorTabsWrapped = true;
    const proto = cls.prototype;
    const origAttrChanged = proto.attributeChangedCallback;
    if (Array.isArray(cls.observedAttributes) && !cls.observedAttributes.includes('label')) {
      cls.observedAttributes = [...cls.observedAttributes, 'label'];
    }
    proto.attributeChangedCallback = function wrappedTabsAttrChanged(name, oldVal, newVal) {
      if (name === 'label') {
        const listEl = typeof this.$ === 'function' ? this.$('.tabs') : null;
        if (listEl) {
          listEl.setAttribute('aria-label', vendorTabsAdapter.resolveAriaLabel(this, newVal));
        }
        return;
      }
      if (typeof origAttrChanged === 'function') {
        return origAttrChanged.call(this, name, oldVal, newVal);
      }
    };
  },

  syncLabels(inst) {
    if (!inst || !inst.ready) return;
    const listEl = typeof inst.$ === 'function' ? inst.$('.tabs') : null;
    if (listEl) {
      const nextAria = this.resolveAriaLabel(inst);
      if (listEl.getAttribute('aria-label') !== nextAria) {
        listEl.setAttribute('aria-label', nextAria);
      }
    }
    if (!Array.isArray(inst.tabs) || !inst.tabs.length || typeof inst.querySelectorAll !== 'function') return;
    const opts = [...inst.querySelectorAll('option')];
    if (!opts.length) return;
    let changed = false;
    inst.tabs.forEach((tab, idx) => {
      const val = tab.dataset ? tab.dataset.value : '';
      const matched = opts.find((o) => (o.value || '') === val) || opts[idx];
      if (!matched) return;
      const nextText = String(matched.textContent || '').trim();
      if (nextText && tab.textContent !== nextText) {
        tab.textContent = nextText;
        changed = true;
      }
    });
    if (changed && typeof inst.go === 'function') {
      inst.go(inst.selected, true);
    }
  },

  observeOptions(inst) {
    if (!inst || typeof MutationObserver !== 'function') return;
    if (!inst._vendorTabsMo) {
      inst._vendorTabsMo = new MutationObserver(() => {
        if (inst.isConnected && inst.ready) {
          vendorTabsAdapter.syncLabels(inst);
        }
      });
    }
    inst._vendorTabsMo.disconnect();
    inst._vendorTabsMo.observe(inst, {
      childList: true,
      subtree: true,
      characterData: true,
    });
  },

  install(inst) {
    if (!this.matches(inst) || inst._vendorTabsGoWrapped) return;
    inst._vendorTabsGoWrapped = true;
    const origGo = inst.go;
    inst.go = function wrappedVendorTabsGo(i, quiet) {
      const prevDepth = inst._vendorTabsGoDepth || 0;
      inst._vendorTabsGoDepth = prevDepth + 1;
      try {
        return origGo.call(this, i, quiet);
      } finally {
        inst._vendorTabsGoDepth = prevDepth;
        if (prevDepth === 0) {
          vendorTabsAdapter.afterGo(inst, Boolean(quiet));
        }
      }
    };
  },

  snapAndPaint(inst) {
    inst.pending = false;
    for (const sq of inst._trackedSquashies) sq.snap();
    for (const sp of inst._trackedSprings) sp.snap();
    if (inst.up && typeof inst.up.snap === 'function') inst.up.snap(0);
    if (inst.ind) {
      try {
        inst.frame(0);
      } catch (_err) {
        // Ignore frame snap errors during quiet/reduced-motion paint.
      }
    }
    inst.sleep();
  },

  afterGo(inst, quiet) {
    if (!inst.isConnected) return;
    if (quiet || calm || inCalmTimer) {
      this.snapAndPaint(inst);
      return;
    }
    const needsTick = Boolean(inst.pending) || inst._trackedSprings.some((sp) => !sp.settled(0.001, 0.01));
    if (needsTick) {
      inst.wake();
    } else {
      this.snapAndPaint(inst);
    }
  },

  onWakeVendor(inst) {
    if (inst._vendorTabsGoDepth > 0) return true;
    if (calm || inCalmTimer) {
      this.snapAndPaint(inst);
      return true;
    }
    return false;
  },

  onTick(inst) {
    if (inst.pending) return true;
    const active = inst._trackedSprings.some((sp) => !sp.settled(0.001, 0.01));
    if (!active) {
      for (const sp of inst._trackedSprings) sp.snap();
      if (inst.ind) {
        try {
          inst.frame(0);
        } catch (_err) {
          // Ignore final settle paint errors.
        }
      }
      return false;
    }
    return true;
  },

  onReducedMotion(inst) {
    this.snapAndPaint(inst);
  },

  onDisconnect(inst) {
    if (inst && inst._vendorTabsMo) {
      inst._vendorTabsMo.disconnect();
    }
  },

  onReconnect(inst) {
    this.observeOptions(inst);
    this.syncLabels(inst);
    if (inst.tabs && inst.tabs.length) {
      inst.go(inst.selected, true);
    }
  },
};

// Dedicated lifecycle adapter scoped exclusively to upstream <sakuga-progress> (/assets/progress.js).
// Preserves quiet idle startup (dormant persist handle), occlusion/scroll clipping (hidden tab,
// hidden host/ancestor, open modal <dialog>, scroll container bounds), quiet snapshots via
// set(n, true) without replaying completion, sleep-when-settled after live completion, and
// guaranteed sakuga:done delivery under prefers-reduced-motion without modifying the vendor file.
const vendorProgressAdapter = {
  isClassMatch(tag, cls) {
    return Boolean(
      typeof tag === 'string' &&
      tag.toLowerCase() === 'sakuga-progress' &&
      cls &&
      typeof cls.css === 'string' &&
      cls.css.trim() &&
      cls.prototype &&
      typeof cls.prototype.set === 'function' &&
      typeof cls.prototype.reset === 'function' &&
      typeof cls.prototype.paint === 'function' &&
      typeof cls.prototype.frame === 'function'
    );
  },

  matches(inst) {
    return Boolean(
      inst &&
      inst._isVendorComponent &&
      typeof inst.tagName === 'string' &&
      inst.tagName.toUpperCase() === 'SAKUGA-PROGRESS' &&
      typeof inst.set === 'function' &&
      typeof inst.reset === 'function' &&
      typeof inst.paint === 'function'
    );
  },

  wrapClass(cls) {
    if (!cls || !cls.prototype || cls._vendorProgressWrapped) return;
    cls._vendorProgressWrapped = true;

    const proto = cls.prototype;
    const origConnected = proto.connectedCallback;
    const origDisconnected = proto.disconnectedCallback;
    const origAttrChanged = proto.attributeChangedCallback;
    const origSet = proto.set;
    const origReset = proto.reset;
    const origFrame = proto.frame;
    const origPaint = proto.paint;

    if (Array.isArray(cls.observedAttributes) && !cls.observedAttributes.includes('done-label')) {
      cls.observedAttributes = [...cls.observedAttributes, 'done-label'];
    }

    proto.attributeChangedCallback = function wrappedProgressAttrChanged(name, oldVal, newVal) {
      if (name === 'done-label') {
        if (oldVal !== newVal && this.ready) {
          vendorProgressAdapter.syncDisplayText(this);
        }
        return;
      }
      if (name === 'label') {
        if (this.box) {
          this.box.setAttribute('aria-label', vendorProgressAdapter.resolveAriaLabel(this, newVal));
        }
        return;
      }
      if (typeof origAttrChanged === 'function') {
        return origAttrChanged.call(this, name, oldVal, newVal);
      }
    };

    proto.connectedCallback = function wrappedProgressConnected() {
      const prevOwner = activePersistOwner;
      activePersistOwner = this;
      try {
        return origConnected.call(this);
      } finally {
        activePersistOwner = prevOwner;
        vendorProgressAdapter.afterConnect(this);
      }
    };

    proto.disconnectedCallback = function wrappedProgressDisconnected() {
      try {
        return origDisconnected.call(this);
      } finally {
        vendorProgressAdapter.onDisconnect(this);
      }
    };

    proto.set = function wrappedProgressSet(n, instant) {
      const wasDone = Boolean(this.doneAt);
      const prevP = +this.p || 0;
      const clamped = clamp(+n || 0);
      const prevDepth = this._vendorProgDepth || 0;
      this._vendorProgDepth = prevDepth + 1;
      let ret;
      try {
        if (clamped < prevP - 0.001) {
          this._progressGen = (this._progressGen || 0) + 1;
        }
        ret = origSet.call(this, clamped, instant);
      } finally {
        this._vendorProgDepth = prevDepth;
      }
      if (prevDepth === 0) {
        vendorProgressAdapter.afterSet(this, clamped, Boolean(instant), wasDone);
      }
      return ret;
    };

    proto.reset = function wrappedProgressReset() {
      const prevDepth = this._vendorProgDepth || 0;
      this._vendorProgDepth = prevDepth + 1;
      this._progressGen = (this._progressGen || 0) + 1;
      vendorProgressAdapter.invalidateMetrics(this);
      let ret;
      try {
        ret = origReset.call(this);
      } finally {
        this._vendorProgDepth = prevDepth;
      }
      if (prevDepth === 0) {
        vendorProgressAdapter.afterReset(this);
      }
      return ret;
    };

    proto.frame = function wrappedProgressFrame(dt) {
      const visible = vendorProgressAdapter.isVisible(this);
      const genBefore = this._progressGen || 0;
      const prevSuppress = suppressProgressFx;
      const prevCompactOwner = activeCompactProgressOwner;
      if (!visible) suppressProgressFx = true;
      if (vendorProgressAdapter.isCompact(this)) activeCompactProgressOwner = this;
      try {
        origFrame.call(this, dt);
      } finally {
        activeCompactProgressOwner = prevCompactOwner;
        suppressProgressFx = prevSuppress;
        if (!visible) this.vis = false;
      }
      if ((this._progressGen || 0) !== genBefore) {
        // Re-entrant sakuga:done listener reset or switched phase mid-frame:
        // undo origFrame's stale local `p` DOM writes and keep the new state clean.
        vendorProgressAdapter.invalidateMetrics(this);
        vendorProgressAdapter.syncDom(this);
        const hasDemo = typeof this.hasAttribute === 'function' && this.hasAttribute('demo');
        if (!this.doneAt && this.p <= 0 && this.goal <= 0 && !hasDemo) {
          vendorProgressAdapter.deactivatePersist(this);
          this.sleep();
        }
        return this.tickFn && frames.has(this.tickFn) ? undefined : false;
      }
      vendorProgressAdapter.syncDisplayText(this);
      if (visible && !calm && !inCalmTimer) {
        vendorProgressAdapter.activatePersist(this);
      } else {
        vendorProgressAdapter.deactivatePersist(this);
      }
    };

    proto.paint = function wrappedProgressPaint(tt, dt) {
      if (calm || inCalmTimer) return;
      const m = vendorProgressAdapter.getFrameMetrics(this);
      if (!m.visible) return;
      const prevVis = this.vis;
      this.vis = true;
      try {
        if (vendorProgressAdapter.isCompact(this) && g) {
          const lane = m.lane;
          if (!lane) return;
          const sx = window.scrollX || 0;
          const sy = window.scrollY || 0;
          const laneCx = lane.left + lane.width / 2 + sx;
          const laneCy = lane.top + lane.height / 2 + sy;
          const b = lane.barRect;
          const bx = b.left + b.width / 2 + sx;
          const by = b.top + b.height / 2 + sy;
          g.save();
          g.beginPath();
          g.rect(lane.left + sx, lane.top + sy, lane.width, lane.height);
          g.clip();
          try {
            if (this.doneAt) {
              const s = clamp((lane.height - 2) / 136, 0.23, 0.42);
              g.translate(laneCx, laneCy);
              g.scale(s, s);
              g.translate(-bx, -(by - 25));
            } else {
              const s = clamp((lane.height - 2) / 108, 0.28, 0.48);
              const p = clamp(+this.p || 0);
              const lead = b.left + sx + 4 + (b.width - 8) * p;
              g.translate(lead, laneCy);
              g.scale(s, s);
              g.translate(-lead, -(by - 14));
            }
            origPaint.call(this, tt, dt);
          } finally {
            g.restore();
          }
          return;
        }
        const clipRect = m.clipRect;
        if (clipRect && g) {
          const sx = window.scrollX || 0;
          const sy = window.scrollY || 0;
          g.save();
          g.beginPath();
          g.rect(clipRect.left + sx, clipRect.top + sy, Math.max(0, clipRect.width), Math.max(0, clipRect.height));
          g.clip();
          try {
            origPaint.call(this, tt, dt);
          } finally {
            g.restore();
          }
        } else {
          origPaint.call(this, tt, dt);
        }
      } finally {
        this.vis = prevVis;
      }
    };
  },

  isCompact(inst) {
    return Boolean(inst && typeof inst.hasAttribute === 'function' && inst.hasAttribute('data-sakuga-compact'));
  },

  invalidateMetrics(inst) {
    if (inst) {
      inst._frameMetricsStep = -1;
      inst._frameMetrics = null;
    }
  },

  getFrameMetrics(inst) {
    if (inAdvanceStep && inst && inst._frameMetrics && inst._frameMetricsStep === advanceStepId) {
      return inst._frameMetrics;
    }
    const metrics = this.computeFrameMetrics(inst);
    if (inAdvanceStep && inst) {
      inst._frameMetrics = metrics;
      inst._frameMetricsStep = advanceStepId;
    }
    return metrics;
  },

  computeFrameMetrics(inst) {
    if (!inst || !inst.isConnected || !inst.box || !inst.bar) {
      return { visible: false, barRect: null, clipRect: null, lane: null };
    }
    if (typeof document.visibilityState === 'string' && document.visibilityState === 'hidden') {
      return { visible: false, barRect: null, clipRect: null, lane: null };
    }
    if (inst.hidden) {
      return { visible: false, barRect: null, clipRect: null, lane: null };
    }
    const topDialog = resolveTopOpenDialog();
    if (topDialog && typeof topDialog.contains === 'function' && !topDialog.contains(inst)) {
      return { visible: false, barRect: null, clipRect: null, lane: null };
    }
    if (typeof window.getComputedStyle === 'function') {
      const st = window.getComputedStyle(inst);
      if (st && (st.display === 'none' || st.visibility === 'hidden')) {
        return { visible: false, barRect: null, clipRect: null, lane: null };
      }
    }
    if (typeof inst.bar.getBoundingClientRect !== 'function') {
      return { visible: false, barRect: null, clipRect: null, lane: null };
    }
    const barRect = inst.bar.getBoundingClientRect();
    if (!barRect || barRect.width <= 0 || barRect.height <= 0) {
      return { visible: false, barRect: null, clipRect: null, lane: null };
    }
    const vw = window.innerWidth || 0;
    const vh = window.innerHeight || 0;
    if (vh > 0 && (barRect.bottom <= -40 || barRect.top >= vh + 40)) {
      return { visible: false, barRect, clipRect: null, lane: null };
    }
    if (vw > 0 && (barRect.right <= 0 || barRect.left >= vw)) {
      return { visible: false, barRect, clipRect: null, lane: null };
    }
    const clipRect = this.computeClipRect(inst);
    if (clipRect) {
      if (
        clipRect.width <= 0 ||
        clipRect.height <= 0 ||
        barRect.bottom <= clipRect.top ||
        barRect.top >= clipRect.bottom ||
        barRect.right <= clipRect.left ||
        barRect.left >= clipRect.right
      ) {
        return { visible: false, barRect, clipRect, lane: null };
      }
    }
    let lane = null;
    if (this.isCompact(inst)) {
      const wrapEl = inst.parentElement || inst;
      const wrapRect = typeof wrapEl.getBoundingClientRect === 'function' ? wrapEl.getBoundingClientRect() : barRect;
      const pctRect = inst.pct && typeof inst.pct.getBoundingClientRect === 'function' ? inst.pct.getBoundingClientRect() : null;
      let left = Math.max(wrapRect.left, barRect.left - 2);
      let right = pctRect && pctRect.width > 0 && pctRect.left > barRect.right
        ? Math.min(wrapRect.right, pctRect.left - 2)
        : Math.min(wrapRect.right, barRect.right + 2);
      let top = Math.min(wrapRect.top, barRect.top);
      let bottom = Math.max(wrapRect.bottom, barRect.bottom);
      if (clipRect) {
        left = Math.max(left, clipRect.left);
        top = Math.max(top, clipRect.top);
        right = Math.min(right, clipRect.right);
        bottom = Math.min(bottom, clipRect.bottom);
      }
      const width = right - left;
      const height = bottom - top;
      if (width > 2 && height > 2) {
        lane = { left, top, right, bottom, width, height, barRect };
      }
    }
    return { visible: true, barRect, clipRect, lane };
  },

  computeCompactLane(inst) {
    return this.getFrameMetrics(inst).lane;
  },

  wrapCompactDraw(owner, draw, { prePositioned = false } = {}) {
    const spawnGen = owner._progressGen || 0;
    const spawnDone = Boolean(owner.doneAt);
    const spawnBar = this.getFrameMetrics(owner).barRect;
    const sx0 = window.scrollX || 0;
    const sy0 = window.scrollY || 0;
    const spawnL = spawnBar ? spawnBar.left + sx0 : 0;
    const spawnR = spawnBar ? spawnBar.right + sx0 : 0;
    const spawnBy = spawnBar ? spawnBar.top + spawnBar.height / 2 + sy0 : 0;
    const spawnP = clamp(+owner.p || 0);
    const spawnLead = spawnBar ? spawnL + 4 + (spawnBar.width - 8) * spawnP : 0;
    const entryRef = { p: null };
    const wrapped = (k, t, dt) => {
      if ((owner._progressGen || 0) !== spawnGen || !owner.isConnected) {
        if (entryRef.p) entryRef.p.dead = true;
        return;
      }
      if (calm || inCalmTimer) return;
      const m = this.getFrameMetrics(owner);
      const lane = m.visible ? m.lane : null;
      if (!lane || !g) return;
      const sx = window.scrollX || 0;
      const sy = window.scrollY || 0;
      const laneCx = lane.left + lane.width / 2 + sx;
      const laneCy = lane.top + lane.height / 2 + sy;
      g.save();
      g.beginPath();
      g.rect(lane.left + sx, lane.top + sy, lane.width, lane.height);
      g.clip();
      try {
        if (!prePositioned && spawnBar && spawnBar.width > 0) {
          if (spawnDone) {
            const s = clamp((lane.height - 2) / 116, 0.24, 0.46);
            const origCx = spawnR - 64;
            g.translate(laneCx, laneCy);
            g.scale(s, s);
            g.translate(-origCx, -spawnBy);
          } else {
            const s = clamp((lane.height - 2) / 108, 0.28, 0.48);
            const curBar = lane.barRect;
            const curLead = curBar.left + sx + 4 + (curBar.width - 8) * spawnP;
            g.translate(curLead, laneCy);
            g.scale(s, s);
            g.translate(-spawnLead, -(spawnBy - 14));
          }
        }
        draw(k, t, dt);
      } finally {
        g.restore();
      }
    };
    return { wrapped, entryRef };
  },

  computeClipRect(inst) {
    if (!inst || typeof window.getComputedStyle !== 'function') return null;
    let left = -Infinity;
    let top = -Infinity;
    let right = Infinity;
    let bottom = Infinity;
    let clipped = false;
    let cur = inst.parentNode;
    while (cur && cur !== document && cur !== document.documentElement) {
      if (cur.nodeType === 11 && cur.host) {
        cur = cur.host;
        continue;
      }
      if (cur.nodeType === 1 && typeof cur.getBoundingClientRect === 'function') {
        const st = window.getComputedStyle(cur);
        const ov = `${st?.overflow || ''} ${st?.overflowX || ''} ${st?.overflowY || ''}`;
        if (/(auto|scroll|hidden|clip)/.test(ov)) {
          const r = cur.getBoundingClientRect();
          left = Math.max(left, r.left);
          top = Math.max(top, r.top);
          right = Math.min(right, r.right);
          bottom = Math.min(bottom, r.bottom);
          clipped = true;
        }
      }
      cur = cur.parentNode;
    }
    if (!clipped) return null;
    return {
      left,
      top,
      right,
      bottom,
      width: Math.max(0, right - left),
      height: Math.max(0, bottom - top),
    };
  },

  isVisible(inst) {
    return this.getFrameMetrics(inst).visible;
  },

  activatePersist(inst) {
    if (calm || inCalmTimer || !inst || !inst.isConnected) return false;
    const entry = inst._persistEntry;
    if (!entry || entry.dead) return false;
    if (!ensureFront()) return false;
    if (front.live.indexOf(entry) < 0) {
      front.live.push(entry);
    }
    return true;
  },

  deactivatePersist(inst) {
    const entry = inst && inst._persistEntry;
    if (entry) {
      const idx = front.live.indexOf(entry);
      if (idx >= 0) front.live.splice(idx, 1);
      if (front.live.length === 0 && front.dirty && front.g && front.c) {
        front.g.setTransform(dpr, 0, 0, dpr, 0, 0);
        front.g.clearRect(0, 0, front.c.width / dpr, front.c.height / dpr);
        front.dirty = false;
      }
    }
    if (inst && inst._backLayer && !inst._backLayer.live.length) {
      removeBackLayer(inst._backLayer);
    }
    if (!hasPendingWork()) stop();
  },

  snapSprings(inst, isDone) {
    inst.spd = 0;
    inst.acc = 0;
    if (inst.size && typeof inst.size.snap === 'function') inst.size.snap(0);
    if (inst.lag && typeof inst.lag.snap === 'function') inst.lag.snap(0);
    if (inst.ck && typeof inst.ck.snap === 'function') inst.ck.snap(isDone ? 1 : 0);
    if (inst.rest && typeof inst.rest.snap === 'function') inst.rest.snap(isDone ? 1 : 0);
    if (inst.tag && typeof inst.tag.snap === 'function') inst.tag.snap(1);
    if (Array.isArray(inst.peb)) {
      for (const q of inst.peb) {
        if (q && q.lift && typeof q.lift.snap === 'function') q.lift.snap(0);
      }
    }
  },

  resolveAriaLabel(inst, rawLabel) {
    const raw = rawLabel !== undefined
      ? rawLabel
      : (inst && typeof inst.getAttribute === 'function' ? inst.getAttribute('label') : '');
    return raw || i18nT('Đang tải', 'Loading');
  },

  resolveDoneLabel(inst) {
    const raw = inst && typeof inst.getAttribute === 'function' ? inst.getAttribute('done-label') : null;
    const hasI18n = typeof window !== 'undefined' && window.StudioI18n && typeof window.StudioI18n.t === 'function';
    if (hasI18n) {
      if (!raw || raw === 'Hoàn tất ✓') {
        return window.StudioI18n.t('Hoàn tất ✓');
      }
      return raw;
    }
    return raw || 'Complete ✓';
  },

  formatDisplayText(inst) {
    const p = clamp(+inst.p || 0);
    const n = inst.doneAt ? 100 : Math.floor(p * 100);
    return inst.doneAt ? this.resolveDoneLabel(inst) : i18nPercent(n);
  },

  syncDisplayText(inst) {
    if (!inst || !inst.pct) return;
    const text = this.formatDisplayText(inst);
    if (inst.pct.textContent !== text) {
      inst.pct.textContent = text;
    }
    if (inst.box && (!inst.getAttribute || !inst.getAttribute('label'))) {
      const ariaLabel = this.resolveAriaLabel(inst, null);
      if (inst.box.getAttribute('aria-label') !== ariaLabel) {
        inst.box.setAttribute('aria-label', ariaLabel);
      }
    }
  },

  syncDom(inst) {
    if (!inst || !inst.box || !inst.pct) return;
    const p = clamp(+inst.p || 0);
    const n = inst.doneAt ? 100 : Math.floor(p * 100);
    const rawKey = inst.doneAt ? (inst.getAttribute('done-label') || 'Complete ✓') : `${n}%`;
    inst.lastPct = rawKey;
    inst.pct.textContent = this.formatDisplayText(inst);
    if (inst.box && (!inst.getAttribute || !inst.getAttribute('label'))) {
      inst.box.setAttribute('aria-label', this.resolveAriaLabel(inst, null));
    }
    if (inst.pct.style) {
      const sc = inst.tag ? inst.tag.x : 1;
      inst.pct.style.transform = `skewX(-12deg) scale(${sc})`;
    }
    if (inst.box.style) inst.box.style.setProperty('--v', p);
    inst.box.setAttribute('aria-valuenow', n);
  },

  setQuietSnapshot(inst, n) {
    if (!this.matches(inst) || !inst.ready) return false;
    const clamped = clamp(+n || 0);
    const prevDepth = inst._vendorProgDepth || 0;
    inst._vendorProgDepth = prevDepth + 1;
    inst._progressGen = (inst._progressGen || 0) + 1;
    this.invalidateMetrics(inst);
    try {
      inst.p = clamped;
      inst.goal = clamped;
      if (clamped >= 1) {
        inst.doneAt = Math.max(inst.t || 0, 0.001);
        inst.said = true;
      } else if (typeof inst.clear === 'function') {
        inst.clear();
      } else {
        inst.doneAt = 0;
        inst.said = false;
      }
      this.snapSprings(inst, Boolean(inst.doneAt));
      this.syncDom(inst);
      this.deactivatePersist(inst);
      if (inst._backLayer) removeBackLayer(inst._backLayer);
      inst.sleep();
    } finally {
      inst._vendorProgDepth = prevDepth;
    }
    return true;
  },

  afterConnect(inst) {
    if (!inst || !inst.isConnected || !inst.ready) return;
    const hasDemo = typeof inst.hasAttribute === 'function' && inst.hasAttribute('demo');
    if (hasDemo) {
      if (calm) {
        this.onReducedMotion(inst);
      } else {
        if (this.isVisible(inst)) this.activatePersist(inst);
        inst.wake();
      }
      return;
    }
    const initialGoal = clamp(+inst.goal || 0);
    if (initialGoal > 0) {
      this.setQuietSnapshot(inst, initialGoal);
    } else {
      this.snapSprings(inst, false);
      this.syncDom(inst);
      this.deactivatePersist(inst);
      inst.sleep();
    }
  },

  afterSet(inst, clamped, instant, wasDone) {
    if (!inst || !inst.ready) return;
    if (wasDone && clamped >= 1) {
      return;
    }
    if (instant && clamped < 1) {
      this.snapSprings(inst, false);
      this.syncDom(inst);
      this.deactivatePersist(inst);
      if (inst._backLayer) removeBackLayer(inst._backLayer);
      inst.sleep();
      return;
    }
    if (calm || inCalmTimer) {
      const goal = clamp(+inst.goal || 0);
      inst.p = goal;
      const emitDone = !wasDone && goal >= 1;
      if (emitDone) {
        inst.doneAt = Math.max(inst.t || 0, 0.001);
        inst.said = true;
      }
      this.snapSprings(inst, Boolean(inst.doneAt));
      this.syncDom(inst);
      this.deactivatePersist(inst);
      inst.sleep();
      if (emitDone) {
        inst.emit('sakuga:done');
      }
      return;
    }
    const hasDemo = typeof inst.hasAttribute === 'function' && inst.hasAttribute('demo');
    if (inst.goal <= 0 && inst.p <= 0 && !inst.doneAt && !hasDemo) {
      this.snapSprings(inst, false);
      this.syncDom(inst);
      this.deactivatePersist(inst);
      inst.sleep();
      return;
    }
    this.syncDom(inst);
    if (inst.isConnected) {
      if (this.isVisible(inst)) this.activatePersist(inst);
      inst.wake();
    }
  },

  afterReset(inst) {
    if (!inst || !inst.ready) return;
    inst.doneAt = 0;
    inst.said = false;
    inst.p = 0;
    inst.goal = 0;
    this.snapSprings(inst, false);
    this.syncDom(inst);
    this.deactivatePersist(inst);
    if (inst._backLayer) removeBackLayer(inst._backLayer);
    inst.sleep();
    if (typeof inst.hasAttribute === 'function' && inst.hasAttribute('demo') && !calm && inst.isConnected) {
      if (this.isVisible(inst)) this.activatePersist(inst);
      inst.wake();
    }
  },

  onWakeVendor(inst) {
    if (inst._vendorProgDepth > 0) return true;
    if (calm || inCalmTimer) {
      this.onReducedMotion(inst);
      return true;
    }
    return false;
  },

  onTick(inst) {
    if (typeof inst.hasAttribute === 'function' && inst.hasAttribute('demo')) return true;
    if (!inst.isConnected) {
      this.deactivatePersist(inst);
      return false;
    }
    if (inst.doneAt) {
      const visible = this.isVisible(inst);
      const elapsed = (inst.t || 0) - inst.doneAt;
      const springsActive = inst._trackedSprings.some((sp) => !sp.settled(0.002, 0.02));
      const backActive = Boolean(inst._backLayer && inst._backLayer.live.length > 0);
      if ((!visible && elapsed >= 0.05) || (elapsed >= 1.5 && !springsActive && !backActive)) {
        this.snapSprings(inst, true);
        this.syncDom(inst);
        this.deactivatePersist(inst);
        return false;
      }
      return true;
    }
    if (inst.goal <= 0 && inst.p <= 0.0005 && Math.abs(inst.spd || 0) < 0.005) {
      const springsActive = inst._trackedSprings.some((sp) => !sp.settled(0.002, 0.02));
      if (!springsActive) {
        this.snapSprings(inst, false);
        this.syncDom(inst);
        this.deactivatePersist(inst);
        return false;
      }
    }
    return true;
  },

  onReducedMotion(inst) {
    this.deactivatePersist(inst);
    if (inst._backLayer) removeBackLayer(inst._backLayer);
    const wasDone = Boolean(inst.doneAt);
    const goal = clamp(+inst.goal || 0);
    inst.p = goal;
    const emitDone = !wasDone && goal >= 1;
    if (emitDone) {
      inst.doneAt = Math.max(inst.t || 0, 0.001);
      inst.said = true;
    }
    this.snapSprings(inst, Boolean(inst.doneAt));
    this.syncDom(inst);
    inst.sleep();
    if (emitDone) {
      inst.emit('sakuga:done');
    }
  },

  onResumeMotion(inst) {
    if (!inst.isConnected) return;
    const hasDemo = typeof inst.hasAttribute === 'function' && inst.hasAttribute('demo');
    if (!inst.doneAt && (inst.p < inst.goal || inst.p > 0 || hasDemo)) {
      if (this.isVisible(inst)) this.activatePersist(inst);
      inst.wake();
    }
  },

  onDisconnect(inst) {
    this.invalidateMetrics(inst);
    this.deactivatePersist(inst);
    if (inst._persistEntry) {
      inst._persistEntry.dead = true;
      inst._persistEntry = null;
    }
  },
};

if (typeof document.addEventListener === 'function') {
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'hidden') {
      for (const inst of mountedInstances) {
        if (vendorProgressAdapter.matches(inst)) {
          vendorProgressAdapter.deactivatePersist(inst);
        }
      }
    }
  });
}

function refreshLocale() {
  for (const inst of mountedInstances) {
    try {
      if (vendorProgressAdapter.matches(inst)) {
        vendorProgressAdapter.syncDisplayText(inst);
      } else if (vendorToastAdapter.matches(inst)) {
        vendorToastAdapter.syncLocale(inst);
      } else if (vendorTabsAdapter.matches(inst)) {
        vendorTabsAdapter.syncLabels(inst);
      }
    } catch (_err) {
      // Never break locale refresh on a component hook error.
    }
  }
}

if (typeof window.addEventListener === 'function') {
  window.addEventListener('studio:localechange', refreshLocale);
}

class Base extends HostBase {
  constructor() {
    super();
    this.ready = false;
    this.waiting = false;
    this._backLayer = null;
    this.tickFn = null;
    this._isVendorComponent = false;
    this._trackedSprings = [];
    this._trackedSquashies = [];
    this._calmHoldTimer = null;
    this._calmHoldGen = 0;
    this._calmHoldDeadline = 0;
    this._calmSyncPending = false;
    this._pendingReconnectDeadline = 0;
    if (typeof this.attachShadow === 'function') {
      this.root = this.attachShadow({ mode: 'open', delegatesFocus: !!this.constructor.delegates });
    } else {
      this.root = null;
    }
    if (this.constructor.formAssociated && typeof this.attachInternals === 'function') {
      this.internals = this.attachInternals();
    } else {
      this.internals = null;
    }
  }

  connectedCallback() {
    if (!this.ready && this.constructor.fromChildren && document.readyState === 'loading') {
      if (!this.waiting) {
        this.waiting = true;
        document.addEventListener('DOMContentLoaded', () => {
          this.waiting = false;
          if (this.isConnected) this.connectedCallback();
        }, { once: true });
      }
      return;
    }
    mountedInstances.add(this);
    if (!this.ready) {
      this.ready = true;
      const staticCss = typeof this.constructor.css === 'string' && this.constructor.css.trim()
        ? this.constructor.css
        : '';
      this._isVendorComponent = Boolean(staticCss);
      if (this.root) {
        if (staticCss) {
          const sheet = getStaticStyleSheet(this.constructor, staticCss);
          if (sheet && 'adoptedStyleSheets' in this.root) {
            this.root.adoptedStyleSheets = [sheet];
          }
          this.root.innerHTML = this.render();
        } else {
          const cssUrl = esc(getControlsCssUrl());
          this.root.innerHTML = `<link rel="stylesheet" href="${cssUrl}">${this.render()}`;
        }
      }
      const prevOwner = activeVendorSetupOwner;
      activeVendorSetupOwner = this._isVendorComponent ? this : null;
      if (vendorTabsAdapter.matches(this)) {
        vendorTabsAdapter.install(this);
      }
      try {
        this.setup();
      } finally {
        activeVendorSetupOwner = prevOwner;
      }
      if (vendorToastAdapter.matches(this)) {
        vendorToastAdapter.syncLocale(this);
      } else if (vendorTabsAdapter.matches(this)) {
        vendorTabsAdapter.observeOptions(this);
        vendorTabsAdapter.syncLabels(this);
      }
    } else if (typeof this.onReconnect === 'function') {
      this.onReconnect();
    }
    // Sleep-when-settled: do NOT register in `frames` or start RAF on mount!
  }

  disconnectedCallback() {
    mountedInstances.delete(this);
    if (this.tickFn) frames.delete(this.tickFn);
    if (vendorToastAdapter.matches(this)) {
      vendorToastAdapter.onDisconnect(this);
    } else if (vendorTabsAdapter.matches(this)) {
      vendorTabsAdapter.onDisconnect(this);
    } else if (vendorProgressAdapter.matches(this)) {
      vendorProgressAdapter.onDisconnect(this);
    }
    if (this._backLayer) removeBackLayer(this._backLayer);
  }

  onReconnect() {
    if (vendorToastAdapter.matches(this)) {
      vendorToastAdapter.onReconnect(this);
    } else if (vendorTabsAdapter.matches(this)) {
      vendorTabsAdapter.onReconnect(this);
    }
  }

  _wakeVendor() {
    if (!this.isConnected) return;
    if (vendorToastAdapter.matches(this)) {
      if (vendorToastAdapter.onWakeVendor(this)) return;
      this.wake();
      return;
    }
    if (vendorTabsAdapter.matches(this)) {
      if (vendorTabsAdapter.onWakeVendor(this)) return;
      this.wake();
      return;
    }
    if (vendorProgressAdapter.matches(this)) {
      if (vendorProgressAdapter.onWakeVendor(this)) return;
      this.wake();
      return;
    }
    if (calm || inCalmTimer) {
      for (const sq of this._trackedSquashies) sq.snap();
      for (const sp of this._trackedSprings) sp.snap();
      try {
        this.frame(0);
      } catch (_err) {
        // Ignore frame snap errors during reduced motion.
      }
      if (this.b && this.b.classList) this.b.classList.remove('inv');
      return;
    }
    this.wake();
  }

  wake() {
    if (!this.isConnected) return;
    if (calm) {
      this.onReducedMotion();
      return;
    }
    this.tickFn ||= (dt) => {
      const res = this.frame(dt);
      if (res !== undefined) return res;
      if (!this._isVendorComponent) return false;
      if (vendorToastAdapter.matches(this)) {
        return vendorToastAdapter.onTick(this);
      }
      if (vendorTabsAdapter.matches(this)) {
        return vendorTabsAdapter.onTick(this);
      }
      if (vendorProgressAdapter.matches(this)) {
        return vendorProgressAdapter.onTick(this);
      }
      if (!this._trackedSprings.length) return false;
      const active = this._trackedSprings.some((sp) => !sp.settled(0.001, 0.01));
      if (!active) {
        for (const sp of this._trackedSprings) sp.snap();
        this.frame(0);
        return false;
      }
      return true;
    };
    frames.add(this.tickFn);
    start();
  }

  sleep() {
    if (this.tickFn) frames.delete(this.tickFn);
  }

  onReducedMotion() {
    this.sleep();
    if (vendorToastAdapter.matches(this)) {
      vendorToastAdapter.onReducedMotion(this);
    } else if (vendorTabsAdapter.matches(this)) {
      vendorTabsAdapter.onReducedMotion(this);
    } else if (vendorProgressAdapter.matches(this)) {
      vendorProgressAdapter.onReducedMotion(this);
    } else if (this._isVendorComponent) {
      for (const sq of this._trackedSquashies) sq.snap();
      for (const sp of this._trackedSprings) sp.snap();
      if (this.ok && typeof this.ok.snap === 'function') this.ok.snap(0);
      if (this.b && this.b.classList) this.b.classList.remove('inv');
      try {
        this.frame(0);
      } catch (_err) {
        // Ignore frame cleanup errors.
      }
    }
    if (this._backLayer) removeBackLayer(this._backLayer);
  }

  click() {
    if (this._isVendorComponent && this.b && typeof this.b.click === 'function') {
      this.b.click();
      return;
    }
    if (typeof super.click === 'function') super.click();
  }

  $(s) { return this.root ? this.root.querySelector(s) : null; }
  $$(s) { return this.root ? [...this.root.querySelectorAll(s)] : []; }
  render() { return ''; }
  setup() {}
  frame() { return false; }

  backLayer() {
    if (!this.root) return null;
    if (!this._backLayer) {
      this._backLayer = { c: null, g: null, live: [], dirty: false, isFront: false, owner: this };
    }
    return this._backLayer;
  }

  emit(type, detail) {
    this.dispatchEvent(new CustomEvent(type, { bubbles: true, composed: true, detail }));
  }
}

const define = (tag, cls) => {
  if (vendorProgressAdapter.isClassMatch(tag, cls)) {
    vendorProgressAdapter.wrapClass(cls);
  } else if (vendorTabsAdapter.isClassMatch(tag, cls)) {
    vendorTabsAdapter.wrapClass(cls);
  }
  if (typeof customElements !== 'undefined' && customElements && !customElements.get(tag)) {
    customElements.define(tag, cls);
  }
};

const api = {
  version: 2,
  get paused() { return isPaused; },
  set paused(val) {
    isPaused = Boolean(val);
    if (isPaused) {
      stop();
    } else if (hasPendingWork()) {
      start();
    }
  },
  get P() { return P; },
  get calm() { return calm; },
  get now() { return now; },
  get isRunning() { return running; },
  get activeCount() { return layers.reduce((sum, L) => sum + L.live.length, 0); },
  get activeFrames() { return frames.size; },
  get canvas() { return front.c; },
  get controlsCssUrl() { return getControlsCssUrl(); },
  TAU, clamp, lerp, rnd, Spring,
  advance, later, persist, backLayer, clear, blob, shape,
  get g() { return g; },
  puff, burst, shards, ring, splash, slash, lines, ticks, donut, wob, kira, sfx, hollow, dotted,
  at, esc, squashy, Base, define,
  setProgressSnapshot: (el, n) => vendorProgressAdapter.setQuietSnapshot(el, n),
  refreshLocale,
  words: WORDS,
  paint: (name, { col, edge, dots } = {}) => word(name) && bake(name, col || P.sfx[0], edge || P.sfx[1], !!dots),
};

window.SakugaFX = api;
window.StoryAudiobookSakugaFX = api;
})();
