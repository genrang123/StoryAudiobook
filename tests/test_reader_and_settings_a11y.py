"""Focused browser and Node regressions for RC-02 (reader windowing), RC-03 (settings input a11y), and RC-07 (reduced-motion/autoscroll)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.web import WebService, create_server
from story_audiobook.web.config import JsonMachineSettings, WEB_SETTINGS_FILENAME
from story_audiobook.web.studio import WebStudioController

from _web_e2e_support import (
    E2E_SCRIPTS_DIR,
    WEB_ASSETS_DIR,
    build_silent_mp3_bytes,
    find_node_binary,
    require_browser_prereqs,
    resolve_artifact_dir,
    run_node_cdp_script,
    running_web_server,
)


def _seed_reader_workload(lib_dir: Path, *, long_spans: int = 260, short_spans: int = 45) -> tuple[str, int, int]:
    root = lib_dir / "reader-regression-proj"
    src_file = lib_dir / "reader-regression-source.txt"
    long_chunks = [
        f"Sentence {i + 1:03d}: The wind moved across the cedar bridge while the lanterns flickered along the river bank. "
        for i in range(long_spans)
    ]
    short_chunks = [
        f"Cue line {i + 1:02d}: A steady rhythmic passage spoken during reduced-motion playback verification. "
        for i in range(short_spans)
    ]
    long_text = "".join(long_chunks)
    short_text = "".join(short_chunks)
    src_file.write_text(long_text + "\n\n" + short_text, encoding="utf-8")

    project = Project(root, create=True)
    try:
        project.set_setting("project_title", "Reader Regression Workload")
        project.set_setting("source_language", "en")
        project.set_setting("target_language", TARGET)
        project.append_volume(
            src_file,
            [
                DraftChapter("Chapter 1 Long 260 Spans", long_text),
                DraftChapter("Chapter 2 Reduced Motion 45 Cues", short_text),
            ],
        )
        chapters = project.chapters()
        ch_long, ch_short = chapters[0], chapters[1]

        with project.script_transaction():
            for ch, chunks, label in (
                (ch_long, long_chunks, "Thẻ dài"),
                (ch_short, short_chunks, "Câu ngắn"),
            ):
                pos = 0
                analysis_spans: list[AnalysisSpan] = []
                for chunk in chunks:
                    end = pos + len(chunk)
                    analysis_spans.append(AnalysisSpan(pos, end, "narrator", ""))
                    pos = end
                project.apply_analysis(ch.id, 0, len(ch.text), analysis_spans, [], {})
                saved = project.spans(ch.id)
                for sp in saved:
                    project.db.execute(
                        "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR', emotion='neutral' WHERE id=?",
                        (sp.id,),
                    )
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?, 'analyze', '', 'done')",
                    (ch.id,),
                )
                project.save_generated(
                    ch.id,
                    TARGET,
                    {
                        sp.id: f"{label} #{idx + 1:03d} — Nội dung bản dịch tiếng Việt cho đoạn thứ {idx + 1} trong chương kiểm thử."
                        for idx, sp in enumerate(saved)
                    },
                )
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?, 'translate', ?, 'done')",
                    (ch.id, TARGET),
                )

            mp3_bytes = build_silent_mp3_bytes(115)
            for ch in (ch_long, ch_short):
                audio_path = project.audio_path(ch.id, TARGET)
                audio_path.parent.mkdir(parents=True, exist_ok=True)
                audio_path.write_bytes(mp3_bytes)
                st = audio_path.stat()
                spans = project.spans(ch.id, TARGET)
                sr = 24000
                total_frames = sr * 3
                step = max(1, total_frames // len(spans))
                cues = [
                    (idx, sp.id, idx * step, total_frames if idx == len(spans) - 1 else (idx + 1) * step)
                    for idx, sp in enumerate(spans)
                ]
                project.db.execute(
                    "INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,?)",
                    (ch.id, TARGET, f"fp-{ch.id}", 1),
                )
                project.db.execute(
                    "INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)",
                    (ch.id, "audio", TARGET, "done"),
                )
                project.save_chapter_audio_index(
                    ch.id,
                    TARGET,
                    audio_fingerprint=f"fp-{ch.id}",
                    file_size=st.st_size,
                    file_mtime_ns=st.st_mtime_ns,
                    sample_rate=sr,
                    frame_count=total_frames,
                    peaks=bytes([60] * 96),
                    cues=cues,
                )
        return root.name, ch_long.id, ch_short.id
    finally:
        project.close()


def test_reader_and_settings_a11y_js_syntax() -> None:
    node_bin, _ = find_node_binary()
    if node_bin is None:
        pytest.skip("node not installed")
    for path in (
        WEB_ASSETS_DIR / "reader.js",
        WEB_ASSETS_DIR / "components" / "sakuga-input.js",
        E2E_SCRIPTS_DIR / "reader_and_settings_a11y_check.mjs",
    ):
        proc = subprocess.run(
            [node_bin, "--check", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed for {path.name}:\n{proc.stderr}"


def test_reader_windowing_cache_bounds_stale_revision_and_races_node() -> None:
    node_bin, _ = find_node_binary()
    if node_bin is None:
        pytest.skip("node not installed")

    harness = r"""
