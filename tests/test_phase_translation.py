"""Focused tests for Phase 2 bilingual comparison (translation-compare API, phase-translation.js, & E2E layout)."""

from __future__ import annotations

from contextlib import closing
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import threading
from typing import Any

import pytest

from story_audiobook.pipeline.workflow import TARGET
from story_audiobook.projects import project_runs
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.registry import register_character
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.web import WebServer, WebService, create_server

from _web_e2e_support import (
    require_browser_prereqs,
    running_web_server,
)


class _FakeMachine:
    def __init__(self, values: dict[str, object] | None = None) -> None:
        self._values: dict[str, object] = dict(values or {})

    def value(self, key: str, defaultValue: Any = None) -> Any:
        return self._values.get(key, defaultValue)

    def contains(self, key: str) -> bool:
        return key in self._values

    def setValue(self, key: str, value: object) -> None:
        self._values[key] = value


def _ready_machine(tmp_path: Path) -> _FakeMachine:
    model_dir = tmp_path / "kokoro-model"
    model_dir.mkdir(exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    return _FakeMachine(
        {
            "quick/base_url": "http://127.0.0.1:18080/v1",
            "quick/model": "studio-model",
            "quick/mode": "prompt",
            "tts/engine": "kokoro",
            "tts/python": sys.executable,
            "tts/model": str(model_dir),
            "tts/device": "cpu",
            "tts/profiles/kokoro/python": sys.executable,
            "tts/profiles/kokoro/model": str(model_dir),
            "tts/profiles/kokoro/device": "cpu",
        }
    )


def _start_server(server: WebServer) -> threading.Thread:
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    t.start()
    return t


def _http(server: WebServer, method: str, path: str) -> tuple[int, dict[str, str], bytes]:
    host, port = server.server_address[0], int(server.server_address[1])
    conn = HTTPConnection(str(host), port, timeout=10)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
    finally:
        conn.close()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _seed_compare_project(tmp_path: Path, lib_dir: Path, project_name: str = "bilingual-demo") -> Path:
    proj_dir = lib_dir / project_name
    ch1_p1 = "The rain tapped softly against the library window.\n"
    ch1_p2 = "“Did you finish translating the manuscript?”"
    ch1_text = ch1_p1 + ch1_p2

    ch2_p1 = "First translated sentence.\n"
    ch2_p2 = "Second stale sentence.\n"
    ch2_p3 = "Third untranslated sentence."
    ch2_text = ch2_p1 + ch2_p2 + ch2_p3

    ch3_p1 = "Analyzed narrator line.\n"
    ch3_p2 = "“Analyzed dialogue line.”"
    ch3_text = ch3_p1 + ch3_p2

    ch4_text = "Opening paragraph before analysis.\n\nSecond paragraph before analysis."
    ch5_text = "   \n  "
    ch6_text = "Omitted appendix note."

    src1 = tmp_path / f"{project_name}-vol1.txt"
    src1.write_text(ch1_text + "\n" + ch2_text, encoding="utf-8")
    src2 = tmp_path / f"{project_name}-vol2.txt"
    src2.write_text("Volume 2 chapter line.", encoding="utf-8")

    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Bilingual Demo")
        proj.set_setting("source_language", "en")
        proj.set_setting("target_language", TARGET)
        proj.append_volume(
            src1,
            [
                DraftChapter("Chương 1: Đủ bản dịch", ch1_text, included=True),
                DraftChapter("Chương 2: Dịch dở và bản cũ", ch2_text, included=True),
                DraftChapter("Chương 3: Đã phân tích chưa dịch", ch3_text, included=True),
                DraftChapter("Chương 4: Chưa phân tích", ch4_text, included=True),
                DraftChapter("Chương 5: Trống", ch5_text, included=True),
                DraftChapter("Chương 6: Bỏ qua", ch6_text, included=False),
            ],
        )
        proj.append_volume(src2, [DraftChapter("Tập 2 - Chương 1", "Volume 2 chapter line.", included=True)])

        with proj.script_transaction():
            alice_pub = register_character(proj, "Alice", gender="female", traits="trầm tĩnh, kiên quyết")
            # Ch 1: complete translation (narrator + Alice)
            proj.apply_analysis(
                1,
                0,
                len(ch1_text),
                [
                    AnalysisSpan(0, len(ch1_p1), "narrator", "SYS_NARRATOR"),
                    AnalysisSpan(len(ch1_p1), len(ch1_text), "character", "Alice"),
                ],
                [],
                {},
            )
            c1_spans = proj.spans(1, TARGET)
            proj.db.execute(
                "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                (c1_spans[0].id,),
            )
            proj.db.execute(
                "UPDATE spans SET segment_type='dialogue', speaker_id=? WHERE id=?",
                (alice_pub, c1_spans[1].id),
            )
            proj.save_generated(
                1,
                TARGET,
                {
                    c1_spans[0].id: "Cơn mưa gõ nhẹ lên khung cửa sổ thư viện.",
                    c1_spans[1].id: "“Cậu đã dịch xong bản thảo chưa?”",
                },
            )
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'analyze','','done')")
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (1,'translate','vi','done')")

            # Ch 2: partial (span 1 fresh, span 2 stale, span 3 untranslated)
            o1 = len(ch2_p1)
            o2 = o1 + len(ch2_p2)
            proj.apply_analysis(
                2,
                0,
                len(ch2_text),
                [
                    AnalysisSpan(0, o1, "narrator", "SYS_NARRATOR"),
                    AnalysisSpan(o1, o2, "narrator", "SYS_NARRATOR"),
                    AnalysisSpan(o2, len(ch2_text), "narrator", "SYS_NARRATOR"),
                ],
                [],
                {},
            )
            c2_spans = proj.spans(2, TARGET)
            for sp in c2_spans:
                proj.db.execute(
                    "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                    (sp.id,),
                )
            proj.save_generated(
                2,
                TARGET,
                {
                    c2_spans[0].id: "Câu thứ nhất đã dịch mới.",
                    c2_spans[1].id: "Bản dịch cũ không được hiển thị như mới.",
                },
            )
            proj.db.execute(
                "UPDATE translations SET stale=1 WHERE span=? AND language=?",
                (c2_spans[1].id, TARGET),
            )
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (2,'analyze','','done')")

            # Ch 3: analyzed without any translations
            proj.apply_analysis(
                3,
                0,
                len(ch3_text),
                [
                    AnalysisSpan(0, len(ch3_p1), "narrator", "SYS_NARRATOR"),
                    AnalysisSpan(len(ch3_p1), len(ch3_text), "character", "Alice"),
                ],
                [],
                {},
            )
            c3_spans = proj.spans(3, TARGET)
            proj.db.execute(
                "UPDATE spans SET segment_type='narration', speaker_id='SYS_NARRATOR' WHERE id=?",
                (c3_spans[0].id,),
            )
            proj.db.execute(
                "UPDATE spans SET segment_type='dialogue', speaker_id=? WHERE id=?",
                (alice_pub, c3_spans[1].id),
            )
            proj.db.execute("INSERT OR REPLACE INTO chapter_runs VALUES (3,'analyze','','done')")

    return proj_dir


