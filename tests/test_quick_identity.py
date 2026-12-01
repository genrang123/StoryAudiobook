from __future__ import annotations

from pathlib import Path
import sys
import time
import zipfile

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from story_audiobook import app as ui
from story_audiobook import backend, local_tts, registry as identities, workflow
from story_audiobook.chat_client import ChatError, _schema_mismatch
from story_audiobook.importers import DraftChapter
from story_audiobook.store import Project
from story_audiobook.workflow import EXPORT_NAME, TARGET
from test_goal_ui import _append_epub, _pick_project

_WAIT_SECONDS = 5.0
_CHARACTER_NAME = "Kiyotaka Ayanokouji"
_NAMED_INTRO = "Kiyotaka Ayanokouji stood by the window."
_NAMED_SPEECH = 'Kiyotaka Ayanokouji said: “Hello.”'
_IDENTITY_REVEAL = "The boy by the window was Kiyotaka Ayanokouji."


def _qt() -> QApplication:
    return QApplication.instance() or QApplication([])


def _isolated_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ui.MainWindow:
    ini = tmp_path / "machine.ini"
    monkeypatch.setattr(ui, "QSettings", lambda *_: QSettings(str(ini), QSettings.Format.IniFormat))
    monkeypatch.setattr(ui, "get_secret", lambda _base: "")
    return ui.MainWindow(library_dir=tmp_path / "library")


def _wait_until(qt: QApplication, window: ui.MainWindow, ready) -> None:
    deadline = time.monotonic() + _WAIT_SECONDS
    while time.monotonic() < deadline:
        qt.processEvents()
        if ready() and not window._busy():
            return
        time.sleep(0.01)
    raise AssertionError(
        f"Timed out waiting for window; busy={window._busy()}, "
        f"action={window._quick_action!r}, progress={window.progress_lbl.text()!r}"
    )


def _build_epub(path: Path, languages: list[str], chapters: list[tuple[str, str]]) -> Path:
    manifest = ['<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>']
    spine: list[str] = []
    nav: list[str] = []
    entries: list[tuple[str, bytes]] = [
        ("mimetype", b"application/epub+zip"),
        (
            "META-INF/container.xml",
            (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                "<rootfiles>"
                '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                "</rootfiles>"
                "</container>"
            ).encode("utf-8"),
        ),
    ]
    for idx, (title, body) in enumerate(chapters, 1):
        href = f"ch{idx}.xhtml"
        manifest.append(f'<item id="c{idx}" href="{href}" media-type="application/xhtml+xml"/>')
        spine.append(f'<itemref idref="c{idx}"/>')
        nav.append(
            f'<navPoint id="n{idx}" playOrder="{idx}">'
            f"<navLabel><text>{title}</text></navLabel>"
            f'<content src="{href}"/></navPoint>'
        )
        xhtml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml">'
            f"<head><title>{title}</title></head>"
            f"<body><h1>{title}</h1><p>{body}</p></body></html>"
        ).encode("utf-8")
        entries.append((f"OEBPS/{href}", xhtml))
    lang_xml = "".join(f"<dc:language>{lang}</dc:language>" for lang in languages)
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package version="2.0" unique-identifier="BookId" xmlns="http://www.idpf.org/2007/opf">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>Identity Sample</dc:title>{lang_xml}</metadata>"
        f"<manifest>{''.join(manifest)}</manifest>"
        f'<spine toc="ncx">{"".join(spine)}</spine></package>'
    ).encode("utf-8")
    ncx = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<ncx version="2005-1" xmlns="http://www.daisy.org/z3986/2005/ncx/">'
        f"<navMap>{''.join(nav)}</navMap></ncx>"
    ).encode("utf-8")
    entries.extend([("OEBPS/content.opf", opf), ("OEBPS/toc.ncx", ncx)])
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return path