const fs = require("node:fs");
const assert = require("node:assert/strict");

class FakeClassList {
  constructor() { this.set = new Set(); }
  add(...xs) { xs.forEach((x) => this.set.add(x)); }
  remove(...xs) { xs.forEach((x) => this.set.delete(x)); }
  contains(x) { return this.set.has(x); }
}

class FakeEl {
  constructor(tag, id = "") {
    this.tagName = String(tag).toUpperCase();
    this.id = id;
    this.hidden = false;
    this.disabled = false;
    this.title = "";
    this.scrollTop = 0;
    this.clientHeight = 600;
    this.scrollHeight = 67200;
    this.children = [];
    this.parentNode = null;
    this.attributes = {};
    this.dataset = {};
    this.style = { height: "0px" };
    this.listeners = {};
    this._text = "";
    this.classList = new FakeClassList();
    this.scrollIntoViewCalls = [];
  }
  get className() { return Array.from(this.classList.set).join(" "); }
  set className(v) { this.classList.set = new Set(String(v || "").split(/\s+/).filter(Boolean)); }
  get textContent() { return this.children.length ? this._text + this.children.map((c) => c.textContent).join("") : this._text; }
  set textContent(v) {
    this._text = String(v ?? "");
    this.children.forEach((c) => { c.parentNode = null; });
    this.children = [];
  }
  appendChild(c) {
    if (c && c._isFrag) { for (const x of c.children) this.appendChild(x); return c; }
    if (c.parentNode && c.parentNode !== this && c.parentNode.removeChild) c.parentNode.removeChild(c);
    c.parentNode = this;
    this.children.push(c);
    return c;
  }
  insertBefore(c, ref) {
    if (c.parentNode && c.parentNode.removeChild) c.parentNode.removeChild(c);
    c.parentNode = this;
    const idx = ref ? this.children.indexOf(ref) : -1;
    if (idx >= 0) this.children.splice(idx, 0, c);
    else this.children.push(c);
    return c;
  }
  removeChild(c) {
    const idx = this.children.indexOf(c);
    if (idx >= 0) this.children.splice(idx, 1);
    c.parentNode = null;
    return c;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k); }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  removeEventListener(type, fn) { this.listeners[type] = (this.listeners[type] || []).filter((f) => f !== fn); }
  dispatch(type, evt = {}) { (this.listeners[type] || []).forEach((fn) => fn(evt)); }
  matchesSelector(sel) {
    const attrM = sel.match(/^\.([a-z-]+)\[data-([a-z-]+)="([^"]+)"\]$/);
    if (attrM) {
      const key = attrM[2].replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      return this.classList.contains(attrM[1]) && String(this.dataset[key]) === attrM[3];
    }
    if (sel.startsWith(".")) return sel.slice(1).split(".").every((c) => this.classList.contains(c));
    return this.tagName === sel.toUpperCase();
  }
  querySelectorAll(sel) {
    const out = [];
    const walk = (n) => { for (const ch of n.children) { if (ch.matchesSelector(sel)) out.push(ch); walk(ch); } };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  scrollIntoView(opts) { this.scrollIntoViewCalls.push(opts); }
  focus() {}
}