def test_phase_translation_asset_and_html_script_order(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    svc = WebService(lib_dir, machine=_ready_machine(tmp_path), which_fn=lambda _: "ffmpeg")
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        st_js, headers_js, body_js = _http(server, "GET", "/assets/phase-translation.js")
        assert st_js == 200
        assert "javascript" in headers_js["content-type"]
        assert b"StoryPhaseTranslation" in body_js

        st_html, _, body_html = _http(server, "GET", "/")
        assert st_html == 200
        html = body_html.decode("utf-8")
        pt_idx = html.index('<script src="/assets/phase-translation.js" defer></script>')
        reader_idx = html.index('<script src="/assets/reader.js" defer></script>')
        assert pt_idx < reader_idx
    finally:
        server.shutdown()
        server.server_close()


def test_translation_compare_states_and_reader_contract_isolation(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    _seed_compare_project(tmp_path, lib_dir)
    svc = WebService(lib_dir, machine=_ready_machine(tmp_path), which_fn=lambda _: "ffmpeg")
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        # 1) Chapter 1: complete translation, name-only speaker labels (no traits appended), accurate langs
        st1, _, raw1 = _http(server, "GET", "/api/projects/bilingual-demo/chapters/1/translation-compare")
        assert st1 == 200
        d1 = json.loads(raw1.decode("utf-8"))
        assert d1["source_mode"] == "spans"
        assert d1["analyzed"] is True
        assert d1["analysis_complete"] is True
        assert d1["translation_state"] == "complete"
        assert d1["source_language"] == "en"
        assert d1["source_language_label"] == "Tiếng Anh"
        assert d1["target_language"] == "vi"
        assert d1["target_language_label"] == "Tiếng Việt"
        assert d1["total_count"] == 2
        assert d1["translated_count"] == 2
        assert d1["stale_count"] == 0
        assert d1["pending_count"] == 0
        assert len(d1["rows"]) == 2
        assert d1["rows"][0]["speaker_label"] == "Người kể chuyện"
        assert d1["rows"][0]["source_text"] == "The rain tapped softly against the library window."
        assert d1["rows"][0]["translated_text"] == "Cơn mưa gõ nhẹ lên khung cửa sổ thư viện."
        assert d1["rows"][0]["translation_status"] == "translated"
        assert d1["rows"][1]["speaker_label"] == "Alice"
        assert "trầm tĩnh" not in d1["rows"][1]["speaker_label"]
        assert d1["rows"][1]["source_text"] == "“Did you finish translating the manuscript?”"
        assert d1["rows"][1]["translated_text"] == "“Cậu đã dịch xong bản thảo chưa?”"

        # Ordinary /reader MUST keep translation-only contract without leaking raw source_text!
        st_r1, _, raw_r1 = _http(server, "GET", "/api/projects/bilingual-demo/chapters/1/reader")
        assert st_r1 == 200
        r1 = json.loads(raw_r1.decode("utf-8"))
        assert r1["translation_state"] == "complete"
        assert len(r1["cards"]) == 2
        for card in r1["cards"]:
            assert "source_text" not in card
            assert "rain tapped" not in card["text"]

        # 2) Chapter 2: partial translation with 1 fresh, 1 stale (masked as pending/stale!), 1 missing
        st2, _, raw2 = _http(server, "GET", "/api/projects/bilingual-demo/chapters/2/translation-compare")
        assert st2 == 200
        d2 = json.loads(raw2.decode("utf-8"))
        assert d2["source_mode"] == "spans"
        assert d2["translation_state"] == "partial"
        assert d2["total_count"] == 3
        assert d2["translated_count"] == 1
        assert d2["stale_count"] == 1
        assert d2["pending_count"] == 2
        assert d2["rows"][0]["translation_status"] == "translated"
        assert d2["rows"][0]["translated_text"] == "Câu thứ nhất đã dịch mới."
        assert d2["rows"][1]["translation_status"] == "stale"
        assert d2["rows"][1]["stale"] is True
        assert d2["rows"][1]["translated_text"] is None
        assert d2["rows"][2]["translation_status"] == "pending"
        assert d2["rows"][2]["translated_text"] is None

        # Ordinary /reader on partial chapter MUST still return cards: []
        st_r2, _, raw_r2 = _http(server, "GET", "/api/projects/bilingual-demo/chapters/2/reader")
        assert st_r2 == 200
        assert json.loads(raw_r2.decode("utf-8"))["cards"] == []

        # 3) Chapter 3: analyzed without translation
        st3, _, raw3 = _http(server, "GET", "/api/projects/bilingual-demo/chapters/3/translation-compare")
        assert st3 == 200
        d3 = json.loads(raw3.decode("utf-8"))
        assert d3["source_mode"] == "spans"
        assert d3["analyzed"] is True
        assert d3["translation_state"] == "none"
        assert d3["translated_count"] == 0
        assert d3["pending_count"] == 2
        assert [r["speaker_label"] for r in d3["rows"]] == ["Người kể chuyện", "Alice"]
        assert all(r["translated_text"] is None and r["translation_status"] == "pending" for r in d3["rows"])

        # 4) Chapter 4: pre-analysis canonical raw source (never substituted as translation!)
        st4, _, raw4 = _http(server, "GET", "/api/projects/bilingual-demo/chapters/4/translation-compare")
        assert st4 == 200
        d4 = json.loads(raw4.decode("utf-8"))
        assert d4["source_mode"] == "raw_source"
        assert d4["analyzed"] is False
        assert d4["translation_state"] == "none"
        assert d4["total_count"] == 2
        assert [r["source_text"] for r in d4["rows"]] == [
            "Opening paragraph before analysis.",
            "Second paragraph before analysis.",
        ]
        assert all(
            r["span_id"] is None and r["translated_text"] is None and r["translation_status"] == "pending"
            for r in d4["rows"]
        )
        # Ordinary /reader on pre-analysis chapter MUST still return cards: []
        st_r4, _, raw_r4 = _http(server, "GET", "/api/projects/bilingual-demo/chapters/4/reader")
        assert st_r4 == 200
        assert json.loads(raw_r4.decode("utf-8"))["cards"] == []

        # 5) Chapter 5: empty chapter
        st5, _, raw5 = _http(server, "GET", "/api/projects/bilingual-demo/chapters/5/translation-compare")
        assert st5 == 200
        d5 = json.loads(raw5.decode("utf-8"))
        assert d5["source_mode"] == "empty"
        assert d5["total_count"] == 0
        assert d5["rows"] == []

        # 6) Chapter 6: omitted chapter still readable with included=False
        st6, _, raw6 = _http(server, "GET", "/api/projects/bilingual-demo/chapters/6/translation-compare")
        assert st6 == 200
        d6 = json.loads(raw6.decode("utf-8"))
        assert d6["included"] is False
        assert d6["source_mode"] == "raw_source"
        assert d6["rows"][0]["source_text"] == "Omitted appendix note."
        assert d6["rows"][0]["translated_text"] is None

        # 7) Volume & run validation guards
        st_vol, _, raw_vol = _http(
            server, "GET", "/api/projects/bilingual-demo/chapters/1/translation-compare?volume_id=2"
        )
        assert st_vol == 409
        assert json.loads(raw_vol.decode("utf-8"))["code"] == "stale_scope"

        st_run, _, raw_run = _http(
            server, "GET", "/api/projects/bilingual-demo/chapters/1/translation-compare?expected_run_number=9"
        )
        assert st_run == 409
        assert json.loads(raw_run.decode("utf-8"))["code"] == "stale_run"

        st_bad_off, _, _ = _http(
            server, "GET", "/api/projects/bilingual-demo/chapters/1/translation-compare?offset=-1"
        )
        assert st_bad_off == 400

        st_missing, _, _ = _http(
            server, "GET", "/api/projects/bilingual-demo/chapters/999/translation-compare"
        )
        assert st_missing == 404
    finally:
        server.shutdown()
        server.server_close()


def test_translation_compare_pagination_stale_revision_and_run_switch(tmp_path: Path) -> None:
    lib_dir = tmp_path / "lib"
    proj_dir = lib_dir / "long-chapter"
    lines = [f"Source line {i} with distinct content.\n" for i in range(1, 136)]
    ch_text = "".join(lines)
    raw_wall = " ".join(f"ParagraphWord{i}" for i in range(1, 260))  # > 3000 chars single block
    src = tmp_path / "long.txt"
    src.write_text(ch_text, encoding="utf-8")

    with Project(proj_dir, create=True) as proj:
        proj.set_setting("project_title", "Long Chapter")
        proj.append_volume(
            src,
            [
                DraftChapter("Chương dài", ch_text),
                DraftChapter("Chương khối dài chưa phân tích", raw_wall),
            ],
        )
        with proj.script_transaction():
            spans_in: list[AnalysisSpan] = []
            pos = 0
            for ln in lines:
                spans_in.append(AnalysisSpan(pos, pos + len(ln), "narrator", "SYS_NARRATOR"))
                pos += len(ln)
            proj.apply_analysis(1, 0, len(ch_text), spans_in, [], {})
            rows = proj.spans(1, TARGET)
            proj.save_generated(1, TARGET, {s.id: f"Câu dịch {idx}." for idx, s in enumerate(rows, 1)})

        # Create a 2nd run with distinct translation on span 1 to verify run isolation
        project_runs.new_run(proj)
        assert any(r.number == 2 and r.active for r in project_runs.list_runs(proj))
        with proj.script_transaction():
            proj.apply_analysis(1, 0, len(ch_text), spans_in, [], {})
            r2_spans = proj.spans(1, TARGET)
            proj.save_generated(
                1,
                TARGET,
                {
                    s.id: ("Bản dịch phiên bản 2." if idx == 1 else f"Câu dịch v2 {idx}.")
                    for idx, s in enumerate(r2_spans, 1)
                },
            )

    svc = WebService(lib_dir, machine=_ready_machine(tmp_path), which_fn=lambda _: "ffmpeg")
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        # Active run is #2 -> run #1 expectation is rejected as stale_run
        st_old_run, _, raw_old_run = _http(
            server, "GET", "/api/projects/long-chapter/chapters/1/translation-compare?expected_run_number=1"
        )
        assert st_old_run == 409
        assert json.loads(raw_old_run.decode("utf-8"))["code"] == "stale_run"

        # Active run #2 returns run #2 translation and caps limit to <= 100
        st_p1, _, raw_p1 = _http(
            server, "GET", "/api/projects/long-chapter/chapters/1/translation-compare?offset=0&limit=500&expected_run_number=2"
        )
        assert st_p1 == 200
        p1 = json.loads(raw_p1.decode("utf-8"))
        assert p1["active_run_number"] == 2
        assert p1["total_count"] == 135
        assert len(p1["rows"]) == 100
        assert p1["has_more"] is True
        assert p1["rows"][0]["translated_text"] == "Bản dịch phiên bản 2."
        rev = p1["reader_revision"]

        # Page 2 with matching revision returns remaining 35 rows in order
        st_p2, _, raw_p2 = _http(
            server,
            "GET",
            f"/api/projects/long-chapter/chapters/1/translation-compare?offset=100&limit=40&reader_revision={rev}",
        )
        assert st_p2 == 200
        p2 = json.loads(raw_p2.decode("utf-8"))
        assert len(p2["rows"]) == 35
        assert p2["has_more"] is False
        assert p2["rows"][0]["ordinal"] == 100
        assert p2["rows"][-1]["ordinal"] == 134

        # Wrong revision on offset > 0 returns 409 stale_revision
        st_stale, _, raw_stale = _http(
            server,
            "GET",
            "/api/projects/long-chapter/chapters/1/translation-compare?offset=40&limit=40&reader_revision=bad-rev",
        )
        assert st_stale == 409
        assert json.loads(raw_stale.decode("utf-8"))["code"] == "stale_revision"

        # Pre-analysis oversized single block splits cleanly into bounded chunks preserving all words
        st_raw, _, raw_wall_resp = _http(
            server, "GET", "/api/projects/long-chapter/chapters/2/translation-compare?offset=0&limit=40"
        )
        assert st_raw == 200
        wall_data = json.loads(raw_wall_resp.decode("utf-8"))
        assert wall_data["source_mode"] == "raw_source"
        assert wall_data["total_count"] >= 3
        assert all(len(r["source_text"]) <= 1200 for r in wall_data["rows"])
        rejoined = " ".join(r["source_text"] for r in wall_data["rows"])
        assert rejoined == raw_wall
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("legacy_version", [7, 11])
def test_translation_compare_legacy_v7_and_v11_zero_mutation(
    tmp_path: Path, legacy_version: int
) -> None:
    lib_dir = tmp_path / "lib"
    proj_dir = _seed_compare_project(tmp_path, lib_dir, project_name=f"legacy-cmp-v{legacy_version}")
    db_path = proj_dir / "project.db"

    with closing(sqlite3.connect(db_path)) as db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.executescript(
            """
            DROP TABLE IF EXISTS chapter_audio_cues;
            DROP TABLE IF EXISTS chapter_audio_index;
            DROP TABLE IF EXISTS studio_job;
            """
        )
        if legacy_version == 7:
            db.executescript(
                """
                DROP TABLE IF EXISTS script_chunks;
                DROP TABLE IF EXISTS script_warnings;
                DROP TABLE IF EXISTS volume_prescans;
                DROP TABLE IF EXISTS chapter_povs;
                """
            )
        db.execute(f"PRAGMA user_version = {legacy_version}")
        db.commit()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(db_path) + suffix)
        if sidecar.exists():
            sidecar.unlink()

    before_hash = _sha256_file(db_path)
    before_mtime = db_path.stat().st_mtime_ns

    svc = WebService(lib_dir, machine=_ready_machine(tmp_path), which_fn=lambda _: "ffmpeg")
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    _start_server(server)
    try:
        for ch_id, expected_mode, expected_state in (
            (1, "spans", "complete"),
            (2, "spans", "partial"),
            (4, "raw_source", "none"),
        ):
            st, _, raw = _http(
                server, "GET", f"/api/projects/legacy-cmp-v{legacy_version}/chapters/{ch_id}/translation-compare"
            )
            assert st == 200
            data = json.loads(raw.decode("utf-8"))
            assert data["source_mode"] == expected_mode
            assert data["translation_state"] == expected_state
    finally:
        server.shutdown()
        server.server_close()

    assert _sha256_file(db_path) == before_hash
    assert db_path.stat().st_mtime_ns == before_mtime
    assert not Path(str(db_path) + "-wal").exists()
    assert not Path(str(db_path) + "-shm").exists()


def test_phase_translation_js_behavior_via_node() -> None:
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node not installed")

    js_path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "story_audiobook"
        / "web"
        / "assets"
        / "phase-translation.js"
    )
    harness = r"""
const fs = require("fs");
const assert = require("assert");

class FakeElement {
  constructor(tag, id = "") {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.hidden = false;
    this.disabled = false;
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.listeners = {};
    this._textContent = "";
    this.className = "";
    this.scrollTop = 0;
    this.parentNode = null;
  }
  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this._textContent + this.children.map((c) => c.textContent).join("");
  }
  set textContent(val) {
    this._textContent = String(val ?? "");
    this.children = [];
  }
  appendChild(child) {
    if (child && child.tagName === "#FRAGMENT") {
      for (const c of child.children) {
        c.parentNode = this;
        this.children.push(c);
      }
      child.children = [];
      return child;
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  click() { for (const fn of (this.listeners.click || [])) fn({ target: this }); }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (sel === "#reader-scroll" && cur.id === "reader-scroll") return cur;
      cur = cur.parentNode;
    }
    return null;
  }
  findAll(pred, acc = []) {
    for (const c of this.children) {
      if (pred(c)) acc.push(c);
      c.findAll(pred, acc);
    }
    return acc;
  }
}

const scroller = new FakeElement("section", "reader-scroll");
const host = new FakeElement("section", "phase-translation-view");
host.hidden = true;
scroller.appendChild(host);

global.window = {};
global.document = {
  createElement: (tag) => new FakeElement(tag),
  createDocumentFragment: () => new FakeElement("#FRAGMENT"),
  getElementById: (id) => (id === "phase-translation-view" ? host : null),
};

const code = fs.readFileSync(process.argv[1], "utf8");
new Function(code)();

const api = global.window.StoryPhaseTranslation;
assert.ok(api && typeof api.sync === "function", "StoryPhaseTranslation.sync must be exposed");

function makeDetail(id, runNum = 1, rev = "scope-1") {
  return {
    id,
    title: `Book ${id}`,
    active_run_number: runNum,
    selected_volume_id: 1,
    scope_revision: rev,
  };
}
function makeChapter(id, extra = {}) {
  return Object.assign({
    id,
    index: id,
    volume_id: 1,
    title: `Chương ${id}`,
    included: true,
    has_text: true,
    analyze_state: "done",
    translate_state: "done",
    translation_state: "complete",
    translated_count: 2,
    total_span_count: 2,
  }, extra);
}

(async () => {
  // 1) Inactive sync makes 0 requests and hides host
  let calls = [];
  await api.sync({
    host,
    active: false,
    detail: makeDetail("p1"),
    chapter: makeChapter(1),
    apiRequest: async (url) => { calls.push(url); return {}; },
  });
  assert.strictEqual(calls.length, 0);
  assert.strictEqual(host.hidden, true);

  // 2) Active sync renders partial + stale + pending without substituting source into translation
  const partialResp = {
    project_id: "p1",
    active_run_number: 1,
    chapter_id: 2,
    chapter_title: "Chương 2",
    volume_id: 1,
    included: true,
    source_language: "ja",
    source_language_label: "Tiếng Nhật",
    target_language: "vi",
    target_language_label: "Tiếng Việt",
    reader_revision: "rev-ch2",
    source_mode: "spans",
    analyzed: true,
    analysis_complete: true,
    translation_state: "partial",
    translated_count: 1,
    stale_count: 1,
    pending_count: 2,
    total_count: 3,
    offset: 0,
    limit: 40,
    has_more: false,
    rows: [
      { ordinal: 0, span_id: 10, row_key: "span:10", speaker_label: "Alice", source_text: "おはようございます。", translated_text: "Chào buổi sáng.", translation_status: "translated", stale: false },
      { ordinal: 1, span_id: 11, row_key: "span:11", speaker_label: "Người kể chuyện", source_text: "雨が降った。", translated_text: null, translation_status: "stale", stale: true },
      { ordinal: 2, span_id: 12, row_key: "span:12", speaker_label: "Bob", source_text: "行きましょう。", translated_text: null, translation_status: "pending", stale: false },
    ],
  };
  await api.sync({
    host,
    active: true,
    detail: makeDetail("p1"),
    chapter: makeChapter(2, { translation_state: "partial", translated_count: 1, total_span_count: 3 }),
    apiRequest: async (url) => { calls.push(url); return partialResp; },
  });
  assert.strictEqual(host.hidden, false);
  const rows = host.findAll((el) => el.className.includes("pt-row "));
  assert.strictEqual(rows.length, 3);
  const srcEls = host.findAll((el) => el.className.includes("pt-source"));
  assert.strictEqual(srcEls[0].getAttribute("lang"), "ja");
  const trCells = host.findAll((el) => el.className.includes("pt-cell-translation"));
  assert.ok(trCells[0].textContent.includes("Chào buổi sáng."));
  assert.ok(!trCells[1].textContent.includes("雨が降った。"), "Stale row must never show source text in translation column");
  assert.ok(trCells[1].textContent.includes("Chờ dịch lại"));
  assert.ok(!trCells[2].textContent.includes("行きましょう。"), "Pending row must never substitute source as translation");
  assert.ok(trCells[2].textContent.includes("Chờ dịch"));

  // 3) Rapid chapter switch: slow Ch 1 aborted/ignored when Ch 3 completes first
  let resolveSlow;
  let slowAborted = false;
  const slowPromise = api.sync({
    host,
    active: true,
    detail: makeDetail("p1"),
    chapter: makeChapter(1),
    apiRequest: (url, { signal }) => new Promise((resolve, reject) => {
      if (signal) signal.addEventListener("abort", () => { slowAborted = true; const e = new Error("aborted"); e.name = "AbortError"; reject(e); });
      resolveSlow = () => resolve({
        ...partialResp,
        chapter_id: 1,
        total_count: 1,
        rows: [{ ordinal: 0, span_id: 1, row_key: "span:1", speaker_label: "Old", source_text: "STALE_CH1", translated_text: "STALE_TR1", translation_status: "translated", stale: false }],
      });
    }),
  });
  await api.sync({
    host,
    active: true,
    detail: makeDetail("p1"),
    chapter: makeChapter(3),
    apiRequest: async () => ({
      ...partialResp,
      chapter_id: 3,
      source_language: "",
      source_language_label: "",
      total_count: 1,
      translated_count: 0,
      stale_count: 0,
      pending_count: 1,
      source_mode: "raw_source",
      analyzed: false,
      translation_state: "none",
      rows: [{ ordinal: 0, span_id: null, row_key: "source:0", speaker_label: "", source_text: "FRESH_CH3_RAW", translated_text: null, translation_status: "pending", stale: false }],
    }),
  });
  if (resolveSlow) resolveSlow();
  await slowPromise;
  assert.strictEqual(slowAborted, true, "Previous chapter fetch should be aborted on rapid switch");
  assert.ok(host.textContent.includes("FRESH_CH3_RAW"));
  assert.ok(!host.textContent.includes("STALE_CH1"), "Stale Ch 1 text must never overwrite Ch 3");
  const unknownLangSrc = host.findAll((el) => el.className.includes("pt-source"))[0];
  assert.strictEqual(unknownLangSrc.getAttribute("lang"), "", "Unknown source language must set lang=''");

  // 4) Long chapter pagination (105 rows -> <= 40 rows mounted) + 409 stale_revision auto-reload (keeping expected_run_number!)
  let pageRequests = [];
  let revVersion = 1;
  const pagedApi = async (url) => {
    pageRequests.push(url);
    const u = new URL("http://127.0.0.1" + url);
    assert.strictEqual(u.searchParams.get("expected_run_number"), "1", "expected_run_number must always be pinned");
    const offset = Number(u.searchParams.get("offset") || 0);
    const limit = Number(u.searchParams.get("limit") || 40);
    const reqRev = u.searchParams.get("reader_revision") || "";
    if (offset === 40 && reqRev === "rev-v1") {
      revVersion = 2;
      const err = new Error("stale");
      err.status = 409;
      err.code = "stale_revision";
      throw err;
    }
    const count = Math.min(limit, 105 - offset);
    const pageRows = Array.from({ length: count }, (_, i) => ({
      ordinal: offset + i,
      span_id: 1000 + offset + i,
      row_key: `span:${1000 + offset + i}`,
      speaker_label: "Người kể chuyện",
      source_text: `Long src ${offset + i + 1}`,
      translated_text: `Long vi v${revVersion} ${offset + i + 1}`,
      translation_status: "translated",
      stale: false,
    }));
    return {
      project_id: "p2",
      active_run_number: 1,
      chapter_id: 9,
      chapter_title: "Long Ch 9",
      volume_id: 1,
      included: true,
      source_language: "en",
      source_language_label: "Tiếng Anh",
      target_language: "vi",
      target_language_label: "Tiếng Việt",
      reader_revision: `rev-v${revVersion}`,
      source_mode: "spans",
      analyzed: true,
      analysis_complete: true,
      translation_state: "complete",
      translated_count: 105,
      stale_count: 0,
      pending_count: 0,
      total_count: 105,
      offset,
      limit,
      has_more: offset + count < 105,
      rows: pageRows,
    };
  };
  await api.sync({
    host,
    active: true,
    detail: makeDetail("p2"),
    chapter: makeChapter(9, { translated_count: 105, total_span_count: 105 }),
    apiRequest: pagedApi,
  });
  assert.strictEqual(host.findAll((el) => el.className.includes("pt-row ")).length, 40);
  // Click Next -> triggers 409 stale_revision on rev-v1 -> auto reloads cleanly from offset=0 with rev-v2
  const nextBtn1 = host.findAll((el) => el.dataset && el.dataset.ptAction === "next")[0];
  assert.ok(nextBtn1 && !nextBtn1.disabled);
  nextBtn1.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.ok(host.textContent.includes("Nội dung chương vừa cập nhật."));
  assert.ok(host.textContent.includes("Long vi v2 1"));
  // Click Next again -> advances to page 2 with rev-v2 and still bounds mounted DOM to 40 rows
  const nextBtn2 = host.findAll((el) => el.dataset && el.dataset.ptAction === "next")[0];
  nextBtn2.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(host.findAll((el) => el.className.includes("pt-row ")).length, 40);
  assert.ok(host.textContent.includes("Long vi v2 41"));
  assert.ok(!host.textContent.includes("Long vi v2 1 "));

  // 5) 409 stale_run NEVER bypasses expected_run_number and renders refresh guidance without bypass retry button
  await api.sync({
    host,
    active: true,
    detail: makeDetail("p-stale", 1),
    chapter: makeChapter(4),
    apiRequest: async (url) => {
      assert.ok(url.includes("expected_run_number=1"));
      const err = new Error("stale run");
      err.status = 409;
      err.code = "stale_run";
      throw err;
    },
  });
  assert.strictEqual(host.findAll((el) => el.className.includes("pt-row ")).length, 0);
  assert.ok(host.textContent.includes("Làm mới"));
  assert.strictEqual(host.findAll((el) => el.tagName === "BUTTON").length, 0, "stale_run must not offer a bypass retry button");

  // 6) Transient error renders retry button pinned to same expected_run_number
  let failOnce = true;
  await api.sync({
    host,
    active: true,
    detail: makeDetail("p3", 2),
    chapter: makeChapter(5),
    apiRequest: async (url) => {
      assert.ok(url.includes("expected_run_number=2"), "Retry must keep expected_run_number pinned");
      if (failOnce) {
        failOnce = false;
        const err = new Error("Mạng tạm gián đoạn");
        err.status = 500;
        err.code = "internal_error";
        throw err;
      }
      return { ...partialResp, project_id: "p3", active_run_number: 2, chapter_id: 5 };
    },
  });
  assert.strictEqual(host.findAll((el) => el.className.includes("pt-row ")).length, 0);
  assert.ok(host.textContent.includes("Mạng tạm gián đoạn"));
  const retryBtn = host.findAll((el) => el.className === "pt-btn")[0];
  assert.ok(retryBtn);
  retryBtn.click();
  await new Promise((r) => setTimeout(r, 20));
  assert.strictEqual(host.findAll((el) => el.className.includes("pt-row ")).length, 3);

  console.log("PHASE_TRANSLATION_NODE_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    res = subprocess.run(
        [node_bin, "-e", harness, str(js_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert res.returncode == 0, f"Node harness failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "PHASE_TRANSLATION_NODE_OK" in res.stdout


def test_phase_translation_real_browser_desktop_and_390px_layout(tmp_path: Path) -> None:
    node_bin, chrome_bin = require_browser_prereqs()
    lib_dir = tmp_path / "lib"
    proj_dir = _seed_compare_project(tmp_path, lib_dir, project_name="browser-bilingual")
    # Also add a long chapter (95 spans) with a very long unbroken token to test wrapping & bounded DOM
    long_lines = [
        f"Sentence {i}: https://example.local/superlongunbrokensegmenttoken_{'x' * 55}_{i}\n"
        for i in range(1, 96)
    ]
    long_text = "".join(long_lines)
    with Project(proj_dir, create=False) as proj:
        proj.set_setting("quick_run_volume", "1")
        with proj.script_transaction():
            proj.db.execute(
                "INSERT INTO chapters(volume_id,run_number,title,text,included) VALUES (1,1,?,?,1)",
                ("Chương dài kiểm tra cuộn", long_text),
            )
            long_ch_id = int(proj.db.execute("SELECT last_insert_rowid()").fetchone()[0])
            spans_in: list[AnalysisSpan] = []
            pos = 0
            for ln in long_lines:
                spans_in.append(AnalysisSpan(pos, pos + len(ln), "narrator", "SYS_NARRATOR"))
                pos += len(ln)
            proj.apply_analysis(long_ch_id, 0, len(long_text), spans_in, [], {})
            long_spans = proj.spans(long_ch_id, TARGET)
            proj.save_generated(
                long_ch_id,
                TARGET,
                {
                    s.id: f"Đoạn dịch {idx}: KhongCoKhoangTrang_{'y' * 55}_{idx}"
                    for idx, s in enumerate(long_spans, 1)
                },
            )

    svc = WebService(lib_dir, machine=_ready_machine(tmp_path), which_fn=lambda _: "ffmpeg")
    server = create_server(library_dir=lib_dir, port=0, service=svc)
    cdp_harness = (Path(__file__).resolve().parent / "e2e" / "cdp_harness.mjs").as_uri()
    check_script = f"""