class _DummyTtsSession:
    def __init__(self, config: local_tts.TtsConfig) -> None:
        self.config = config

    def __enter__(self) -> "_DummyTtsSession":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def voices(self, language: str | None = None) -> list[local_tts.Voice]:
        lang = language or "vi"
        return [
            local_tts.Voice("v1", "V1", lang),
            local_tts.Voice("v2", "V2", lang),
            local_tts.Voice("v3", "V3", lang),
        ]

    def synthesize(self, text: str, voice_id: str, language: str, output: Path) -> None:
        assert text.strip()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"RIFFfakewav")


def _install_identity_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    *,
    uncertain_kind: str | None = None,
) -> list[str]:
    kinds: list[str] = []
    state = {"failed": False}

    def fake_complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        kinds.append(kind)
        if kind == uncertain_kind and not state["failed"]:
            state["failed"] = True
            raise ChatError("Kết nối gián đoạn sau khi gửi yêu cầu.", uncertain=True)
        if kind == "prescan":
            known = next((row for row in payload["registry"] if row["canonical_name"] == _CHARACTER_NAME), None)
            evidence = [{"chapter": chapter["id"], "quote": chapter["text"]}
                        for chapter in payload["chapters"] if _CHARACTER_NAME in chapter["text"]]
            aliases = ["The boy by the window"] if any(
                _IDENTITY_REVEAL in chapter["text"] for chapter in payload["chapters"]
            ) else []
            result = {"new_or_updated_characters": [{
                "id": known["id"] if known else "char_kiyotaka",
                "canonical_name": _CHARACTER_NAME, "aliases": aliases, "gender": "male",
                "traits": "", "evidence": evidence,
            }] if evidence else [], "chapter_povs": [
                {"chapter": chapter["id"], "pov_type": "third_person", "pov_character_id": None}
                for chapter in payload["chapters"]
            ]}
        elif kind == "script":
            sentences = payload["sentences"]
            joined = "".join(sentence["text"] for sentence in sentences)
            known = next((row for row in payload["registry"] if row["canonical_name"] == _CHARACTER_NAME), None)
            descriptor = "boy by the window" in joined
            temp_entities = []
            if known is None or descriptor and "The boy by the window" not in known["aliases"]:
                speaker = "TEMP_WINDOW_BOY" if descriptor else "TEMP_KIYOTAKA"
                sample = next(sentence["text"] for sentence in sentences
                              if ("boy by the window" if descriptor else _CHARACTER_NAME) in sentence["text"])
                temp_entities.append({
                    "temp_id": speaker, "description": "The boy by the window" if descriptor else _CHARACTER_NAME,
                    "sample_context": sample, "gender": "male",
                    "canonical_name": "" if descriptor else _CHARACTER_NAME,
                })
            else:
                speaker = known["id"]
            segments = []
            for sentence in sentences:
                text = sentence["text"]
                dialogue = text.lstrip().startswith(('"', '“')) or "said:" in text or "replied:" in text
                segments.append({
                    "first": sentence["id"], "last": sentence["id"],
                    "type": "dialogue" if dialogue else "narration",
                    "speaker_id": speaker if dialogue else "SYS_NARRATOR",
                    "emotion": "neutral", "text_vi": "Bản dịch: " + text,
                    "pov_type": "third_person", "pov_character_id": None,
                    "addressee_kind": "unknown", "addressee_id": None,
                })
            result = {
                "pov_type": "third_person", "pov_character_id": None,
                "segments": segments, "temp_entities": temp_entities, "facts": [], "aliases": [], "pauses": [],
            }
        elif kind == "reconcile":
            mappings = []
            source = payload["source_text"]
            for entity in payload["temp_entities"]:
                if entity["temp_id"] == "TEMP_WINDOW_BOY":
                    revealed = _IDENTITY_REVEAL in source
                    known = next(row for row in payload["registry"] if row["canonical_name"] == _CHARACTER_NAME)
                    mappings.append({
                        "temp_id": entity["temp_id"], "action": "merge" if revealed else "fallback",
                        "speaker_id": known["id"] if revealed else "SYS_EXTRA_MALE", "canonical_name": None,
                        "gender": "male", "aliases": ["The boy by the window"] if revealed else [],
                        "evidence": [{"quote": _IDENTITY_REVEAL if revealed else entity["sample_context"]}],
                    })
                else:
                    assert _NAMED_INTRO in source and _NAMED_SPEECH in source
                    mappings.append({
                        "temp_id": entity["temp_id"], "action": "promote", "speaker_id": None,
                        "canonical_name": _CHARACTER_NAME, "gender": "male", "aliases": [],
                        "evidence": [{"quote": _NAMED_INTRO}, {"quote": _NAMED_SPEECH}],
                    })
            result = {"mappings": mappings}
        elif kind == "voice":
            voice_ids = sorted(payload["voices"])
            result = {
                "assignments": [
                    {"role": role, "voice": voice_ids[idx % len(voice_ids)]}
                    for idx, role in enumerate(sorted(payload["roles"]))
                ]
            }
        elif kind == "voice_design":
            result = {'designs': [
                {'role': role, 'gender': '', 'age': '', 'pitch': 'low pitch' if i else 'moderate pitch',
                 'sample': 'Đêm nay trời yên tĩnh. Mọi người đã về nhà.'}
                for i, role in enumerate(payload['roles'])
            ]}
        else:
            raise AssertionError(f"Unexpected chat kind: {kind}")
        assert _schema_mismatch(result, schema) is None
        return result

    def fake_encode_chapter(clips, output: Path, *, pauses_ms=None) -> None:
        assert clips
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"ID3fake-mp3")

    monkeypatch.setattr(ui.ChatClient, "complete", fake_complete)
    monkeypatch.setattr(workflow, "TtsSession", _DummyTtsSession)
    monkeypatch.setattr(backend, "TtsSession", _DummyTtsSession)
    monkeypatch.setattr(ui, "TtsSession", _DummyTtsSession)
    monkeypatch.setattr(backend, "encode_chapter", fake_encode_chapter)
    monkeypatch.setattr(workflow, 'merge_chapters', lambda chapters, output:
                        output.write_bytes(b''.join(path.read_bytes() for path in chapters)))
    monkeypatch.setattr(ui.shutil, "which", lambda name: "ffmpeg" if name == "ffmpeg" else None)
    return kinds