const byId = new Map();
const mk = (tag, id) => { const e = new FakeEl(tag, id); byId.set(id, e); return e; };
const readerScroll = mk("section", "reader-scroll");
readerScroll.appendChild(mk("div", "reader-blocker-bar"));
readerScroll.appendChild(mk("div", "reader-empty"));
readerScroll.appendChild(mk("div", "reader-spacer-top"));
readerScroll.appendChild(mk("div", "reader-cards"));
readerScroll.appendChild(mk("div", "reader-spacer-bottom"));

let reducedMotion = false;
global.window = {
  matchMedia: () => ({ matches: reducedMotion }),
  addEventListener() {},
  removeEventListener() {},
  requestAnimationFrame(fn) { fn(); return 1; },
};
global.document = {
  body: new FakeEl("body"),
  getElementById: (id) => byId.get(id) || null,
  createElement: (tag) => new FakeEl(tag),
  createElementNS: (_ns, tag) => new FakeEl(tag),
  createDocumentFragment: () => ({ _isFrag: true, children: [], appendChild(c) { this.children.push(c); return c; } }),
};

eval(fs.readFileSync(process.argv[1], "utf8"));

function makeCards(chId, rev, offset, limit, total) {
  const cards = [];
  for (let i = offset; i < Math.min(total, offset + limit); i += 1) {
    cards.push({
      ordinal: i,
      span_id: chId * 10000 + i,
      role: "narrator",
      speaker_id: "SYS_NARRATOR",
      speaker_label: "Người kể chuyện",
      is_narrator: true,
      text: `${rev} ch${chId} card ${i}`,
    });
  }
  return cards;
}

