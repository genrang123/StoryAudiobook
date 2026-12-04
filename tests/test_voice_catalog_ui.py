from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QDialog

from story_audiobook import app as ui
from story_audiobook import settings_dialog as settings_ui
from story_audiobook.local_tts import Voice
from story_audiobook.ui_common import _sample_text
from story_audiobook.store import AnalysisSpan, Project
from story_audiobook.voice_policy import save_voice_policy, voice_policy
from test_goal_ui import _isolated_window, _qt
from test_studio_ui import _create_book


@pytest.fixture
def catalog_ui(tmp_path, monkeypatch):
    _qt()
    project = _create_book(tmp_path / 'library' / 'catalog', 'Catalog', [('One', 'Hello. Alice spoke.')])
    chapter = project.chapters()[0]
    with project.db:
        project.apply_analysis(chapter.id, 0, len(chapter.text),
                               [AnalysisSpan(0, 7, 'narrator', ''),
                                AnalysisSpan(7, len(chapter.text), 'character', 'Alice')], [], {})
    window = _isolated_window(tmp_path, monkeypatch)
    model = tmp_path / 'model'
    model.mkdir()
    (model / 'config.json').write_text('{}', encoding='utf-8')
    profile = dict(python=sys.executable, model=str(model), device='cpu', hf_cache=str(tmp_path))
    monkeypatch.setattr(settings_ui.SettingsDialog, '_installed_tts', staticmethod(lambda engine: dict(profile)))
    window.machine.setValue('tts/engine', 'vieneu')
    for key, value in profile.items():
        window.machine.setValue(f'tts/{key}', value)
    window._set_project(project)
    window.tabs.setCurrentWidget(window.cast_tab)
    preview = tmp_path / 'saved-omni.wav'
    preview.write_bytes(b'RIFFsaved')
    catalogs = {
        'vieneu': [Voice('v-a', 'An', 'vi', description='Trầm'),
                   Voice('v-b', 'Bình', 'vi', description='Sáng')],
        'omnivoice': [Voice('o-a', 'Omni An', 'vi', preview=preview, description='Giọng trầm'),
                      Voice('o-b', 'Omni Bình', 'vi', preview=preview),
                      Voice('o-sad', 'Omni An buồn', 'vi', preview=preview,
                            base_voice_id='o-a', emotion='sad')],
    }
    calls, opened, warnings, dialogs = [], [], [], []

    class Session:
        def __init__(self, config):
            self.engine = config.engine
            calls.append(('session', self.engine))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def voices(self, language=None):
            calls.append(('voices', self.engine, language))
            if language == 'en':
                return [Voice('english', 'English', 'en')]
            return catalogs[self.engine]

        def synthesize(self, text, voice_id, language, output):
            assert self.engine == 'vieneu', 'OmniVoice preview must only play its saved WAV'
            calls.append(('synthesize', voice_id, language, text))
            output.write_bytes(b'RIFFsample')

        def create_voice(self, *_args, **_kwargs):
            pytest.fail('Catalog operations must not generate OmniVoice voices')

    def run(self, job, done, *_args, **_kwargs):
        done(job(lambda _message: None))

    def make_dialog():
        dialog = settings_ui.SettingsDialog(window.project, window.machine, window,
                                   log_root=project.root, omni_voice_dir=tmp_path / 'voices')
        matches = dialog.section_nav.findItems('Giọng đọc offline', Qt.MatchFlag.MatchExactly)
        dialog.section_nav.setCurrentItem(matches[0])
        dialogs.append(dialog)
        return dialog

    monkeypatch.setattr(settings_ui.SettingsDialog, '_run_worker', run)
    monkeypatch.setattr(settings_ui, 'TtsSession', Session)
    monkeypatch.setattr(ui, 'TtsSession', Session)
    monkeypatch.setattr(settings_ui, '_warn', lambda _parent, message: warnings.append(message))
    monkeypatch.setattr(ui, '_warn', lambda _parent, message: warnings.append(message))
    monkeypatch.setattr(settings_ui.QDesktopServices, 'openUrl', lambda url: opened.append(Path(url.toLocalFile())) or True)
    yield make_dialog, window, project, catalogs, calls, opened, warnings
    for dialog in dialogs:
        dialog.reject()
        dialog.deleteLater()
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _checked(dialog):
    table = dialog.voice_catalog_table
    return {table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            for row in range(table.rowCount()) if table.item(row, 0).checkState() == Qt.CheckState.Checked}


