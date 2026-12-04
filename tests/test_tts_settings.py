from __future__ import annotations

from pathlib import Path
import sys

import pytest
from PySide6.QtWidgets import QDialog

from story_audiobook import settings_dialog as settings_ui
from test_goal_ui import _isolated_window, _qt


@pytest.fixture
def installed_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "app"
    monkeypatch.setattr(settings_ui, "__file__", str(root / "src" / "story_audiobook" / "settings_dialog.py"))
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    for environment in ("venv", "omnivoice", "kokoro"):
        python = root / "runtime" / environment / "Scripts" / "python.exe"
        python.parent.mkdir(parents=True)
        python.touch()
    models = root / "runtime" / "models"
    for name in ("OmniVoice", "Kokoro"):
        (models / name).mkdir(parents=True)
    repository = models / "models--pnnbao-ump--VieNeu-TTS-v3-Turbo"
    (repository / "refs").mkdir(parents=True)
    (repository / "refs" / "main").write_text("a" * 40, encoding="utf-8")
    (repository / "snapshots" / ("a" * 40)).mkdir(parents=True)
    return root


@pytest.mark.parametrize("executable", [None, "StoryAudiobook.exe", "dist/StoryAudiobook.exe", "dist/FluentUI/StoryAudiobook-OmniVoice.exe"])
def test_tts_settings_detect_installed_runtime_without_using_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed_runtime: Path,
    executable: str | None,
) -> None:
    if executable is not None:
        monkeypatch.setattr(sys, "frozen", True)
        monkeypatch.setattr(sys, "executable", str(installed_runtime / executable))
    monkeypatch.chdir(tmp_path)
    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    dialog = settings_ui.SettingsDialog(window._MachineDefaults(window.machine), window.machine, window, log_root=tmp_path)
    try:
        for engine, environment, model in (
            ("vieneu", "venv", Path("models--pnnbao-ump--VieNeu-TTS-v3-Turbo") / "snapshots" / ("a" * 40)),
            ("omnivoice", "omnivoice", Path("OmniVoice")),
            ("kokoro", "kokoro", Path("Kokoro")),
        ):
            dialog.engine.setCurrentText(engine)
            assert Path(dialog.python.text()) == installed_runtime / "runtime" / environment / "Scripts" / "python.exe"
            assert Path(dialog.model_dir.text()) == installed_runtime / "runtime" / "models" / model
            assert dialog.device.currentText() == "cpu"
            assert dialog.hf_cache_row.isEnabled() == (engine == "vieneu")
        dialog.reject()
    finally:
        dialog.close()
        window.close()


def test_tts_settings_keep_custom_profiles_after_switch_save_and_reopen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed_runtime: Path,
) -> None:
    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    original_model = tmp_path / "custom-vieneu"
    original_model.mkdir()
    original = {"python": sys.executable, "model": str(original_model), "device": "cpu", "hf_cache": str(tmp_path)}
    window.machine.setValue("tts/engine", "vieneu")
    for name, value in original.items():
        window.machine.setValue(f"tts/{name}", value)
    defaults = window._MachineDefaults(window.machine)
    dialog = settings_ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path, omni_voice_dir=tmp_path / "voices")
    try:
        assert dialog.python.text() == original["python"]
        assert dialog.model_dir.text() == original["model"]
        dialog.engine.setCurrentText("omnivoice")
        dialog.python.setText(sys.executable)
        custom_omni = tmp_path / "custom-omni"
        custom_omni.mkdir()
        dialog.model_dir.setText(str(custom_omni))
        dialog.device.setCurrentText("cuda")
        dialog.engine.setCurrentText("vieneu")
        assert dialog.python.text() == original["python"]
        assert dialog.model_dir.text() == original["model"]
        assert dialog.hf_cache.text() == original["hf_cache"]
        assert dialog.device.currentText() == "cpu"
        dialog.engine.setCurrentText("omnivoice")
        assert dialog.model_dir.text() == str(custom_omni)
        assert dialog.device.currentText() == "cuda"
        dialog.accept()
        assert dialog.result() == QDialog.DialogCode.Accepted
        selected = window._tts_config()
        assert selected.engine == "omnivoice"
        assert selected.python == Path(sys.executable).resolve()
        assert selected.model == custom_omni.resolve()
        assert selected.device == "cuda"
        assert selected.hf_cache is None
        reopened = settings_ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path)
        try:
            assert reopened.engine.currentText() == "omnivoice"
            assert reopened.model_dir.text() == str(custom_omni)
            assert reopened.device.currentText() == "cuda"
            reopened.engine.setCurrentText("vieneu")
            assert reopened.python.text() == original["python"]
            assert reopened.model_dir.text() == original["model"]
            assert reopened.hf_cache.text() == original["hf_cache"]
            assert reopened.device.currentText() == "cpu"
            reopened.accept()
            selected = window._tts_config()
            assert selected.engine == "vieneu"
            assert selected.model == original_model.resolve()
            assert selected.hf_cache == tmp_path.resolve()
        finally:
            reopened.close()
    finally:
        dialog.close()
        window.close()