import assert from "node:assert/strict";
import {{ withBrowserSession }} from {json.dumps(cdp_harness)};

const cfg = JSON.parse(process.argv[2]);

async function checkSideBySideLayout(session, label, expectedRows) {{
  const m = await session.evalJs(`(() => {{
    const scroll = document.getElementById("reader-scroll");
    const host = document.getElementById("phase-translation-view");
    const rows = Array.from(host.querySelectorAll(".pt-row"));
    const headCols = Array.from(host.querySelectorAll(".pt-col-head")).map((el) => el.getBoundingClientRect());
    const rowMetrics = rows.slice(0, 6).map((row) => {{
      const sRect = row.querySelector(".pt-cell-source").getBoundingClientRect();
      const tRect = row.querySelector(".pt-cell-translation").getBoundingClientRect();
      return {{
        topDiff: Math.abs(sRect.top - tRect.top),
        gap: tRect.left - sRect.right,
        sWidth: sRect.width,
        tWidth: tRect.width,
        sRightOverflow: sRect.right - host.getBoundingClientRect().right,
        tRightOverflow: tRect.right - host.getBoundingClientRect().right,
      }};
    }});
    return {{
      docOverflow: document.documentElement.scrollWidth - window.innerWidth,
      scrollOverflow: scroll.scrollWidth - scroll.clientWidth,
      hostOverflow: host.scrollWidth - host.clientWidth,
      rowCount: rows.length,
      headTopDiff: headCols.length === 2 ? Math.abs(headCols[0].top - headCols[1].top) : 999,
      headGap: headCols.length === 2 ? headCols[1].left - headCols[0].right : -1,
      rowMetrics,
      inlineStyleCount: document.querySelectorAll("head style, body style").length,
    }};
  }})()`);

  assert.equal(m.inlineStyleCount, 0, `[${{label}}] Zero inline <style> tags allowed`);
  assert.equal(m.rowCount, expectedRows, `[${{label}}] Expected ${{expectedRows}} mounted rows, got ${{m.rowCount}}`);
  assert.ok(m.docOverflow <= 1, `[${{label}}] Document horizontal overflow: ${{m.docOverflow}}px`);
  assert.ok(m.scrollOverflow <= 1, `[${{label}}] Reader scroll horizontal overflow: ${{m.scrollOverflow}}px`);
  assert.ok(m.hostOverflow <= 1, `[${{label}}] Comparison host horizontal overflow: ${{m.hostOverflow}}px`);
  assert.ok(m.headTopDiff <= 2 && m.headGap >= 0, `[${{label}}] Column headers not side-by-side: diff=${{m.headTopDiff}}, gap=${{m.headGap}}`);
  for (const [idx, r] of m.rowMetrics.entries()) {{
    assert.ok(r.topDiff <= 2, `[${{label}}] Row #${{idx}} misaligned vertically: ${{r.topDiff}}px`);
    assert.ok(r.gap >= 0, `[${{label}}] Row #${{idx}} columns overlap/stacked: gap=${{r.gap}}px`);
    assert.ok(r.sWidth >= 120 && r.tWidth >= 120, `[${{label}}] Row #${{idx}} column too narrow: s=${{r.sWidth}}, t=${{r.tWidth}}`);
    assert.ok(r.tRightOverflow <= 2, `[${{label}}] Row #${{idx}} overflows host right edge by ${{r.tRightOverflow}}px`);
  }}
}}