def _configure_quick_machine(window: ui.MainWindow, tmp_path: Path, *, goal: bool = False) -> None:
    model_dir = tmp_path / "model"
    model_dir.mkdir(exist_ok=True)
    (model_dir / "tokens.txt").write_text("a 1\n", encoding="utf-8")
    window.machine.setValue("quick/goal_mode", "1" if goal else "0")
    window.machine.setValue("quick/base_url", "http://127.0.0.1:8080/v1")
    window.machine.setValue("quick/model", "fixture")
    window.machine.setValue("tts/engine", "kokoro")
    window.machine.setValue("tts/python", sys.executable)
    window.machine.setValue("tts/model", str(model_dir))


@pytest.mark.parametrize(('goal', 'reveal'), [(False, True), (True, True), (False, False), (True, False)])
def test_epub_prescan_resolves_cross_chapter_identity_before_voice_and_translation_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, goal: bool, reveal: bool,
) -> None:
    qt = _qt()
    monkeypatch.setattr(ui, "_warn", lambda *_: None)
    monkeypatch.setattr(ui, "_info", lambda *_: None)
    monkeypatch.setattr(ui, "_ask", lambda *_: True)
    ch1 = _NAMED_INTRO + " " + _NAMED_SPEECH
    ch2 = (_IDENTITY_REVEAL if reveal else "The boy by the window stood alone.")
    ch2 += ' The boy by the window said: “Hi.”'
    epub = _build_epub(tmp_path / "identity.epub", ["en"], [("Chapter 1", ch1), ("Chapter 2", ch2)])
    kinds = _install_identity_pipeline(monkeypatch)
    script_registries = []
    complete = ui.ChatClient.complete

    def remember_registry(self, instruction, payload, schema, *, kind):
        if kind == "script":
            script_registries.append([dict(row) for row in payload["registry"]])
        return complete(self, instruction, payload, schema, kind=kind)

    monkeypatch.setattr(ui.ChatClient, "complete", remember_registry)
    window = _isolated_window(tmp_path, monkeypatch)
    _configure_quick_machine(window, tmp_path, goal=goal)
    window.show()
    try:
        _pick_project(window, monkeypatch, tmp_path / "series", create=True)
        _append_epub(window, monkeypatch, epub)
        _wait_until(qt, window, lambda: len(window.project.chapters()) == 2)
        assert kinds == []
        window.resume_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == "review")
        project = window.project
        assert project is not None
        public_id = identities.resolve_id(project, _CHARACTER_NAME)
        assert public_id is not None and public_id.startswith("char_")
        character_id = identities.internal_id(project, public_id)
        assert character_id is not None
        assert [row[:2] for row in project.characters()] == [(character_id, _CHARACTER_NAME)]
        assert all([row['id'] for row in roster] == ['c1'] for roster in script_registries)
        assert kinds.count("prescan") == 1 and kinds.count("script") == 2
        assert kinds.count("reconcile") == (0 if reveal else 1)
        assert {span.speaker_id for span in project.spans(1) if span.segment_type == "dialogue"} == {public_id}
        expected = public_id if reveal else "SYS_EXTRA_MALE"
        assert {span.speaker_id for span in project.spans(2) if span.segment_type == "dialogue"} == {expected}
        assert identities.resolve_id(project, "The boy by the window") == (public_id if reveal else None)
        expected_roles = {"narrator", f"character:{character_id}"}
        if not reveal:
            expected_roles.add("extra_male")
            assert window.cast_banner.isVisible()
        assert set(project.voice_assignments(TARGET, "kokoro")) == expected_roles
        assert all(project.status(cid, "translate", TARGET) == "done" for cid in (1, 2))
        assert workflow.phase_state(project, 2, engine="kokoro") == "pending"
        assert not project.audio_current(1, TARGET) and not project.audio_current(2, TARGET)
        prepared_calls = list(kinds)
        window.approve_render_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == "translation_review")
        assert kinds == prepared_calls
        assert workflow.phase_state(project, 1, engine="kokoro") == "approved"
        assert workflow.phase_state(project, 2, engine="kokoro") == "done"
        assert not project.audio_current(1, TARGET) and not project.audio_current(2, TARGET)
        project_root = project.root
    finally:
        window.close()

    with Project(project_root) as reopened:
        assert identities.resolve_id(reopened, _CHARACTER_NAME) == public_id
        assert identities.resolve_id(reopened, "The boy by the window") == (public_id if reveal else None)
        assert {span.speaker_id for span in reopened.spans(2) if span.segment_type == "dialogue"} == {expected}


