"""Focused tests for Studio workspace i18n (app.js top/workspace block + i18n-workspace.js)."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import textwrap

import pytest

WEB_ASSETS_DIR = Path(__file__).resolve().parents[1] / "src" / "story_audiobook" / "web" / "assets"


def _run_node(script: str) -> subprocess.CompletedProcess[str]:
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node not installed")
    proc = subprocess.run(
        [node_bin, "-"],
        input=script,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node script failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return proc


def test_workspace_js_syntax_and_catalog_coverage() -> None:
    node_bin = shutil.which("node")
    if node_bin is None:
        pytest.skip("node not installed")

    for name in ("app.js", "i18n-workspace.js"):
        proc = subprocess.run(
            [node_bin, "--check", str(WEB_ASSETS_DIR / name)],
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed for {name}:\n{proc.stderr}"

    script = textwrap.dedent(
        f"""
        const fs = require("fs");
        const vm = require("vm");
        const assert = require("assert");
        const path = require("path");

        const dir = {json.dumps(str(WEB_ASSETS_DIR))};

        // 1. Shell + reader + workspace catalogs register cleanly with zero conflicts.
        const combined = {{ window: {{}}, console, Intl }};
        combined.window = combined;
        combined.globalThis = combined;
        vm.runInNewContext(fs.readFileSync(path.join(dir, "i18n.js"), "utf8"), combined);
        vm.runInNewContext(fs.readFileSync(path.join(dir, "i18n-shell.js"), "utf8"), combined);
        vm.runInNewContext(fs.readFileSync(path.join(dir, "i18n-reader.js"), "utf8"), combined);
        vm.runInNewContext(fs.readFileSync(path.join(dir, "i18n-workspace.js"), "utf8"), combined);
        assert.strictEqual(
          JSON.stringify(combined.StudioI18n.getConflicts()),
          "[]",
          "i18n-workspace.js must have zero key conflicts with i18n-shell.js and i18n-reader.js"
        );

        // 2. Standalone i18n.js + i18n-workspace.js covers every msgid in owned app.js block.
        const solo = {{ window: {{}}, console, Intl }};
        solo.window = solo;
        solo.globalThis = solo;
        vm.runInNewContext(fs.readFileSync(path.join(dir, "i18n.js"), "utf8"), solo);
        vm.runInNewContext(fs.readFileSync(path.join(dir, "i18n-workspace.js"), "utf8"), solo);
        assert.strictEqual(JSON.stringify(solo.StudioI18n.getConflicts()), "[]");

        const appSrc = fs.readFileSync(path.join(dir, "app.js"), "utf8");
        const cutoff = appSrc.indexOf("async function refreshStatus()");
        assert.ok(cutoff > 0, "Expected refreshStatus boundary in app.js");
        const owned = appSrc.slice(0, cutoff);

        const found = new Set();
        const callRe = /\\bt\\(\\s*(?:"((?:\\\\.|[^"\\\\])*)"|'((?:\\\\.|[^'\\\\])*)')/g;
        let m;
        while ((m = callRe.exec(owned)) !== null) {{
          found.add(m[1] !== undefined ? m[1] : m[2]);
        }}
        const keyPropRe = /\\bkey:\\s*"((?:\\\\.|[^"\\\\])*)"/g;
        while ((m = keyPropRe.exec(owned)) !== null) {{
          found.add(m[1]);
        }}

        assert.ok(found.size >= 80, "Expected comprehensive t() coverage in owned workspace block");
        const missing = Array.from(found).filter((k) => !solo.StudioI18n.has(k, "en"));
        assert.deepStrictEqual(missing, [], "All owned workspace msgids must exist in i18n-workspace.js");

        // 3. Verify placeholder parity between every Vietnamese key and English value(s).
        const extractPlaceholders = (str) =>
          Array.from(new Set((String(str).match(/\\{{([a-zA-Z0-9_]+)\\}}/g) || []))).sort();
        const workspaceSrc = fs.readFileSync(path.join(dir, "i18n-workspace.js"), "utf8");
        const captured = [];
        const probe = {{
          window: {{}},
          StudioI18n: {{ register(map) {{ captured.push(map); }} }},
        }};
        probe.window = probe;
        probe.globalThis = probe;
        vm.runInNewContext(workspaceSrc, probe);
        assert.strictEqual(captured.length, 1);
        for (const [k, v] of Object.entries(captured[0])) {{
          const expected = extractPlaceholders(k);
          if (typeof v === "string") {{
            assert.deepStrictEqual(extractPlaceholders(v), expected, `Placeholder mismatch for key: ${{k}}`);
          }} else {{
            assert.strictEqual(typeof v.one, "string", `Plural entry missing 'one' for key: ${{k}}`);
            assert.strictEqual(typeof v.other, "string", `Plural entry missing 'other' for key: ${{k}}`);
            assert.deepStrictEqual(extractPlaceholders(v.one), expected, `Placeholder mismatch (one) for key: ${{k}}`);
            assert.deepStrictEqual(extractPlaceholders(v.other), expected, `Placeholder mismatch (other) for key: ${{k}}`);
          }}
        }}
        console.log("CATALOG_AUDIT_OK", found.size);
        """
    )
    proc = _run_node(script)
    assert "CATALOG_AUDIT_OK" in proc.stdout


def test_workspace_standalone_vi_fallback_and_live_locale_switch() -> None:
    script = textwrap.dedent(
        f"""
        const fs = require("fs");
        const vm = require("vm");
        const assert = require("assert");
        const path = require("path");

        const dir = {json.dumps(str(WEB_ASSETS_DIR))};
        const i18nSrc = fs.readFileSync(path.join(dir, "i18n.js"), "utf8");
        const shellSrc = fs.readFileSync(path.join(dir, "i18n-shell.js"), "utf8");
        const workspaceSrc = fs.readFileSync(path.join(dir, "i18n-workspace.js"), "utf8");
        const appSrc = fs.readFileSync(path.join(dir, "app.js"), "utf8");

        class FakeClassList {{
          constructor() {{ this.set = new Set(); }}
          add(...names) {{ names.forEach((n) => this.set.add(n)); }}
          remove(...names) {{ names.forEach((n) => this.set.delete(n)); }}
          toggle(name, force) {{
            const on = force === undefined ? !this.set.has(name) : Boolean(force);
            if (on) this.set.add(name); else this.set.delete(name);
            return on;
          }}
          contains(name) {{ return this.set.has(name); }}
        }}

        class FakeElement {{
          constructor(tag, id = "", doc = null) {{
            this.tagName = String(tag || "DIV").toUpperCase();
            this.id = id;
            this.ownerDocument = doc;
            this.parentNode = null;
            this.hidden = false;
            this.disabled = false;
            this.checked = false;
            this.value = "";
            this.selected = 0;
            this.selectedIndex = -1;
            this.open = false;
            this.title = "";
            this.children = [];
            this.attributes = {{}};
            this.dataset = {{}};
            this.style = {{}};
            this.listeners = {{}};
            this._textContent = "";
            this.classList = new FakeClassList();
            this.isConnected = true;
          }}
          get className() {{ return Array.from(this.classList.set).join(" "); }}
          set className(v) {{ this.classList.set = new Set(String(v || "").split(/\\s+/).filter(Boolean)); }}
          get textContent() {{
            if (!this.children.length) return this._textContent;
            return this._textContent + this.children.map((c) => c.textContent).join("");
          }}
          set textContent(v) {{
            this._textContent = String(v ?? "");
            for (const c of this.children) c.parentNode = null;
            this.children = [];
          }}
          appendChild(c) {{
            if (!c) return c;
            if (c.parentNode && c.parentNode !== this && typeof c.parentNode.removeChild === "function") {{
              c.parentNode.removeChild(c);
            }}
            c.parentNode = this;
            this.children.push(c);
            return c;
          }}
          insertBefore(node, ref) {{
            if (!node) return node;
            if (node.parentNode && typeof node.parentNode.removeChild === "function") {{
              node.parentNode.removeChild(node);
            }}
            node.parentNode = this;
            const idx = ref ? this.children.indexOf(ref) : -1;
            if (idx >= 0) this.children.splice(idx, 0, node);
            else this.children.push(node);
            return node;
          }}
          removeChild(c) {{
            const idx = this.children.indexOf(c);
            if (idx >= 0) {{
              this.children.splice(idx, 1);
              c.parentNode = null;
            }}
            return c;
          }}
          setAttribute(k, v) {{ this.attributes[k] = String(v); }}
          getAttribute(k) {{ return Object.prototype.hasOwnProperty.call(this.attributes, k) ? this.attributes[k] : null; }}
          removeAttribute(k) {{ delete this.attributes[k]; }}
          hasAttribute(k) {{ return Object.prototype.hasOwnProperty.call(this.attributes, k); }}
          toggleAttribute(k, force) {{
            const on = force === undefined ? !this.hasAttribute(k) : Boolean(force);
            if (on) this.setAttribute(k, ""); else this.removeAttribute(k);
            return on;
          }}
          addEventListener(type, fn) {{ (this.listeners[type] ||= []).push(fn); }}
          dispatchEvent(evt) {{
            const e = evt || {{}};
            const list = (this.listeners[e.type] || []).slice();
            for (const fn of list) fn(e);
            return true;
          }}
          click() {{ this.dispatchEvent({{ type: "click", target: this, preventDefault() {{}}, stopPropagation() {{}} }}); }}
          focus() {{ if (this.ownerDocument) this.ownerDocument.activeElement = this; }}
          select() {{}}
          showModal() {{ this.open = true; }}
          close() {{ this.open = false; this.dispatchEvent({{ type: "close" }}); }}
          contains(other) {{
            let cur = other;
            while (cur) {{
              if (cur === this) return true;
              cur = cur.parentNode;
            }}
            return false;
          }}
          _matches(sel) {{
            if (!sel) return false;
            for (const part of sel.split(",")) {{
              const s = part.trim();
              if (s.startsWith("#")) {{
                if (this.id === s.slice(1)) return true;
              }} else if (s.startsWith(".")) {{
                if (this.classList.contains(s.slice(1))) return true;
              }} else if (s === 'button[role="tab"]') {{
                if (this.tagName === "BUTTON" && this.getAttribute("role") === "tab") return true;
              }} else if (s === '[role="tablist"]') {{
                if (this.getAttribute("role") === "tablist") return true;
              }} else if (s === "option") {{
                if (this.tagName === "OPTION") return true;
              }} else if (s === "dialog[open]") {{
                if (this.tagName === "DIALOG" && this.open) return true;
              }}
            }}
            return false;
          }}
          matches(sel) {{ return this._matches(sel); }}
          closest(sel) {{
            let cur = this;
            while (cur) {{
              if (cur._matches && cur._matches(sel)) return cur;
              cur = cur.parentNode;
            }}
            return null;
          }}
          querySelectorAll(sel) {{
            const out = [];
            const walk = (node) => {{
              for (const c of node.children || []) {{
                if (c._matches && c._matches(sel)) out.push(c);
                walk(c);
              }}
            }};
            walk(this);
            return out;
          }}
          querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }}
          getBoundingClientRect() {{ return {{ left: 10, top: 10, right: 120, bottom: 40, width: 110, height: 30 }}; }}
        }}

        function makeDetail(localeHeader, {{ jobActive = false, jobStatus = "idle", jobMessage = "", dialogueCount = 1, mp3Count = 1 }} = {{}}) {{
          return {{
            id: "proj-1",
            title: "Kiếm Khách Hành",
            active_run_number: 2,
            selected_volume_id: 1,
            supports_pipeline: true,
            volumes: [
              {{ id: 1, title: "Quyển Nhất" }},
              {{ id: 2, title: "Quyển Nhị" }},
            ],
            chapters: [
              {{
                id: 101,
                index: 1,
                volume_id: 1,
                title: "Chapter 1: Khởi Hành",
                included: true,
                word_count: 1,
                duration_ms: 0,
                audio_ready: true,
                audio_stale: false,
                audio_url: "/audio/101.mp3",
                download_url: "/audio/101.mp3",
                timeline_url: "/timeline/101.json",
                translation_state: "complete",
                blocker: {{ message: localeHeader === "en" ? "Server blocker" : "Chặn từ máy chủ" }},
              }},
              {{
                id: 102,
                index: 2,
                volume_id: 1,
                title: "Đêm Mưa",
                included: false,
                word_count: 1250,
                duration_ms: 0,
                audio_ready: false,
                audio_merged_only: true,
                translation_state: "complete",
                blocker: null,
              }},
            ],
            phases: [
              {{ id: "analyze", index: 1, label: "1. Phân tích", state: "done", done_units: 1, total_units: 1, can_run: false, blockers: [] }},
              {{ id: "translate", index: 2, label: "2. Dịch", state: "partial", done_units: 1, total_units: 2, can_run: true, blockers: [] }},
              {{ id: "assign_voices", index: 3, label: "3. Gán giọng", state: "pending", done_units: 0, total_units: 2, can_run: false, blockers: [{{ code: "prerequisite_incomplete" }}] }},
              {{ id: "synthesize_audio", index: 4, label: "4. Tạo audio", state: "pending", done_units: 0, total_units: 2, can_run: false, blockers: [] }},
              {{ id: "merge_export", index: 5, label: "5. Ghép audio", state: "pending", done_units: 0, total_units: 1, can_run: false, blockers: [] }},
            ],
            next_phase: "translate",
            stats: {{
              included_chapters: 1,
              current_audio_chapters: 1,
              chapter_audio_chapters: 1,
              merged_only_chapters: 1,
            }},
            audio_folder: {{ available: true, mp3_count: mp3Count }},
            merged_audio: {{
              available: true,
              stream_url: "/merged.mp3",
              download_url: "/merged.mp3",
              timeline_url: "/merged.json",
              scope_label: "Quyển Nhất",
            }},
            dialogue_narrator_issues: dialogueCount > 0 ? [{{ count: dialogueCount, chapter_id: 101, chapter_title: "Chapter 1: Khởi Hành" }}] : [],
            job: {{
              active: jobActive,
              status: jobStatus,
              mode: "continue",
              phase: "translate",
              volume_id: 1,
              job_id: "job-1",
              message: jobMessage,
              progress_done: 0,
              progress_total: 2,
              changed_chapter_ids: [],
              updated_at: "2026-12-08T10:00:00Z",
              error: "",
              recovery_hint: "",
              recent_logs: [],
            }},
          }};
        }}

        function createHarness({{ withI18n = true, fetchOverride = null }} = {{}}) {{
          const byId = new Map();
          const doc = {{
            readyState: "complete",
            activeElement: null,
            body: null,
            documentElement: null,
            createElement(tag) {{ return new FakeElement(tag, "", doc); }},
            createElementNS(_ns, tag) {{ return new FakeElement(tag, "", doc); }},
            getElementById(id) {{ return byId.get(id) || null; }},
            querySelector(sel) {{
              if (sel === 'meta[name="csrf-token"]') return {{ getAttribute: () => "csrf-test" }};
              return doc.body.querySelector(sel);
            }},
            querySelectorAll(sel) {{ return doc.body.querySelectorAll(sel); }},
            addEventListener() {{}},
          }};
          doc.documentElement = new FakeElement("html", "", doc);
          doc.body = new FakeElement("body", "", doc);

          const reg = (id, tag = "div") => {{
            const el = new FakeElement(tag, id, doc);
            byId.set(id, el);
            doc.body.appendChild(el);
            return el;
          }};

          const ids = [
            ["toast-banner", "sakuga-toast"],
            ["mobile-topbar", "header"],
            ["mobile-setup-btn", "button"],
            ["studio", "div"],
            ["create-project-btn", "button"],
            ["project-list", "div"],
            ["open-setup-btn", "button"],
            ["readiness-dot", "span"],
            ["mobile-readiness-dot", "span"],
            ["volume-select", "select"],
            ["append-volume-btn", "button"],
            ["chapter-list-empty", "div"],
            ["chapter-list", "div"],
            ["reader-pane", "main"],
            ["reader-scroll", "section"],
            ["phase-progress-wrap", "div"],
            ["phase-progress", "sakuga-progress"],
            ["phase-assign-voices-tts-install", "div"],
            ["phase-translation-view", "section"],
            ["phase-voices-view", "section"],
            ["project-title", "h1"],
            ["reader-subtitle", "div"],
            ["reader-chapter-inclusion", "div"],
            ["reader-chapter-excluded-pill", "span"],
            ["reader-chapter-inclusion-btn", "button"],
            ["run-picker-wrap", "div"],
            ["run-select", "select"],
            ["phase-strip-row", "div"],
            ["phase-strip", "sakuga-tabs"],
            ["phase-panels", "div"],
            ["phase-panel-analyze", "section"],
            ["phase-panel-translate", "section"],
            ["phase-panel-assign_voices", "section"],
            ["phase-panel-synthesize_audio", "section"],
            ["phase-panel-merge_export", "section"],
            ["primary-action-sk", "div"],
            ["primary-action-btn", "button"],
            ["primary-action-label", "span"],
            ["phase-auto-toggle", "input"],
            ["open-audio-folder-btn", "button"],
            ["play-merged-btn", "button"],
            ["job-status-box", "div"],
            ["job-status-text", "span"],
            ["job-status-actions", "div"],
            ["job-logs-details", "details"],
            ["job-logs-list", "ul"],
            ["voices-heading", "h2"],
            ["sidebar-tts-install", "div"],
            ["voices-empty", "div"],
            ["voice-list", "ul"],
            ["project-context-menu", "div"],
            ["project-context-menu-title", "div"],
            ["project-context-rename-btn", "button"],
            ["project-context-delete-btn", "button"],
            ["project-context-menu-busy-note", "p"],
            ["project-rename-dialog", "dialog"],
            ["project-rename-form", "form"],
            ["project-rename-input", "input"],
            ["project-rename-error", "div"],
            ["project-rename-cancel-btn", "button"],
            ["project-rename-save-btn", "button"],
            ["project-delete-dialog", "dialog"],
            ["project-delete-form", "form"],
            ["project-delete-project-name", "p"],
            ["project-delete-error", "div"],
            ["project-delete-cancel-btn", "button"],
            ["project-delete-confirm-btn", "button"],
            ["create-dialog", "dialog"],
            ["create-upload-hint", "span"],
            ["settings-page", "main"],
            ["setup-title", "h1"],
            ["setup-close-btn", "button"],
            ["settings-content", "div"],
            ["settings-ai-pill", "span"],
            ["settings-ai-detail", "span"],
            ["settings-tts-pill", "span"],
            ["settings-tts-detail", "span"],
            ["settings-tts-engine", "select"],
            ["settings-tts-guidance", "span"],
            ["settings-tts-install", "div"],
            ["settings-ffmpeg-pill", "span"],
            ["settings-ffmpeg-detail", "span"],
            ["settings-ffmpeg-cmd", "code"],
            ["settings-ffmpeg-install", "div"],
            ["setup-summary", "p"],
            ["setup-components", "ul"],
            ["setup-note", "p"],
            ["usage-totals", "div"],
            ["usage-rows-wrap", "div"],
            ["usage-rows-tbody", "tbody"],
            ["settings-save-status", "div"],
            ["setup-refresh-btn", "button"],
            ["settings-scope-box", "div"],
            ["settings-scope-hint", "span"],
            ["settings-scope-project", "input"],
            ["settings-scope-project-label", "span"],
            ["settings-scope-global", "input"],
            ["settings-project-busy-note", "p"],
            ["settings-also-global-wrap", "div"],
            ["settings-also-global", "input"],
            ["settings-base-url", "input"],
            ["settings-model", "input"],
            ["settings-api-key", "input"],
            ["settings-api-key-state", "span"],
            ["settings-clear-api-key", "input"],
            ["settings-mode", "select"],
            ["settings-reasoning", "select"],
            ["settings-concurrency", "input"],
            ["settings-streaming", "input"],
            ["settings-input-rate", "input"],
            ["settings-output-rate", "input"],
            ["settings-tts-python", "input"],
            ["settings-tts-model", "input"],
            ["settings-tts-hf-cache-row", "div"],
            ["settings-tts-hf-cache", "input"],
            ["settings-tts-device", "select"],
            ["settings-legacy-badge", "span"],
            ["settings-probe-ai-result", "div"],
            ["settings-probe-tts-result", "div"],
            ["settings-probe-ffmpeg-result", "div"],
            ["settings-detect-bundle-result", "div"],
            ["settings-tabs", "div"],
            ["settings-panel-ai", "section"],
            ["settings-panel-tts", "section"],
            ["settings-panel-overview", "section"],
            ["settings-tab-ai", "button"],
            ["settings-tab-tts", "button"],
            ["settings-tab-overview", "button"],
          ];
          for (const [id, tag] of ids) reg(id, tag);
          byId.get("settings-page").hidden = true;

          // Wire shadowRoot for #phase-strip
          const strip = byId.get("phase-strip");
          strip.goCalls = [];
          strip.go = (idx, quiet) => {{ strip.selected = idx; strip.goCalls.push({{ idx, quiet }}); }};
          const phasePairs = [
            ["analyze", "Phân tích"],
            ["translate", "Dịch"],
            ["assign_voices", "Gán giọng"],
            ["synthesize_audio", "Tạo audio"],
            ["merge_export", "Ghép"],
          ];
          const tablist = new FakeElement("div", "", doc);
          tablist.setAttribute("role", "tablist");
          const shadowRoot = new FakeElement("div", "", doc);
          shadowRoot.appendChild(tablist);
          for (const [val, lbl] of phasePairs) {{
            const opt = new FakeElement("option", "", doc);
            opt.value = val;
            opt.setAttribute("value", val);
            opt.textContent = lbl;
            strip.appendChild(opt);
            const tb = new FakeElement("button", "", doc);
            tb.setAttribute("role", "tab");
            tb.dataset.value = val;
            tb.textContent = lbl;
            tablist.appendChild(tb);
          }}
          strip.shadowRoot = shadowRoot;

          // Wire #phase-progress instrumentation
          const prog = byId.get("phase-progress");
          prog.resetCount = 0;
          prog.setCalls = [];
          prog.done = true;
          prog.pct = new FakeElement("span", "", doc);
          prog.setAttribute("done-label", "Hoàn tất ✓");
          prog.reset = () => {{ prog.resetCount += 1; }};
          prog.set = (v, instant) => {{ prog.setCalls.push({{ v, instant }}); }};

          const storageData = new Map();
          const localStorage = {{
            getItem: (k) => (storageData.has(k) ? storageData.get(k) : null),
            setItem: (k, v) => storageData.set(k, String(v)),
            removeItem: (k) => storageData.delete(k),
          }};

          const requests = [];
          const timers = [];
          const winListeners = {{}};
          const moduleStats = {{
            readerLoadCount: 0,
            readerRefreshLocaleCount: 0,
            playerLoadCount: 0,
            playerClearCount: 0,
            playerRefreshLocaleCount: 0,
            translationRefreshLocaleCount: 0,
            voicesRefreshLocaleCount: 0,
            capturedApiRequest: null,
          }};

          const defaultFetch = async (url, opts = {{}}) => {{
            const method = (opts.method || "GET").toUpperCase();
            const headers = opts.headers || {{}};
            const localeHeader = headers["X-Studio-Locale"] || headers["x-studio-locale"] || "";
            requests.push({{ url, method, localeHeader, body: opts.body }});
            if (fetchOverride) {{
              const custom = await fetchOverride(url, opts, localeHeader);
              if (custom) return custom;
            }}
            const jsonResp = (payload, status = 200) => ({{
              ok: status >= 200 && status < 300,
              status,
              json: async () => payload,
            }});
            if (url === "/api/status") {{
              return jsonResp({{
                max_upload_mb: 120,
                readiness: {{ all_configured: true, all_verified: true }},
              }});
            }}
            if (url === "/api/projects") {{
              return jsonResp({{
                projects: [{{ id: "proj-1", title: "Kiếm Khách Hành", job_active: false }}],
              }});
            }}
            if (url.startsWith("/api/projects/proj-1/voices")) {{
              return jsonResp({{
                engine: "vieneu",
                catalog_loaded: true,
                roles: [
                  {{ role: "narrator", label: "Người kể chuyện", gender: "male", assigned: true, voice_label: "Vinh", model_matches: true, valid_in_catalog: true }},
                  {{ role: "hero", label: "Lý Bạch", gender: "female", assigned: false, traits: "trầm ấm" }},
                ],
              }});
            }}
            if (url.startsWith("/api/projects/proj-1/runs")) {{
              return jsonResp({{
                active_run_number: 2,
                runs: [
                  {{ number: 1, main: false, active: false }},
                  {{ number: 2, main: true, active: true }},
                ],
              }});
            }}
            if (url.startsWith("/api/projects/proj-1")) {{
              return jsonResp(makeDetail(localeHeader));
            }}
            return jsonResp({{}});
          }};

          let _hash = "";
          const _historyStack = [{{ hash: "", state: null }}];
          let _historyIdx = 0;
          const dispatchWin = (type, extra = {{}}) => {{
            const ev = Object.assign({{ type }}, extra);
            for (const fn of (winListeners[type] || []).slice()) fn(ev);
          }};
          const locationObj = {{
            origin: "http://127.0.0.1:8765",
            pathname: "/",
            search: "",
            get hash() {{ return _hash; }},
            set hash(v) {{
              const next = !v ? "" : (String(v).startsWith("#") ? String(v) : "#" + String(v));
              if (next === _hash) return;
              _hash = next;
              _historyStack.splice(_historyIdx + 1);
              _historyStack.push({{ hash: _hash, state: null }});
              _historyIdx = _historyStack.length - 1;
              queueMicrotask(() => dispatchWin("hashchange"));
            }},
            get href() {{ return this.origin + this.pathname + this.search + _hash; }},
            set href(v) {{
              const s = String(v || "");
              const idx = s.indexOf("#");
              this.hash = idx >= 0 ? s.slice(idx) : "";
            }},
          }};
          const historyObj = {{
            get length() {{ return _historyStack.length; }},
            get state() {{ return _historyStack[_historyIdx]?.state ?? null; }},
            pushState(state, _t, u) {{
              if (typeof u === "string") {{
                const idx = u.indexOf("#");
                _hash = idx >= 0 ? u.slice(idx) : "";
              }}
              _historyStack.splice(_historyIdx + 1);
              _historyStack.push({{ hash: _hash, state: state ?? null }});
              _historyIdx = _historyStack.length - 1;
            }},
            replaceState(state, _t, u) {{
              if (typeof u === "string") {{
                const idx = u.indexOf("#");
                _hash = idx >= 0 ? u.slice(idx) : "";
              }}
              _historyStack[_historyIdx] = {{ hash: _hash, state: state ?? null }};
            }},
            back() {{
              if (_historyIdx > 0) {{
                _historyIdx -= 1;
                _hash = _historyStack[_historyIdx].hash;
                queueMicrotask(() => {{
                  dispatchWin("popstate", {{ state: _historyStack[_historyIdx].state }});
                  dispatchWin("hashchange");
                }});
              }}
            }},
            forward() {{
              if (_historyIdx < _historyStack.length - 1) {{
                _historyIdx += 1;
                _hash = _historyStack[_historyIdx].hash;
                queueMicrotask(() => {{
                  dispatchWin("popstate", {{ state: _historyStack[_historyIdx].state }});
                  dispatchWin("hashchange");
                }});
              }}
            }},
          }};

          const sandbox = {{
            console,
            Intl,
            Date,
            Math,
            Number,
            String,
            Boolean,
            Array,
            Object,
            Map,
            Set,
            WeakMap,
            WeakSet,
            Promise,
            Error,
            JSON,
            RegExp,
            encodeURIComponent,
            document: doc,
            location: locationObj,
            history: historyObj,
            scrollTo() {{}},
            localStorage,
            sessionStorage: localStorage,
            fetch: defaultFetch,
            setTimeout: (fn, ms) => {{ timers.push({{ fn, ms }}); return timers.length; }},
            clearTimeout: () => {{}},
            addEventListener: (type, fn) => {{ (winListeners[type] ||= []).push(fn); }},
            dispatchEvent: (ev) => {{
              for (const fn of (winListeners[ev.type] || []).slice()) fn(ev);
              return true;
            }},
            Event: class FakeEvent {{ constructor(type) {{ this.type = type; }} }},
            CustomEvent: class FakeCustomEvent {{ constructor(type, init) {{ this.type = type; this.detail = init && init.detail; }} }},
            StoryAudiobookReader: {{
              init(opts) {{ moduleStats.capturedApiRequest = opts && opts.apiRequest; }},
              async loadChapter() {{ moduleStats.readerLoadCount += 1; }},
              renderEmptyLibrary() {{}},
              setTimelineMeta() {{}},
              setActiveCue() {{}},
              refreshLocale() {{ moduleStats.readerRefreshLocaleCount += 1; }},
              getState() {{ return {{ chapterId: 101 }}; }},
            }},
            StoryAudiobookPlayer: {{
              init() {{}},
              loadTrack() {{ moduleStats.playerLoadCount += 1; }},
              clearTrack() {{ moduleStats.playerClearCount += 1; }},
              releaseForProject() {{}},
              refreshLocale() {{ moduleStats.playerRefreshLocaleCount += 1; }},
              getState() {{ return {{ track: {{ kind: "chapter", projectId: "proj-1", key: "proj-1:101" }} }}; }},
            }},
            StoryPhaseTranslation: {{
              sync() {{}},
              refreshLocale() {{ moduleStats.translationRefreshLocaleCount += 1; }},
            }},
            StoryPhaseVoices: {{
              sync() {{}},
              refreshLocale() {{ moduleStats.voicesRefreshLocaleCount += 1; }},
            }},
          }};
          sandbox.window = sandbox;
          sandbox.globalThis = sandbox;

          if (withI18n) {{
            vm.runInNewContext(i18nSrc, sandbox);
            vm.runInNewContext(shellSrc, sandbox);
            vm.runInNewContext(workspaceSrc, sandbox);
          }}
          vm.runInNewContext(appSrc, sandbox);
          return {{ sandbox, byId, doc, requests, timers, moduleStats, strip, prog }};
        }}

        const flush = async () => {{
          for (let i = 0; i < 8; i += 1) await new Promise((r) => setImmediate(r));
        }};

        (async () => {{
          // ---- Part A: Standalone app.js without StudioI18n (VI fallback) ----
          {{
            const {{ byId, requests }} = createHarness({{ withI18n: false }});
            await flush();

            assert.ok(requests.length > 0 && requests.every((r) => r.localeHeader === "vi"), "All standalone requests must send X-Studio-Locale: vi");
            assert.strictEqual(byId.get("project-title").textContent, "Kiếm Khách Hành - Tập 1 Chương 1");
            assert.strictEqual(byId.get("reader-subtitle").textContent, "Chương 1: Chapter 1: Khởi Hành");

            const chList = byId.get("chapter-list");
            const ch1Num = chList.children[0].querySelector(".chapter-item-num").textContent;
            const ch1Title = chList.children[0].querySelector(".chapter-item-title").textContent;
            const ch1Meta = chList.children[0].querySelector(".chapter-item-meta").textContent;
            const ch2Badge = chList.children[1].querySelector(".chapter-excluded-badge").textContent;
            const ch2Meta = chList.children[1].querySelector(".chapter-item-meta").textContent;
            assert.strictEqual(ch1Num, "Chương 1");
            assert.strictEqual(ch1Title, "Chapter 1: Khởi Hành", "Book chapter.title must remain verbatim");
            assert.strictEqual(ch1Meta, "1 từ · MP3 sẵn sàng");
            assert.strictEqual(ch2Badge, "Đã bỏ qua");
            assert.ok(ch2Meta.includes("1,3k từ") || ch2Meta.includes("1.3k từ"));
            assert.strictEqual(byId.get("open-audio-folder-btn").getAttribute("aria-label"), "Mở thư mục MP3 cục bộ của dự án hiện tại (1 tệp MP3)");
            assert.strictEqual(byId.get("job-status-text").textContent, "Có 1 đoạn thoại gắn SYS_NARRATOR tại Chapter 1: Khởi Hành.");
          }}

          // ---- Part B: Live locale switch vi -> en -> vi + stale poll guard + mutation preservation ----
          {{
            let activeJob = false;
            let jobPollDeferred = null;
            let renameDeferred = null;
            let currentMp3Count = 1;
            let currentDialogueCount = 1;

            const h = createHarness({{
              withI18n: true,
              fetchOverride: async (url, opts, localeHeader) => {{
                const method = (opts.method || "GET").toUpperCase();
                if (url.includes("/job")) {{
                  return await new Promise((resolve) => {{
                    jobPollDeferred = (payload) => resolve({{ ok: true, status: 200, json: async () => payload }});
                  }});
                }}
                if (method === "PATCH" && url === "/api/projects/proj-1") {{
                  return await new Promise((resolve) => {{
                    renameDeferred = (payload) => resolve({{ ok: true, status: 200, json: async () => payload }});
                  }});
                }}
                if (url.startsWith("/api/projects/proj-1") && !url.includes("/voices") && !url.includes("/runs")) {{
                  return {{
                    ok: true,
                    status: 200,
                    json: async () => makeDetail(localeHeader, {{
                      jobActive: activeJob,
                      jobStatus: activeJob ? "running" : "idle",
                      jobMessage: activeJob ? (localeHeader === "en" ? "Translating..." : "Đang dịch...") : "",
                      dialogueCount: currentDialogueCount,
                      mp3Count: currentMp3Count,
                    }}),
                  }};
                }}
                return null;
              }},
            }});
            await flush();

            const {{ sandbox, byId, doc, requests, moduleStats, strip, prog }} = h;
            const tileBtnBefore = byId.get("project-list").children[0].children[0];
            const ch1WrapBefore = byId.get("chapter-list").children[0];
            assert.strictEqual(tileBtnBefore.title, "Kiếm Khách Hành — Đang mở (bấm để tải lại)");
            assert.strictEqual(byId.get("project-title").textContent, "Kiếm Khách Hành - Tập 1 Chương 1");

            // Open project context menu and rename dialog with client validation error + user draft
            tileBtnBefore.dispatchEvent({{ type: "contextmenu", clientX: 50, clientY: 60, preventDefault() {{}}, stopPropagation() {{}} }});
            assert.strictEqual(byId.get("project-context-menu").hidden, false);
            assert.strictEqual(byId.get("project-context-rename-btn").textContent, "Đổi tên");

            // Open rename dialog via menu click, clear input, submit to trigger client validation error
            byId.get("project-context-rename-btn").click();
            assert.strictEqual(byId.get("project-rename-dialog").open, true);
            byId.get("project-rename-input").value = "   ";
            byId.get("project-rename-form").dispatchEvent({{ type: "submit", preventDefault() {{}} }});
            assert.strictEqual(byId.get("project-rename-error").hidden, false);
            assert.strictEqual(byId.get("project-rename-error").textContent, "Tên dự án không được để trống.");
            // Re-open context menu too (simulating open menu alongside open dialog state)
            tileBtnBefore.dispatchEvent({{ type: "contextmenu", clientX: 50, clientY: 60, preventDefault() {{}}, stopPropagation() {{}} }});
            // Put user's unsaved draft text into rename input & focus it
            byId.get("project-rename-input").value = "Bản nháp chưa lưu";
            byId.get("project-rename-input").focus();

            const reqCountBeforeSwitch = requests.length;
            const progResetsBefore = prog.resetCount;
            const playerLoadBefore = moduleStats.playerLoadCount;
            const playerClearBefore = moduleStats.playerClearCount;
            const readerLoadBefore = moduleStats.readerLoadCount;

            // LIVE SWITCH TO ENGLISH
            sandbox.StudioI18n.setLocale("en");

            // 1. Synchronous UI updates (BEFORE any async fetch settles!)
            assert.strictEqual(byId.get("project-list").children[0].children[0], tileBtnBefore, "Cached project row DOM must be reused");
            assert.strictEqual(tileBtnBefore.title, "Kiếm Khách Hành — Open (click to reload)");
            assert.strictEqual(byId.get("chapter-list").children[0], ch1WrapBefore, "Cached chapter row DOM must be reused");
            assert.strictEqual(ch1WrapBefore.querySelector(".chapter-item-num").textContent, "Chapter 1");
            assert.strictEqual(ch1WrapBefore.querySelector(".chapter-item-title").textContent, "Chapter 1: Khởi Hành");
            assert.strictEqual(ch1WrapBefore.querySelector(".chapter-item-meta").textContent, "1 word · MP3 ready");
            assert.strictEqual(byId.get("chapter-list").children[1].querySelector(".chapter-excluded-badge").textContent, "Skipped");
            assert.strictEqual(byId.get("chapter-list").children[1].querySelector(".chapter-inclusion-btn").textContent, "Include again");
            assert.strictEqual(byId.get("chapter-list").children[1].querySelector(".chapter-inclusion-btn").getAttribute("aria-label"), "Include Chapter 2 again: Đêm Mưa");
            assert.strictEqual(byId.get("project-title").textContent, "Kiếm Khách Hành - Volume 1 Chapter 1");
            assert.strictEqual(byId.get("reader-subtitle").textContent, "Chapter 1: Chapter 1: Khởi Hành");
            assert.strictEqual(byId.get("volume-select").children[0].textContent, "Volume 1: Quyển Nhất");
            assert.strictEqual(byId.get("run-select").children[1].textContent, "Run #2 (main, active)");
            assert.strictEqual(byId.get("open-audio-folder-btn").getAttribute("aria-label"), "Open local MP3 folder for the current project (1 MP3 file)");
            assert.strictEqual(byId.get("job-status-text").textContent, "1 dialogue line is assigned to SYS_NARRATOR in Chapter 1: Khởi Hành.");
            assert.strictEqual(byId.get("play-merged-btn").textContent, "Play merged MP3 (Quyển Nhất)");
            assert.strictEqual(byId.get("create-upload-hint").textContent, "Supports .epub and text-based .pdf (up to 120 MB).");

            // Phase strip tabs + active phase panel + progress (no VFX / no reset!)
            const shadowTabs = strip.shadowRoot.querySelectorAll('button[role="tab"]');
            assert.strictEqual(shadowTabs[0].textContent, "Analyze");
            assert.strictEqual(shadowTabs[0].getAttribute("aria-label"), "Analyze — Done");
            assert.strictEqual(shadowTabs[1].textContent, "Translate");
            assert.strictEqual(byId.get("phase-panel-translate").querySelector(".phase-panel-title").textContent, "2. Translate");
            assert.strictEqual(byId.get("phase-panel-translate").querySelector(".phase-panel-counts").textContent, "1/2 chapters · Volume 1: Quyển Nhất");
            assert.strictEqual(byId.get("phase-panel-translate").querySelector(".phase-panel-rerun-btn").getAttribute("aria-label"), "Rerun 2. Translate");
            assert.strictEqual(prog.getAttribute("label"), "Step 2 progress: Translate script");
            assert.strictEqual(prog.getAttribute("done-label"), "Done ✓");
            assert.strictEqual(prog.pct.textContent, "Done ✓");
            assert.strictEqual(prog.resetCount, progResetsBefore, "Locale switch must NOT reset progress or fire VFX");

            // Sidebar voice rows (role button uses count:1 -> "Assign voice"; phase tab uses "Assign voices")
            const voiceRows = byId.get("voice-list").children;
            assert.strictEqual(shadowTabs[2].textContent, "Assign voices");
            assert.strictEqual(voiceRows[0].querySelector(".voice-action-btn").textContent, "Change voice");
            assert.strictEqual(voiceRows[0].querySelector(".voice-action-btn").getAttribute("aria-label"), "Change voice for Người kể chuyện");
            assert.strictEqual(voiceRows[1].querySelector(".voice-assigned").textContent, "No voice assigned");
            assert.strictEqual(voiceRows[1].querySelector(".voice-desc").textContent, "Female · trầm ấm");
            assert.strictEqual(voiceRows[1].querySelector(".voice-action-btn").textContent, "Assign voice");
            assert.strictEqual(voiceRows[1].querySelector(".voice-action-btn").getAttribute("aria-label"), "Assign voice for Lý Bạch");

            // Open context menu & open rename dialog stayed open, preserved focus & draft, re-localized error
            assert.strictEqual(byId.get("project-context-menu").hidden, false);
            assert.strictEqual(byId.get("project-context-rename-btn").textContent, "Rename");
            assert.strictEqual(byId.get("project-context-delete-btn").textContent, "Delete project");
            assert.strictEqual(byId.get("project-rename-dialog").open, true);
            assert.strictEqual(byId.get("project-rename-input").value, "Bản nháp chưa lưu");
            assert.strictEqual(doc.activeElement, byId.get("project-rename-input"), "Focus inside open dialog must not be lost");
            assert.strictEqual(byId.get("project-rename-error").textContent, "Project name cannot be empty.");

            // No playback reset, no reader chapter reload, and NO duplicate module refresh calls on studio:localechange
            assert.strictEqual(moduleStats.playerLoadCount, playerLoadBefore);
            assert.strictEqual(moduleStats.playerClearCount, playerClearBefore);
            assert.strictEqual(moduleStats.readerLoadCount, readerLoadBefore);
            assert.strictEqual(moduleStats.readerRefreshLocaleCount, 0, "studio:localechange must not double-call reader.refreshLocale");
            assert.strictEqual(moduleStats.playerRefreshLocaleCount, 0, "studio:localechange must not double-call player.refreshLocale");
            assert.strictEqual(moduleStats.translationRefreshLocaleCount, 0, "studio:localechange must not double-call phase-translation.refreshLocale");
            assert.strictEqual(moduleStats.voicesRefreshLocaleCount, 0, "studio:localechange must not double-call phase-voices.refreshLocale");

            // Programmatic StoryAudiobookStudio.refreshLocale() without event still invokes module hooks
            sandbox.StoryAudiobookStudio.refreshLocale();
            assert.strictEqual(moduleStats.readerRefreshLocaleCount, 1);
            assert.strictEqual(moduleStats.playerRefreshLocaleCount, 1);
            assert.strictEqual(moduleStats.translationRefreshLocaleCount, 1);
            assert.strictEqual(moduleStats.voicesRefreshLocaleCount, 1);

            await flush();
            const postSwitchReqs = requests.slice(reqCountBeforeSwitch);
            assert.ok(postSwitchReqs.every((r) => r.method === "GET"), "Locale switch must never send mutation POST/PATCH/DELETE requests");
            assert.ok(postSwitchReqs.every((r) => r.localeHeader === "en"), "Post-switch GETs must carry X-Studio-Locale: en");

            // Verify pluralization for >1 MP3 & >1 dialogue issues
            currentMp3Count = 3;
            currentDialogueCount = 4;
            sandbox.StudioI18n.setLocale("vi");
            await flush();
            sandbox.StudioI18n.setLocale("en");
            await flush();
            assert.strictEqual(byId.get("open-audio-folder-btn").getAttribute("aria-label"), "Open local MP3 folder for the current project (3 MP3 files)");
            assert.strictEqual(byId.get("job-status-text").textContent, "4 dialogue lines are assigned to SYS_NARRATOR in Chapter 1: Khởi Hành.");

            // Verify mutation in flight keeps result & ownership across a locale switch!
            byId.get("project-rename-input").value = "Kiếm Khách Mới";
            byId.get("project-rename-form").dispatchEvent({{ type: "submit", preventDefault() {{}} }});
            await flush();
            assert.ok(typeof renameDeferred === "function", "Expected in-flight PATCH /api/projects/proj-1");
            // Switch locale EN -> VI while PATCH is still in flight
            sandbox.StudioI18n.setLocale("vi");
            renameDeferred({{ id: "proj-1", title: "Kiếm Khách Mới" }});
            await flush();
            assert.strictEqual(byId.get("project-rename-dialog").open, false, "Completed rename mutation must still close dialog");
            assert.strictEqual(byId.get("toast-banner").textContent, 'Đã đổi tên dự án thành "Kiếm Khách Mới".');

            // Verify stale /job poll fetched before locale switch does NOT overwrite active EN copy
            activeJob = true;
            // Reload active project so job polling schedules
            tileBtnBefore.click();
            await flush();
            assert.ok(h.timers.length > 0, "Expected active job poll timer");
            const pollPromise = h.timers[h.timers.length - 1].fn();
            await flush();
            assert.ok(typeof jobPollDeferred === "function", "Expected in-flight GET /job");
            // Switch VI -> EN before old VI /job resolves
            sandbox.StudioI18n.setLocale("en");
            await flush();
            const enStatusBeforeStalePoll = byId.get("job-status-text").textContent;
            assert.strictEqual(enStatusBeforeStalePoll, "Translating...");
            // Resolve old VI /job response -> must be ignored!
            jobPollDeferred({{
              job: {{
                active: true,
                status: "running",
                phase: "translate",
                volume_id: 1,
                job_id: "job-1",
                message: "TIN CŨ TIẾNG VIỆT KHÔNG ĐƯỢC GHI ĐÈ",
                progress_done: 1,
                progress_total: 2,
                changed_chapter_ids: [],
                updated_at: "2026-12-08T10:00:05Z",
              }},
            }});
            await pollPromise;
            await flush();
            assert.strictEqual(byId.get("job-status-text").textContent, "Translating...", "Stale /job response fetched before locale switch must not overwrite newer active EN copy");
          }}

          // ---- Part C: apiRequestWithStatus stale implicit-locale GET reissue, abort, explicit header & non-GET guards ----
          {{
            let heldViSettingsResolve = null;
            let holdNextViSettings = false;
            let heldExplicitResolve = null;
            let heldAbortedResolve = null;
            let postCallCount = 0;
            let settingsReissueEnCount = 0;

            const makeSettingsPayload = (loc) => ({{
              ai: {{ global: {{}}, project: {{}} }},
              tts: {{ engine: "vieneu", guidance: {{ vieneu: loc === "en" ? "EN guidance" : "VI guidance" }}, profiles: {{}} }},
              readiness: {{
                all_configured: true,
                all_verified: false,
                components: [
                  {{ key: "ai", state: "configured", state_label: loc === "en" ? "Configured" : "Đã cấu hình", detail: loc === "en" ? "EN AI detail" : "VI AI detail" }},
                  {{ key: "tts", state: "configured", state_label: loc === "en" ? "Configured" : "Đã cấu hình", detail: loc === "en" ? "EN TTS detail" : "VI TTS detail" }},
                  {{ key: "ffmpeg", state: "verified", state_label: loc === "en" ? "Verified" : "Đã xác minh", detail: loc === "en" ? "EN FFmpeg detail" : "VI FFmpeg detail" }},
                ],
              }},
              usage: {{ incoming: 0, outgoing: 0, total: 0, missing: 0, rows: [] }},
              ffmpeg: {{ detail: loc === "en" ? "EN FFmpeg detail" : "VI FFmpeg detail" }},
            }});

            const h = createHarness({{
              withI18n: true,
              fetchOverride: async (url, opts, localeHeader) => {{
                const method = (opts.method || "GET").toUpperCase();
                if (url.startsWith("/api/settings") && method === "GET") {{
                  if (localeHeader === "vi" && holdNextViSettings && !heldViSettingsResolve) {{
                    holdNextViSettings = false;
                    return await new Promise((resolve) => {{
                      heldViSettingsResolve = () => resolve({{
                        ok: true,
                        status: 200,
                        json: async () => makeSettingsPayload("vi"),
                      }});
                    }});
                  }}
                  if (localeHeader === "vi") {{
                    return {{ ok: true, status: 200, json: async () => makeSettingsPayload("vi") }};
                  }}
                  if (localeHeader === "en") {{
                    settingsReissueEnCount += 1;
                    return {{ ok: true, status: 200, json: async () => makeSettingsPayload("en") }};
                  }}
                }}
                if (url === "/api/explicit-check") {{
                  return await new Promise((resolve) => {{
                    heldExplicitResolve = () => resolve({{
                      ok: true,
                      status: 200,
                      json: async () => ({{ echoedLocale: localeHeader }}),
                    }});
                  }});
                }}
                if (url === "/api/abort-check") {{
                  return await new Promise((resolve) => {{
                    heldAbortedResolve = () => resolve({{
                      ok: true,
                      status: 200,
                      json: async () => ({{ echoedLocale: localeHeader }}),
                    }});
                  }});
                }}
                if (url === "/api/non-get-check" && method === "POST") {{
                  postCallCount += 1;
                  return {{ ok: true, status: 200, json: async () => ({{ echoedLocale: localeHeader, count: postCallCount }}) }};
                }}
                return null;
              }},
            }});
            await flush();

            const {{ sandbox, byId, moduleStats }} = h;
            const apiRequest = moduleStats.capturedApiRequest;
            assert.strictEqual(typeof apiRequest, "function");

            // 1. Reproduce Settings › Refresh held in VI -> switch to EN -> release VI -> stays EN!
            byId.get("open-setup-btn").click();
            await flush();
            assert.strictEqual(byId.get("settings-page").hidden, false, "Settings page must be visible");
            assert.strictEqual(byId.get("studio").hidden, true, "Studio must be hidden while Settings page is open");
            holdNextViSettings = true;
            byId.get("setup-refresh-btn").click();
            await flush();
            assert.strictEqual(typeof heldViSettingsResolve, "function", "Expected held VI GET /api/settings");

            sandbox.StudioI18n.setLocale("en");
            await flush();
            assert.strictEqual(byId.get("settings-ai-detail").textContent, "EN AI detail");
            const enCountBeforeRelease = settingsReissueEnCount;

            // Release the held VI fetch -> apiRequestWithStatus must reissue with EN, NEVER reverting settings-ai-detail to VI
            heldViSettingsResolve();
            await flush();
            assert.strictEqual(settingsReissueEnCount, enCountBeforeRelease + 1, "Held VI GET /api/settings must be reissued in EN");
            assert.strictEqual(byId.get("settings-ai-detail").textContent, "EN AI detail", "Dynamic settings-ai-detail must remain EN");

            // 2. Explicit X-Studio-Locale header is NEVER overridden or reissued on switch
            const explicitPromise = apiRequest("/api/explicit-check", {{ headers: {{ "X-Studio-Locale": "en" }} }});
            await flush();
            sandbox.StudioI18n.setLocale("vi");
            heldExplicitResolve();
            const explicitRes = await explicitPromise;
            assert.strictEqual(explicitRes.echoedLocale, "en", "Explicit X-Studio-Locale must never be overridden or reissued");

            // 3. Aborted implicit-locale GET is NEVER reissued and throws AbortError
            const fakeSignal = {{ aborted: false }};
            const abortedPromise = apiRequest("/api/abort-check", {{ signal: fakeSignal }});
            await flush();
            sandbox.StudioI18n.setLocale("en");
            fakeSignal.aborted = true;
            heldAbortedResolve();
            let abortCaught = null;
            try {{
              await abortedPromise;
            }} catch (e) {{
              abortCaught = e;
            }}
            assert.ok(abortCaught && abortCaught.name === "AbortError", "Aborted GET must reject with AbortError without reissuing");

            // 4. Non-GET mutation is NEVER replayed even if locale changes mid-flight
            const postPromise = apiRequest("/api/non-get-check", {{ method: "POST" }});
            sandbox.StudioI18n.setLocale("vi");
            const postRes = await postPromise;
            assert.strictEqual(postCallCount, 1, "Non-GET mutation must never be replayed");
            assert.strictEqual(postRes.echoedLocale, "en");
          }}

          console.log("WORKSPACE_I18N_RUNTIME_OK");
        }})().catch((err) => {{
          console.error(err);
          process.exit(1);
        }});
        """
    )
    proc = _run_node(script)
    assert "WORKSPACE_I18N_RUNTIME_OK" in proc.stdout