def _check(dialog, voice_id, checked):
    table = dialog.voice_catalog_table
    row = next(row for row in range(table.rowCount())
               if table.item(row, 0).data(Qt.ItemDataRole.UserRole) == voice_id)
    table.item(row, 0).setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)


@pytest.mark.parametrize('engine, expected', [('vieneu', {'v-a', 'v-b'}), ('omnivoice', {'o-a', 'o-b'})])
def test_settings_catalog_loads_base_voices_and_metadata(catalog_ui, engine, expected):
    make_dialog, _, project, catalogs, calls, *_ = catalog_ui
    dialog = make_dialog()
    dialog.whitelist_engine.setCurrentText(engine)
    dialog.load_voices_btn.click()
    assert _checked(dialog) == expected
    assert voice_policy(project, engine, 'vi') == (None, False)
    table = dialog.voice_catalog_table
    assert table.item(0, 1).text() == catalogs[engine][0].label
    assert table.item(0, 2).text() == 'vi'
    assert table.item(0, 3).text() == catalogs[engine][0].description
    assert catalogs[engine][0].id in table.item(0, 1).toolTip()
    assert not any(call[0] == 'synthesize' for call in calls)


def test_settings_save_keeps_drafts_across_reload_engine_and_language_switch(catalog_ui):
    make_dialog, _, project, _, calls, *_ = catalog_ui
    dialog = make_dialog()
    dialog.load_voices_btn.click()
    _check(dialog, 'v-b', False)
    dialog.share_voices_check.setChecked(True)
    dialog.load_voices_btn.click()
    assert _checked(dialog) == {'v-a'}
    dialog.whitelist_engine.setCurrentText('omnivoice')
    dialog.load_voices_btn.click()
    _check(dialog, 'o-a', False)
    dialog.voice_reading.setCurrentIndex(1)
    dialog.load_voices_btn.click()
    _check(dialog, 'english', False)
    dialog.voice_reading.setCurrentIndex(0)
    assert _checked(dialog) == {'o-b'}
    dialog.whitelist_engine.setCurrentText('vieneu')
    assert _checked(dialog) == {'v-a'}
    assert dialog.share_voices_check.isChecked()
    assert 'Chưa lưu' in dialog.voice_whitelist_status.text()
    assert voice_policy(project, 'vieneu', 'vi') == (None, False)
    before = list(calls)
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert calls == before
    assert voice_policy(project, 'vieneu', 'vi') == ({'v-a'}, True)
    assert voice_policy(project, 'omnivoice', 'vi') == ({'o-b'}, False)
    assert voice_policy(project, 'omnivoice', 'en') == (set(), False)
    reopened = make_dialog()
    reopened.load_voices_btn.click()
    assert _checked(reopened) == {'v-a'}
    assert reopened.share_voices_check.isChecked()


def test_settings_cancel_discards_whitelist_and_engine_edits(catalog_ui):
    make_dialog, window, project, *_ = catalog_ui
    save_voice_policy(project, 'vieneu', 'vi', ['v-a', 'v-b'], False)
    before = list(project.db.execute('SELECT name,value FROM settings ORDER BY name'))
    dialog = make_dialog()
    dialog.load_voices_btn.click()
    _check(dialog, 'v-b', False)
    dialog.share_voices_check.setChecked(True)
    dialog.whitelist_engine.setCurrentText('omnivoice')
    dialog.load_voices_btn.click()
    _check(dialog, 'o-a', False)
    dialog.reject()
    assert list(project.db.execute('SELECT name,value FROM settings ORDER BY name')) == before
    assert window.machine.value('tts/engine') == 'vieneu'
    reopened = make_dialog()
    reopened.load_voices_btn.click()
    assert _checked(reopened) == {'v-a', 'v-b'}
    assert not reopened.share_voices_check.isChecked()