@pytest.mark.parametrize("goal", [False, True])
@pytest.mark.parametrize("uncertain_kind", ["prescan", "script", "reconcile"])
def test_uncertain_chapter_request_requires_explicit_replay_after_reopen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, goal: bool, uncertain_kind: str,
) -> None:
    qt = _qt()
    monkeypatch.setattr(ui, "_warn", lambda *_: None)
    monkeypatch.setattr(ui, "_info", lambda *_: None)
    asks = []
    allow = {"value": False}
    monkeypatch.setattr(ui, "_ask", lambda _, message: asks.append(message) or allow["value"])
    epub = _build_epub(tmp_path / "uncertain.epub", ["en"], [
        ("Chapter 1", 'The classroom was quiet. Kiyotaka Ayanokouji said: “Hello.”' +
         (' The boy by the window said: “Wait.”' if uncertain_kind == "reconcile" else '')),
    ])
    kinds = _install_identity_pipeline(monkeypatch, uncertain_kind=uncertain_kind)
    window = _isolated_window(tmp_path, monkeypatch)
    _configure_quick_machine(window, tmp_path, goal=goal)
    try:
        project = _pick_project(window, monkeypatch, tmp_path / "series", create=True)
        with project.db:
            public_id = identities.register_character(project, _CHARACTER_NAME, gender="male")
        project.allow_endpoint("http://127.0.0.1:8080/v1")
        _append_epub(window, monkeypatch, epub)
        _wait_until(qt, window, lambda: len(project.chapters()) == 1)
        assert kinds == []
        window.resume_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == "uncertain")
        assert kinds.count(uncertain_kind) == 1
        assert project.status(1, "translate", TARGET) != "done"
        assert not project.audio_current(1, TARGET)
        project_root = project.root
        before_reopen = list(kinds)
    finally:
        window.close()

    reopened = _isolated_window(tmp_path, monkeypatch)
    _configure_quick_machine(reopened, tmp_path, goal=goal)
    try:
        _pick_project(reopened, monkeypatch, project_root, create=False)
        qt.processEvents()
        assert reopened._quick_action == "uncertain"
        assert kinds == before_reopen
        asks.clear()
        reopened.resume_btn.click()
        qt.processEvents()
        assert len(asks) == 1 and "tính phí" in asks[0]
        assert kinds == before_reopen and reopened._quick_action == "uncertain"
        asks.clear()
        allow["value"] = True
        reopened.resume_btn.click()
        _wait_until(qt, reopened, lambda: reopened._quick_action == "review")
        assert len(asks) == 1
        assert kinds.count("prescan") == (2 if uncertain_kind == "prescan" else 1)
        assert kinds.count("script") == (2 if uncertain_kind == "script" else 1)
        assert kinds.count("reconcile") == (2 if uncertain_kind == "reconcile" else 0)
        assert identities.resolve_id(reopened.project, _CHARACTER_NAME) == public_id
        assert reopened.project.status(1, "translate", TARGET) == "done"
        assert workflow.phase_state(reopened.project, 2, engine="kokoro") == "pending"
        assert not reopened.project.audio_current(1, TARGET)
    finally:
        reopened.close()