await withBrowserSession(
  {{
    chromeBin: cfg.chromeBin,
    viewport: {{ width: 1440, height: 900, deviceScaleFactor: 1, mobile: false }},
    reducedMotion: false,
    sessionLabel: "phase-translation-qa",
  }},
  async (session) => {{
    await session.navigate(cfg.baseUrl);
    await session.waitFor(
      `document.readyState === "complete" && Boolean(window.StoryPhaseTranslation) && document.querySelectorAll("#chapter-list .chapter-item").length >= 6`,
      {{ timeoutMs: 10000, label: "studio loaded with bilingual project" }},
    );

    await session.evalJs(`document.getElementById('phase-strip').shadowRoot.querySelector('[role="tab"][data-value="translate"]').click()`);
    async function openChapter(chapterId) {{
      await session.evalJs(`(() => {{
        const drawer = document.getElementById('library-drawer');
        if (window.innerWidth < 768 && !drawer.classList.contains('is-drawer-open')) {{
          document.getElementById('rail-toggle-btn').click();
        }}
        document.querySelector('#chapter-list .chapter-item[data-chapter-id="${{chapterId}}"]').click();
      }})()`);
      await session.waitFor(`document.querySelector('#phase-translation-view:not([hidden]) .pt-shell')?.dataset.chapterId === "${{chapterId}}"`, {{
        timeoutMs: 8000, label: "bilingual reader shows chapter " + chapterId,
      }});
    }}

    // 1) Desktop 1440px: complete chapter, partial+stale, pre-analysis raw source
    await openChapter(1);
    await checkSideBySideLayout(session, "desktop-complete", 2);

    await openChapter(2);
    await checkSideBySideLayout(session, "desktop-partial-stale", 3);

    await openChapter(4);
    await checkSideBySideLayout(session, "desktop-pre-analysis-raw", 2);

    // 2) Long chapter bounded pagination (95 spans -> 40 mounted on page 1, 40 on page 2)
    await openChapter(cfg.longChapterId);
    await checkSideBySideLayout(session, "desktop-long-p1", 40);

    await session.evalJs(`document.querySelector('#phase-translation-view [data-pt-action="next"]').click()`);
    await session.waitFor(`document.querySelector('#phase-translation-view .pt-shell')?.dataset.page === "1"`, {{
      timeoutMs: 5000,
      label: "advance to page 2",
    }});
    await checkSideBySideLayout(session, "desktop-long-p2", 40);

    // 3) Mobile 390x844 phone viewport: side-by-side per-span columns with 0px horizontal overflow!
    await session.setViewport({{ width: 390, height: 844, deviceScaleFactor: 2, mobile: true }});
    await checkSideBySideLayout(session, "mobile-390-long-p2", 40);

    await openChapter(2);
    await checkSideBySideLayout(session, "mobile-390-partial", 3);
  }},
);
console.log("PHASE_TRANSLATION_BROWSER_OK");
"""
    script_path = tmp_path / "check_phase_translation_browser.mjs"
    script_path.write_text(check_script, encoding="utf-8")

    with running_web_server(server) as srv:
        payload = json.dumps(
            {
                "baseUrl": srv.url,
                "chromeBin": chrome_bin,
                "longChapterId": long_ch_id,
            }
        )
        res = subprocess.run(
            [node_bin, str(script_path), payload],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert res.returncode == 0, f"Browser check failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
        assert "PHASE_TRANSLATION_BROWSER_OK" in res.stdout