def test_empty_whitelist_survives_project_reopen(catalog_ui):
    make_dialog, window, project, *_ = catalog_ui
    dialog = make_dialog()
    dialog.load_voices_btn.click()
    _check(dialog, 'v-a', False)
    _check(dialog, 'v-b', False)
    dialog.accept()
    root = project.root
    window._set_project(None)
    reopened = Project(root)
    window._set_project(reopened)
    dialog = make_dialog()
    dialog.load_voices_btn.click()
    assert not _checked(dialog)
    assert voice_policy(reopened, 'vieneu', 'vi') == (set(), False)


@pytest.mark.parametrize('engine, voice_id', [('omnivoice', 'o-a'), ('vieneu', 'v-b')])
def test_settings_preview_needs_no_assigned_role(catalog_ui, engine, voice_id):
    make_dialog, _, _, catalogs, calls, opened, warnings = catalog_ui
    dialog = make_dialog()
    dialog.whitelist_engine.setCurrentText(engine)
    dialog.load_voices_btn.click()
    table = dialog.voice_catalog_table
    row = next(row for row in range(table.rowCount())
               if table.item(row, 0).data(Qt.ItemDataRole.UserRole) == voice_id)
    table.setCurrentCell(row, 1)
    before = list(calls)
    dialog.preview_catalog_voice_btn.click()
    assert len(opened) == 1 and not warnings
    if engine == 'omnivoice':
        assert opened == [catalogs[engine][0].preview]
        assert calls == before
    else:
        assert ('synthesize', voice_id, 'vi', _sample_text('vi')) in calls


def test_cast_shortcut_opens_settings_and_refreshes_saved_policy(catalog_ui, monkeypatch):
    _, window, project, catalogs, *_ = catalog_ui
    project.set_voice('vi', 'narrator', 'vieneu:fixture', 'v-b', True)
    before = project.voice_assignments('vi', 'vieneu')
    window._voices_cache['vi'] = catalogs['vieneu']
    window._refresh_cast()
    window._quick_project = True

    def edit(dialog):
        assert dialog.section_nav.currentItem().text() == 'Giọng đọc offline'
        assert not window.cast_tab.isAncestorOf(dialog.voice_catalog_table)
        dialog.load_voices_btn.click()
        _check(dialog, 'v-b', False)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(settings_ui.SettingsDialog, 'exec', edit)
    window.voice_whitelist_btn.click()
    assert voice_policy(project, 'vieneu', 'vi') == ({'v-a'}, False)
    assert window.voice_picker.currentData() == 'v-b'
    assert 'Đã lưu, ngoài danh sách' in window.voice_picker.currentText()
    assert project.voice_assignments('vi', 'vieneu') == before
    character_row = next(row for row in range(window.cast_table.rowCount())
                         if window.cast_table.item(row, 0).data(Qt.ItemDataRole.UserRole).startswith('character:'))
    window.cast_table.setCurrentCell(character_row, 0)
    assert window.voice_picker.findData('v-b') == -1


def test_settings_catalog_controls_block_during_worker(catalog_ui):
    make_dialog, _, _, _, _, _, warnings = catalog_ui
    dialog = make_dialog()
    dialog.load_voices_btn.click()
    running = True
    worker = SimpleNamespace(isRunning=lambda: running)
    dialog._workers.append(worker)
    dialog._update_voice_catalog_controls()
    assert not dialog.voice_catalog_table.isEnabled()
    assert not dialog.share_voices_check.isEnabled()
    assert not dialog.preview_catalog_voice_btn.isEnabled()
    assert not dialog.load_voices_btn.isEnabled()
    dialog.accept()
    dialog.reject()
    assert len(warnings) == 1
    assert dialog._closing_on_cancel
    assert 'Đang hủy' in dialog.status.text()
    running = False
    dialog._workers.remove(worker)
    dialog._update_voice_catalog_controls()
    assert dialog.voice_catalog_table.isEnabled()
    assert dialog.preview_catalog_voice_btn.isEnabled()