def test_opening_finished_book_preserves_manual_speakers_listeners_translations_and_voices(tmp_path, monkeypatch):
    qt = _qt()
    monkeypatch.setattr(ui, "_warn", lambda *_: None)
    monkeypatch.setattr(ui, "_info", lambda *_: None)
    kinds = _install_identity_pipeline(monkeypatch)
    root = tmp_path / "library" / "finished"
    window = _isolated_window(tmp_path, monkeypatch)
    _configure_quick_machine(window, tmp_path)
    config = local_tts.TtsConfig(engine="kokoro", python=Path(sys.executable), model=tmp_path / "model")
    with Project(root, create=True) as project:
        ch1 = 'Kiyotaka Ayanokouji said: "One."'
        ch2 = 'Suzune Horikita replied: "Two."'
        project.edit_chapters([DraftChapter("Ch 1", ch1), DraftChapter("Ch 2", ch2)])
        with project.db:
            public_id = identities.register_character(project, _CHARACTER_NAME, gender="male")
            listener_id = identities.register_character(project, "Suzune Horikita", gender="female")
            character_id = identities.internal_id(project, public_id)
            listener = identities.internal_id(project, listener_id)
            for cid, text, speaker, speaker_id, addressee in (
                (1, ch1, character_id, public_id, listener),
                (2, ch2, listener, listener_id, character_id),
            ):
                cursor = project.db.execute(
                    """INSERT INTO spans(chapter,start,end,role,character,manual,addressee_kind,
                       addressee,addressee_manual,segment_type,speaker_id,emotion,pov_type)
                       VALUES (?,0,?,'character',?,1,'character',?,1,'dialogue',?,'neutral','third_person')""",
                    (cid, len(text), speaker, addressee, speaker_id),
                )
                project.db.execute(
                    "INSERT INTO translations VALUES (?, ?, 'Bản dịch máy', 'Bản dịch đã sửa tay', 0)",
                    (cursor.lastrowid, TARGET),
                )
                project.db.executemany(
                    "INSERT INTO chapter_runs VALUES (?, ?, ?, ?)",
                    [(cid, "analyze", "", "done"), (cid, "scene", "", "done"),
                     (cid, "translate", TARGET, "done"), (cid, "audio", TARGET, "done")]
                    + [(cid, "phase", str(phase), "approved") for phase in (1, 2, 3)],
                )
                project.db.execute("INSERT INTO audio VALUES (?, ?, 'fp', 1)", (cid, TARGET))
                out = project.audio_path(cid, TARGET)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(b"ID3mp3")
        project.set_voice(TARGET, f"character:{character_id}", local_tts.model_identity(config), "v1", True)
        project.set_voice(TARGET, f"character:{listener}", local_tts.model_identity(config), "v2", True)
        saved_voices = project.voice_assignments(TARGET, "kokoro")
        with project.db:
            project.db.execute('UPDATE audio SET current=1')
        project.set_setting("quick_import_state", "ready")
        project.set_setting("target_language", TARGET)
        project.set_setting("quick_voice_approved", "1")
        (project.root / EXPORT_NAME).write_text("done", encoding="utf-8")

    try:
        window._refresh_recent_projects()
        _pick_project(window, monkeypatch, root, create=False)
        qt.processEvents()
        assert window._quick_project and window._quick_action == "finished"
        assert kinds == []
        project = window.project
        assert project is not None
        span = project.spans(1, TARGET)[0]
        assert span.character_id == character_id and span.speaker_id == public_id and span.manual
        assert span.addressee_kind == "character" and span.addressee_id == listener and span.addressee_manual
        assert span.translation == "Bản dịch đã sửa tay" and not span.stale
        assert project.voice_assignments(TARGET, "kokoro") == saved_voices
        assert project.audio_current(1, TARGET) and project.audio_current(2, TARGET)
    finally:
        window.close()