(async () => {
  let revision = "rev-1";
  let totalCount = 600; // 12 pages
  let forceStaleOnce = false;
  let offset0Calls = 0;
  const deferredByKey = new Map();

  const apiRequest = async (url) => {
    const m = url.match(/chapters\/(\d+)\/reader\?offset=(\d+)&limit=(\d+)(?:&reader_revision=([^&]+))?/);
    const chId = Number(m[1]);
    const offset = Number(m[2]);
    const limit = Number(m[3]);
    const reqRev = m[4] ? decodeURIComponent(m[4]) : null;

    if (offset === 0) offset0Calls += 1;
    const key = `${chId}:${offset}`;
    if (deferredByKey.has(key)) {
      await deferredByKey.get(key);
    }
    if (offset > 0 && forceStaleOnce && reqRev !== revision) {
      const err = new Error("stale");
      err.code = "stale_revision";
      throw err;
    }
    return {
      reader_revision: revision,
      translation_state: "complete",
      translated_count: totalCount,
      total_count: totalCount,
      cards: makeCards(chId, revision, offset, limit, totalCount),
    };
  };

  window.StoryAudiobookReader.init({ apiRequest });
  await window.StoryAudiobookReader.loadChapter({
    projectId: "p1",
    chapter: { id: 1, title: "Ch 1" },
    audioAvailable: true,
    timingAvailable: true,
  });

  // 1) Jump across 12 pages: strictly contiguous, bounded DOM <= 150, bounded cache <= 6
  for (const ord of [0, 320, 580, 120, 450, 20, 510]) {
    await window.StoryAudiobookReader.jumpToOrdinal(ord);
    const st = window.StoryAudiobookReader.getState();
    assert.ok(st.mountedPages.length >= 1 && st.mountedPages.length <= 3, `Bounded mountedPages: ${st.mountedPages}`);
    for (let i = 1; i < st.mountedPages.length; i += 1) {
      assert.equal(st.mountedPages[i], st.mountedPages[i - 1] + 1, `Contiguous mountedPages: ${st.mountedPages}`);
    }
    assert.ok(st.mountedPages.includes(Math.floor(ord / 50)), `Expected target page mounted for ord=${ord}`);
    assert.ok(st.cachedPagesCount <= 6, `Cache must stay <= 6 pages, got ${st.cachedPagesCount}`);
    assert.ok(byId.get("reader-cards").querySelectorAll(".reader-card").length <= 150);
  }

  // 2) Stale revision during parallel multi-page jump reloads ONCE cleanly with new revision
  await window.StoryAudiobookReader.jumpToOrdinal(0);
  revision = "rev-2";
  forceStaleOnce = true;
  const reloadsBefore = offset0Calls;
  await window.StoryAudiobookReader.jumpToOrdinal(410);
  const reloadsDelta = offset0Calls - reloadsBefore;
  assert.equal(reloadsDelta, 1, `Parallel stale_revision must trigger exactly 1 reload, got ${reloadsDelta}`);
  assert.equal(window.StoryAudiobookReader.getState().readerRevision, "rev-2");
  const textsAfterRev = byId.get("reader-cards").querySelectorAll(".reader-card-text").map((n) => n.textContent);
  assert.ok(textsAfterRev.every((tx) => tx.startsWith("rev-2 ")), "Zero stale rev-1 cards allowed after revision reload");
  forceStaleOnce = false;

  // 3) Race protection: rapid setActiveCue(A) then setActiveCue(B) while A's fetch is delayed
  let resolveSlowA;
  const slowA = new Promise((r) => { resolveSlowA = r; });
  deferredByKey.set("1:350", slowA); // page 7 (ord 350..399)
  const pA = window.StoryAudiobookReader.setActiveCue({ span_id: 10360, ordinal: 360 }, { autoScroll: true });
  const pB = window.StoryAudiobookReader.setActiveCue({ span_id: 10010, ordinal: 10 }, { autoScroll: true });
  await pB;
  resolveSlowA();
  await pA;
  deferredByKey.clear();
  assert.ok(window.StoryAudiobookReader.getState().mountedPages.includes(0), "Newer cue B must win over delayed cue A");
  const activeCard = byId.get("reader-cards").querySelector(".reader-card.is-active-cue");
  assert.equal(Number(activeCard.dataset.ordinal), 10, "Active cue must remain ordinal 10");

  // 4) Reduced motion fallback scrollIntoView uses behavior='auto'
  reducedMotion = true;
  const targetCard = byId.get("reader-cards").querySelector('.reader-card[data-ordinal="25"]');
  await window.StoryAudiobookReader.setActiveCue({ span_id: 10025, ordinal: 25 }, { autoScroll: true });
  assert.equal(targetCard.scrollIntoViewCalls.at(-1).behavior, "auto", "Reduced motion must never request smooth scroll");

  console.log("READER_NODE_CONTRACTS_OK");
})();
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(WEB_ASSETS_DIR / "reader.js")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0 and "READER_NODE_CONTRACTS_OK" in proc.stdout, (
        f"Reader Node contracts failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )


def test_reader_windowing_reduced_motion_and_settings_a11y_real_browser(tmp_path: Path) -> None:
    """Real Chromium/Edge CDP regression for RC-02, RC-03, and RC-07."""
    node_bin, chrome_bin = require_browser_prereqs()

    lib_dir = tmp_path / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    machine = JsonMachineSettings(lib_dir / WEB_SETTINGS_FILENAME)
    proj_id, ch_long_id, ch_short_id = _seed_reader_workload(lib_dir)

    svc = WebService(
        lib_dir,
        machine=machine,
        installed_tts_fn=lambda _e: {},
        which_fn=lambda _c: None,
    )
    ctrl = WebStudioController(svc)
    server = create_server(library_dir=lib_dir, port=0, service=svc, studio_controller=ctrl)
    artifact_dir = resolve_artifact_dir(tmp_path)

    browser_cfg = {
        "chromeBin": chrome_bin,
        "baseUrl": server.url,
        "projectId": proj_id,
        "chLongId": ch_long_id,
        "chShortId": ch_short_id,
        "artifactDir": artifact_dir,
    }

    with running_web_server(server):
        proc = run_node_cdp_script(
            node_bin,
            E2E_SCRIPTS_DIR / "reader_and_settings_a11y_check.mjs",
            [json.dumps(browser_cfg, ensure_ascii=False)],
            timeout=95,
        )
        assert proc.returncode == 0 and "READER_AND_SETTINGS_A11Y_OK" in proc.stdout, (
            f"Real-browser RC-02/RC-03/RC-07 regression failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