def test_manual_duplicate_still_uses_policy_saved_in_settings(catalog_ui):
    make_dialog, window, project, catalogs, _, _, warnings = catalog_ui
    project.set_voice('vi', 'narrator', 'vieneu:fixture', 'v-a', True)
    window._voices_cache['vi'] = catalogs['vieneu']
    window._refresh_cast()
    role = f'character:{project.characters()[0][0]}'

    def select_duplicate():
        row = next(row for row in range(window.cast_table.rowCount())
                   if window.cast_table.item(row, 0).data(Qt.ItemDataRole.UserRole) == role)
        window.cast_table.setCurrentCell(row, 0)
        window.voice_picker.setCurrentIndex(window.voice_picker.findData('v-a'))
        window.save_cast_btn.click()

    select_duplicate()
    assert role not in project.voice_assignments('vi', 'vieneu')
    assert 'dùng chung' in warnings[-1]
    dialog = make_dialog()
    dialog.load_voices_btn.click()
    _check(dialog, 'v-b', False)
    dialog.share_voices_check.setChecked(True)
    dialog.accept()
    window._refresh_cast()
    select_duplicate()
    assert project.voice_assignments('vi', 'vieneu')[role][1] == 'v-a'


def test_disk_cache_hydrates_main_window_and_reopened_settings_without_loading_model(catalog_ui):
    from story_audiobook.local_tts import save_cached_voices

    _, window, project, catalogs, calls, *_ = catalog_ui
    save_cached_voices(window._voice_cache_path, window._tts_config(), 'vi', catalogs['vieneu'])
    assert calls == []

    window._voices_cache.clear()
    window._catalog_state.clear()
    window._refresh_cast()
    assert [v.id for v in window._voices_cache['vi']] == ['v-a', 'v-b']
    assert 'bộ nhớ đệm' in window.catalog_status.text()
    assert calls == []

    dialog = settings_ui.SettingsDialog(
        window.project, window.machine, window,
        log_root=project.root, omni_voice_dir=window._omni_voice_dir(),
        voice_cache_path=window._voice_cache_path,
    )
    try:
        matches = dialog.section_nav.findItems('Giọng đọc offline', Qt.MatchFlag.MatchExactly)
        dialog.section_nav.setCurrentItem(matches[0])
        assert _checked(dialog) == {'v-a', 'v-b'}
        assert calls == []
    finally:
        dialog.reject()
        dialog.deleteLater()


def test_phase_one_tab_click_auto_loads_cold_catalog_and_skips_warm_cache(catalog_ui, monkeypatch):
    _, window, _, catalogs, calls, *_ = catalog_ui
    monkeypatch.setattr(window, '_start_worker', lambda job, done, *_args, **_kwargs: done(job(lambda _m: None)))
    window._voices_cache.clear()
    window._catalog_state.clear()
    window._catalog_auto_attempted.clear()
    window._voice_cache_path.unlink(missing_ok=True)

    window.phase_nav.tabBarClicked.emit(0)
    assert [call[0] for call in calls] == ['session', 'voices']
    assert [v.id for v in window._voices_cache['vi']] == ['v-a', 'v-b']
    assert window._voice_cache_path.is_file()

    calls.clear()
    window._voices_cache.clear()
    window._catalog_state.clear()
    window._catalog_auto_attempted.clear()
    window.phase_nav.tabBarClicked.emit(0)
    assert calls == []
    assert [v.id for v in window._voices_cache['vi']] == ['v-a', 'v-b']


def test_manual_duplicate_allowed_with_share_even_when_enough_voices(catalog_ui):
    _, window, project, catalogs, _, _, warnings = catalog_ui
    project.set_voice('vi', 'narrator', 'vieneu:fixture', 'v-a', True)
    save_voice_policy(project, 'vieneu', 'vi', ['v-a', 'v-b'], True)
    window._voices_cache['vi'] = catalogs['vieneu']
    window._refresh_cast()
    role = f'character:{project.characters()[0][0]}'
    row = next(row for row in range(window.cast_table.rowCount())
               if window.cast_table.item(row, 0).data(Qt.ItemDataRole.UserRole) == role)
    window.cast_table.setCurrentCell(row, 0)
    window.voice_picker.setCurrentIndex(window.voice_picker.findData('v-a'))
    window.save_cast_btn.click()
    assert not warnings
    assert project.voice_assignments('vi', 'vieneu')[role][1] == 'v-a'


