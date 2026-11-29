from __future__ import annotations

from pathlib import Path
import sys

import pytest
from PySide6.QtWidgets import QDialog

from story_audiobook import app as ui
from test_goal_ui import _isolated_window, _qt


@pytest.fixture
def installed_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "app"
    monkeypatch.setattr(ui, "__file__", str(root / "src" / "story_audiobook" / "app.py"))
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
    dialog = ui.SettingsDialog(window._MachineDefaults(window.machine), window.machine, window, log_root=tmp_path)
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
    dialog = ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path, omni_voice_dir=tmp_path / "voices")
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
        reopened = ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path)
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
    dialog = ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path)
    try:
        dialog.model_dir.setText("discard-kokoro")
        dialog.engine.setCurrentText("omnivoice")
        dialog.model_dir.setText("discard-omnivoice")
        dialog.device.setCurrentText("cuda")
        dialog.reject()
        assert {key: window.machine.value(key) for key in window.machine.allKeys()} == before
        reopened = ui.SettingsDialog(defaults, window.machine, window, log_root=tmp_path)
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
    monkeypatch.setattr(ui, "__file__", str(tmp_path / "src" / "story_audiobook" / "app.py"))
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    window.machine.setValue("tts/engine", "vieneu")
    window.machine.setValue("tts/python", sys.executable)
    window.machine.setValue("tts/model", "saved-vieneu")
    dialog = ui.SettingsDialog(window._MachineDefaults(window.machine), window.machine, window, log_root=tmp_path)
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
