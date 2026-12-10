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

from _studio_browser_harness import run_studio_browser_unit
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
    repo_root = Path(__file__).resolve().parents[1]
    assert (repo_root / "frontend" / "src" / "features" / "reader" / "reader.jsx").is_file()
    assert (repo_root / "frontend" / "src" / "shared" / "sakuga" / "input.jsx").is_file()
    for path in (
        WEB_ASSETS_DIR / "studio-react.js",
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


def test_reader_windowing_cache_bounds_stale_revision_and_races_node(tmp_path: Path) -> None:
    pre_setup_js = r"""
window.__reducedMotion = false;
window.matchMedia = () => ({
  matches: window.__reducedMotion,
  media: "(prefers-reduced-motion: reduce)",
  addEventListener() {},
  removeEventListener() {},
});
window.__scrollToCalls = [];
const origScrollTo = Element.prototype.scrollTo;
Element.prototype.scrollTo = function(...args) {
  window.__scrollToCalls.push({ el: this, args });
  if (typeof origScrollTo === "function") {
    return origScrollTo.apply(this, args);
  }
};
window.__scrollIntoViewCalls = new WeakMap();
const origScrollIntoView = Element.prototype.scrollIntoView;
Element.prototype.scrollIntoView = function(opts) {
  let list = window.__scrollIntoViewCalls.get(this);
  if (!list) {
    list = [];
    window.__scrollIntoViewCalls.set(this, list);
  }
  list.push(opts);
  if (typeof origScrollIntoView === "function") {
    return origScrollIntoView.call(this, opts);
  }
};
"""
    test_js = r"""
const { assert, flush, byId } = window.__studioTest;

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

let revision = "rev-1";
const totalCount = 600; // 12 pages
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

const fixture = window.__studioFixture.mountFeatureFixture({ features: ["reader"] });
const reader = fixture.services.reader;

reader.init({ apiRequest });
await reader.loadChapter({
  projectId: "p1",
  chapter: { id: 1, title: "Ch 1" },
  audioAvailable: true,
  timingAvailable: true,
});
await flush();

// 1) Jump across 12 pages: strictly contiguous, bounded DOM <= 150, bounded cache <= 6
for (const ord of [0, 320, 580, 120, 450, 20, 510]) {
  await reader.jumpToOrdinal(ord);
  await flush();
  const st = reader.getState();
  assert.ok(st.mountedPages.length >= 1 && st.mountedPages.length <= 3, `Bounded mountedPages: ${st.mountedPages}`);
  for (let i = 1; i < st.mountedPages.length; i += 1) {
    assert.equal(st.mountedPages[i], st.mountedPages[i - 1] + 1, `Contiguous mountedPages: ${st.mountedPages}`);
  }
  assert.ok(st.mountedPages.includes(Math.floor(ord / 50)), `Expected target page mounted for ord=${ord}`);
  assert.ok(st.cachedPagesCount <= 6, `Cache must stay <= 6 pages, got ${st.cachedPagesCount}`);
  assert.ok(byId("reader-cards").querySelectorAll(".reader-card").length <= 150);
}

// 2) Stale revision during parallel multi-page jump reloads ONCE cleanly with new revision
await reader.jumpToOrdinal(0);
await flush();
revision = "rev-2";
forceStaleOnce = true;
const reloadsBefore = offset0Calls;
await reader.jumpToOrdinal(410);
await flush();
const reloadsDelta = offset0Calls - reloadsBefore;
assert.equal(reloadsDelta, 1, `Parallel stale_revision must trigger exactly 1 reload, got ${reloadsDelta}`);
assert.equal(reader.getState().readerRevision, "rev-2");
const textsAfterRev = Array.from(byId("reader-cards").querySelectorAll(".reader-card-text")).map((n) => n.textContent);
assert.ok(textsAfterRev.length > 0 && textsAfterRev.every((tx) => tx.startsWith("rev-2 ")), "Zero stale rev-1 cards allowed after revision reload");
forceStaleOnce = false;

// 3) Race protection: rapid setActiveCue(A) then setActiveCue(B) while A's fetch is delayed
let resolveSlowA;
const slowA = new Promise((r) => { resolveSlowA = r; });
deferredByKey.set("1:350", slowA); // page 7 (ord 350..399)
const pA = reader.setActiveCue({ span_id: 10360, ordinal: 360 }, { autoScroll: true });
const pB = reader.setActiveCue({ span_id: 10010, ordinal: 10 }, { autoScroll: true });
await pB;
resolveSlowA();
await pA;
await flush();
deferredByKey.clear();
assert.ok(reader.getState().mountedPages.includes(0), "Newer cue B must win over delayed cue A");
const activeCard = byId("reader-cards").querySelector(".reader-card.is-active-cue");
assert.ok(activeCard, "Active cue card must be rendered");
assert.equal(Number(activeCard.dataset.ordinal), 10, "Active cue must remain ordinal 10");

// 4) Reduced motion never requests smooth scroll (both primary scrollTop path and scrollIntoView fallback)
window.__reducedMotion = true;
window.__scrollToCalls.length = 0;
const readerScroll = byId("reader-scroll");
const targetCard = byId("reader-cards").querySelector('.reader-card[data-ordinal="25"]');
assert.ok(targetCard, "Target card ordinal 25 must be mounted");
await reader.setActiveCue({ span_id: 10025, ordinal: 25 }, { autoScroll: true });
await flush();
assert.equal(
  window.__scrollToCalls.some((c) => c.el === readerScroll && c.args[0] && c.args[0].behavior === "smooth"),
  false,
  "Reduced motion must never request smooth scrollTo",
);
assert.ok(readerScroll.scrollTop > 0, "Reduced motion must still center target card synchronously via scrollTop");

// Fallback path when container rect is collapsed (0 height) uses scrollIntoView({ behavior: 'auto' })
const origRect = readerScroll.getBoundingClientRect.bind(readerScroll);
readerScroll.getBoundingClientRect = () => ({ left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 });
try {
  const targetCard26 = byId("reader-cards").querySelector('.reader-card[data-ordinal="26"]');
  assert.ok(targetCard26, "Target card ordinal 26 must be mounted");
  await reader.setActiveCue({ span_id: 10026, ordinal: 26 }, { autoScroll: true });
  await flush();
  const calls = window.__scrollIntoViewCalls.get(targetCard26) || [];
  assert.ok(calls.length > 0, "Expected scrollIntoView fallback when container rect is collapsed");
  assert.equal(calls.at(-1).behavior, "auto", "Reduced motion fallback must never request smooth scroll");
} finally {
  readerScroll.getBoundingClientRect = origRect;
}
"""
    run_studio_browser_unit(
        session_label="reader-windowing-unit",
        tmp_path=tmp_path,
        cases=[
            {
                "name": "reader-windowing-contracts",
                "bodyMode": "custom",
                "bodyHtml": (
                    '<section id="reader-scroll" style="height:600px;overflow:auto;">'
                    '<div id="reader-blocker-bar"></div>'
                    '<div id="reader-empty"></div>'
                    '<div id="reader-spacer-top"></div>'
                    '<div id="reader-cards"></div>'
                    '<div id="reader-spacer-bottom"></div>'
                    "</section>"
                ),
                "preReactSetupJs": pre_setup_js,
                "testJs": test_js,
            }
        ],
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