def test_omnivoice_voices_and_four_emotions_show_on_open_without_cache_or_load_click(catalog_ui):
    import json

    _, window, project, _, calls, *_ = catalog_ui
    omni_dir = window._omni_voice_dir()
    omni_dir.mkdir(parents=True, exist_ok=True)
    base_id = 'a' * 32

    def write_voice(vid: str, payload: dict[str, str]) -> None:
        folder = omni_dir / vid
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'reference.wav').write_bytes(b'RIFFsaved')
        (folder / 'voice.json').write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')

    write_voice(base_id, {'label': 'Minh', 'language': 'vi', 'text': 'Xin chào mọi người.', 'description': 'Nam trầm'})
    for idx, emotion in enumerate(('neutral', 'angry', 'sad', 'happy'), 1):
        write_voice(f'{idx}' * 32, {
            'label': f'Minh ({emotion})',
            'language': 'vi',
            'text': f'Câu {emotion}',
            'base_voice_id': base_id,
            'emotion': emotion,
        })

    window._voice_cache_path.unlink(missing_ok=True)
    window.machine.setValue('tts/engine', 'omnivoice')
    window._voices_cache.clear()
    window._catalog_state.clear()
    calls.clear()

    window._refresh_cast()
    assert calls == []
    assert [v.id for v in window._voices_cache['vi'] if not v.base_voice_id] == [base_id]
    assert window.voice_picker.findData(base_id) > 0
    window.voice_picker.setCurrentIndex(window.voice_picker.findData(base_id))
    assert '4 mẫu cảm xúc' in window.catalog_status.text()

    project.set_voice('vi', 'narrator', 'omnivoice:saved', base_id, True)
    window._refresh_cast()
    for emotion in ('neutral', 'angry', 'sad', 'happy'):
        assert f'{emotion}: Minh ({emotion}) [{emotion}]' in window.omni_voice_description.text()

    dialog = settings_ui.SettingsDialog(
        window.project, window.machine, window,
        log_root=project.root, omni_voice_dir=omni_dir,
    )
    try:
        matches = dialog.section_nav.findItems('Giọng đọc offline', Qt.MatchFlag.MatchExactly)
        dialog.section_nav.setCurrentItem(matches[0])
        assert _checked(dialog) == {base_id}
        assert calls == []
    finally:
        dialog.reject()
        dialog.deleteLater()


def test_merged_tts_section_check_button_refreshes_catalog(catalog_ui, monkeypatch):
    _, window, project, catalogs, calls, opened, warnings = catalog_ui
    infos: list[str] = []
    monkeypatch.setattr(settings_ui, '_info', lambda _parent, message: infos.append(message))
    dialog = settings_ui.SettingsDialog(
        window.project, window.machine, window,
        log_root=project.root, omni_voice_dir=window._omni_voice_dir(),
        voice_cache_path=window._voice_cache_path,
    )
    try:
        assert [dialog.section_nav.item(i).text() for i in range(dialog.section_nav.count())] == [
            'Kết nối AI', 'Giọng đọc offline', 'Ngôn ngữ', 'Chi phí',
        ]
        assert dialog.whitelist_engine is dialog.engine
        assert dialog.tts_btn.text() == 'Kiểm tra bộ đọc'
        dialog.section_nav.setCurrentRow(1)
        assert ('vieneu', 'vi') not in dialog._voice_catalogs

        dialog.tts_btn.click()
        assert not warnings
        assert infos and 'Bộ đọc hoạt động tốt' in infos[0]
        assert len(opened) == 1
        assert [v.id for v in dialog._voice_catalogs[('vieneu', 'vi')]] == ['v-a', 'v-b']
        assert _checked(dialog) == {'v-a', 'v-b'}
        assert window._voice_cache_path.is_file()
    finally:
        dialog.reject()
        dialog.deleteLater()