def test_tts_settings_cancel_does_not_save_any_engine_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed_runtime: Path,
) -> None:
    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    window.machine.setValue("tts/engine", "kokoro")
    window.machine.setValue("tts/python", sys.executable)
    window.machine.setValue("tts/model", "custom-kokoro")
    before = {key: window.machine.value(key) for key in window.machine.allKeys()}
    defaults = window._MachineDefaults(window.machine)
    dialog = settings_ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path)
    try:
        dialog.model_dir.setText("discard-kokoro")
        dialog.engine.setCurrentText("omnivoice")
        dialog.model_dir.setText("discard-omnivoice")
        dialog.device.setCurrentText("cuda")
        dialog.reject()
        assert {key: window.machine.value(key) for key in window.machine.allKeys()} == before
        reopened = settings_ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path)
        try:
            assert reopened.engine.currentText() == "kokoro"
            assert reopened.model_dir.text() == "custom-kokoro"
            reopened.engine.setCurrentText("omnivoice")
            assert Path(reopened.model_dir.text()) == installed_runtime / "runtime" / "models" / "OmniVoice"
            assert reopened.device.currentText() == "cpu"
            reopened.reject()
        finally:
            reopened.close()
    finally:
        dialog.close()
        window.close()


def test_tts_settings_missing_runtime_never_reuses_other_engine_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings_ui, "__file__", str(tmp_path / "src" / "story_audiobook" / "settings_dialog.py"))
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    window.machine.setValue("tts/engine", "vieneu")
    window.machine.setValue("tts/python", sys.executable)
    window.machine.setValue("tts/model", "saved-vieneu")
    dialog = settings_ui.SettingsDialog(window._MachineDefaults(window.machine), window.machine, window, log_root=tmp_path)
    try:
        dialog.engine.setCurrentText("omnivoice")
        assert dialog.python.text() == ""
        assert dialog.model_dir.text() == ""
        dialog.engine.setCurrentText("vieneu")
        assert dialog.python.text() == sys.executable
        assert dialog.model_dir.text() == "saved-vieneu"
        dialog.reject()
    finally:
        dialog.close()
        window.close()


def test_tts_advanced_paths_are_hidden_and_readiness_follows_drafts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed_runtime: Path,
) -> None:
    qt = _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    before = {key: window.machine.value(key) for key in window.machine.allKeys()}
    dialog = settings_ui.SettingsDialog(window._MachineDefaults(window.machine), window.machine, window, log_root=tmp_path)
    dialog.section_nav.setCurrentRow(1)
    dialog.show()
    qt.processEvents()
    try:
        assert dialog.engine.isVisible() and dialog.tts_btn.isVisible()
        assert not dialog.python.isVisible() and not dialog.model_dir.isVisible()
        assert 'Đã tìm thấy' in dialog.tts_readiness.text()
        dialog.tts_advanced.click()
        assert dialog.python.isVisible() and dialog.device.isVisible()
        dialog.python.setText(str(tmp_path / 'missing-python.exe'))
        assert 'Chưa tìm thấy Python' in dialog.tts_readiness.text()
        dialog.model_dir.setText('')
        assert 'thư mục mô hình' in dialog.tts_readiness.text()
        dialog.engine.setCurrentText('omnivoice')
        assert 'audio_tokenizer' in dialog.tts_setup_guidance.text()
        assert 'Đã tìm thấy' in dialog.tts_readiness.text()
        dialog.engine.setCurrentText('vieneu')
        assert 'snapshot VieNeu' in dialog.tts_setup_guidance.text()
        assert 'Chưa tìm thấy Python' in dialog.tts_readiness.text()
        dialog.reject()
        assert {key: window.machine.value(key) for key in window.machine.allKeys()} == before
        assert dialog._workers == []
    finally:
        dialog.close()
        window.close()