@pytest.mark.parametrize('goal', [False, True])
def test_epub_with_empty_omnivoice_catalog_creates_voices_and_pauses_at_reviews(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, goal: bool,
) -> None:
    qt = _qt()
    monkeypatch.setattr(ui, '_ask', lambda *_: True)
    warnings = []
    monkeypatch.setattr(ui, '_warn', lambda _, message: warnings.append(message))
    kinds = _install_identity_pipeline(monkeypatch)
    voices: list[local_tts.Voice] = []
    opened = []
    loads = []
    monkeypatch.setattr(ui.QDesktopServices, 'openUrl', lambda url: opened.append(Path(url.toLocalFile())) or True)

    class OmniSession(_DummyTtsSession):
        def __init__(self, config):
            super().__init__(config)
            loads.append(config)

        def voices(self, language=None):
            return [voice for voice in voices if language is None or voice.language == language]

        def create_voice(self, label, language, text, *, instruct):
            preview = tmp_path / f'generated-{len(voices) + 1}.wav'
            preview.write_bytes(b'RIFFfakewav')
            voice = local_tts.Voice(f'generated-{len(voices) + 1}', label, language,
                                    description=instruct, sample_text=text, preview=preview)
            voices.append(voice)
            return voice, preview

    monkeypatch.setattr(workflow, 'TtsSession', OmniSession)
    monkeypatch.setattr(backend, 'TtsSession', OmniSession)
    monkeypatch.setattr(ui, 'TtsSession', OmniSession)
    text = 'The classroom was quiet. Kiyotaka Ayanokouji said: “Hello.”'
    epub = _build_epub(tmp_path / 'book.epub', ['en'], [('Chapter 1', text)])
    window = _isolated_window(tmp_path, monkeypatch)
    _configure_quick_machine(window, tmp_path, goal=goal)
    window.machine.setValue('tts/engine', 'omnivoice')
    window.show()
    try:
        project = _pick_project(window, monkeypatch, tmp_path / 'series', create=True)
        with project.db:
            identities.register_character(project, _CHARACTER_NAME, gender="male")
        project.set_voice(TARGET, 'narrator', 'vieneu:fixture', 'saved-vieneu', True)
        _append_epub(window, monkeypatch, epub)
        _wait_until(qt, window, lambda: len(project.chapters()) == 1)
        assert not kinds and not loads
        window.resume_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'review')
        project = window.project
        assert project is not None
        assignments = project.voice_assignments(TARGET, 'omnivoice')
        character_role = f'character:{project.characters()[0][0]}'
        assert {r: voice for r, (_, voice, _) in assignments.items()} == {
            'narrator': 'generated-2', character_role: 'generated-1',
        }
        assert project.voice_assignments(TARGET, 'vieneu')['narrator'] == (
            'vieneu:fixture', 'saved-vieneu', True)
        assert kinds.count('voice_design') == 2 and 'voice' not in kinds
        assert kinds.count('prescan') == 1 and kinds.count('script') == 1 and 'reconcile' not in kinds
        assert len(loads) == 1
        assert project.status(1, 'translate', TARGET) == 'done'
        assert workflow.phase_state(project, 2, engine='omnivoice') == 'pending'
        assert window.design_omni_voices_btn.isVisible()
        assert not project.audio_current(1, TARGET)
        assert window.omni_voice_details.isVisible()
        for row, expected_role in enumerate(('narrator', character_role)):
            window.cast_table.setCurrentCell(row, 0)
            voice_id = assignments[expected_role][1]
            voice = next(voice for voice in voices if voice.id == voice_id)
            assert window.omni_voice_description.text() == voice.description
        before_loads = len(loads)
        selected = next(voice for voice in voices if voice.id == assignments[character_role][1])
        window.preview_voice_btn.click()
        assert opened == [selected.preview] and len(loads) == before_loads
        combo = window.voice_picker
        other = next(voice for voice in voices if voice.id == assignments['narrator'][1])
        combo.setCurrentIndex(combo.findData(other.id))
        assert window.omni_voice_description.text() == other.description
        window.preview_voice_btn.click()
        assert opened[-1] == other.preview and len(loads) == before_loads
        combo.setCurrentIndex(combo.findData(selected.id))
        selected.preview.unlink()
        window.preview_voice_btn.click()
        assert len(opened) == 2 and len(loads) == before_loads
        assert len(warnings) == 1 and 'WAV mẫu' in warnings.pop()
        selected.preview.write_bytes(b'RIFFfakewav')
        prepared_calls = list(kinds)
        window.approve_render_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'translation_review')
        assert kinds == prepared_calls
        assert not project.audio_current(1, TARGET)
        window.approve_phase_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'audio_review')
        assert project.audio_current(1, TARGET)
        window.approve_phase_btn.click()
        _wait_until(qt, window, lambda: window._quick_action == 'finished')
        assert project.audio_current(1, TARGET)

        window.tabs.setCurrentWidget(window.cast_tab)
        window.manual_action.setChecked(True)
        window.cast_ver.setCurrentIndex(1)
        window.design_omni_voices_btn.click()
        _wait_until(qt, window, lambda: bool(project.voice_assignments('original', 'omnivoice')))
        assert {v[1] for v in project.voice_assignments('original', 'omnivoice').values()} == {'generated-3', 'generated-4'}
        assert {v.language for v in voices[2:]} == {'en'}
        assert kinds.count('voice_design') == 3
        assert not warnings
    finally:
        window.close()