def test_corrupted_voice_whitelist_keeps_load_catalog_enabled_for_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed_runtime: Path,
) -> None:
    from story_audiobook.store import Project

    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = Project(tmp_path / 'book', create=True)
    window._set_project(project)
    project.set_setting('voice_whitelist:vieneu:vi', '{corrupt json')
    dialog = settings_ui.SettingsDialog(project, window.machine, window, log_root=tmp_path)
    try:
        assert dialog._voice_catalog_scope == ('vieneu', 'vi')
        assert dialog.load_voices_btn.isEnabled()
        assert 'không hợp lệ' in dialog.voice_whitelist_status.text()
    finally:
        dialog.close()
        window.close()


def test_editing_tts_paths_invalidates_voice_catalog_cache_without_breaking_engine_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed_runtime: Path,
) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTableWidgetItem
    from story_audiobook.local_tts import Voice
    from story_audiobook.store import Project

    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = Project(tmp_path / 'book', create=True)
    window._set_project(project)
    dialog = settings_ui.SettingsDialog(project, window.machine, window, log_root=tmp_path)
    try:
        voice = Voice(id='v1', label='Voice 1', language='vi')
        dialog._voice_catalogs[('vieneu', 'vi')] = [voice]
        dialog._voice_catalogs[('kokoro', 'vi')] = [Voice(id='k1', label='Kokoro 1', language='vi')]

        dialog.engine.setCurrentText('kokoro')
        assert ('vieneu', 'vi') in dialog._voice_catalogs
        assert ('kokoro', 'vi') in dialog._voice_catalogs

        dialog.engine.setCurrentText('vieneu')
        dialog.model_dir.setText(str(tmp_path / 'changed-model'))
        assert ('vieneu', 'vi') not in dialog._voice_catalogs
        assert ('kokoro', 'vi') in dialog._voice_catalogs

        dialog._voice_catalogs[('vieneu', 'vi')] = [voice]
        dialog.voice_catalog_table.setRowCount(1)
        stale_item = QTableWidgetItem('Stale')
        stale_item.setData(Qt.ItemDataRole.UserRole, 'missing-id')
        dialog.voice_catalog_table.setItem(0, 0, stale_item)
        dialog.voice_catalog_table.setCurrentCell(0, 0)
        dialog._preview_catalog_voice()
    finally:
        dialog.close()
        window.close()


def test_translation_style_setting_persists_and_enforces_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed_runtime: Path,
) -> None:
    from story_audiobook.store import Project

    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = Project(tmp_path / 'book', create=True)
    project.set_setting('translation_style', 'Giữ giọng kể tự nhiên')
    window._set_project(project)
    warnings: list[str] = []
    monkeypatch.setattr(settings_ui, '_warn', lambda _, message: warnings.append(message))
    dialog = settings_ui.SettingsDialog(project, window.machine, window, log_root=tmp_path)
    try:
        assert dialog.translation_style.toPlainText() == 'Giữ giọng kể tự nhiên'
        dialog.translation_style.setPlainText('x' * 2001)
        dialog.accept()
        assert warnings and '2000' in warnings[0]
        assert project.setting('translation_style') == 'Giữ giọng kể tự nhiên'

        warnings.clear()
        dialog.translation_style.setPlainText('  Giọng trầm, ít Hán Việt  ')
        dialog.accept()
        assert not warnings
        assert project.setting('translation_style') == 'Giọng trầm, ít Hán Việt'
    finally:
        dialog.close()
        window.close()
