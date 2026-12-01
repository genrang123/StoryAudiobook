from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QPlainTextEdit, QPushButton

from story_audiobook import app as ui
from story_audiobook.quick_project import open_epub
from story_audiobook.store import AnalysisSpan, Project
from test_goal_ui import _append_epub, _build_epub, _isolated_window, _pick_project, _qt, _wait_until


def test_create_project_then_append_two_volumes(tmp_path, monkeypatch):
    qt = _qt()
    root = tmp_path / "series"
    first = _build_epub(tmp_path / "first.epub", ["en"], [("Opening", "First volume text.")])
    second = _build_epub(tmp_path / "second.epub", ["en"], [("Opening", "Second volume text.")])
    warnings = []
    monkeypatch.setattr(ui, "_warn", lambda _, message: warnings.append(message))
    window = _isolated_window(tmp_path, monkeypatch)
    window.show()
    try:
        assert window.project is None
        assert window.new_btn.isVisible()
        assert not window.chapters_list.isVisible() and not window.append_epub_btn.isVisible()
        assert not any(b.isVisible() and "EPUB" in b.text() for b in window.findChildren(QPushButton))
        project = _pick_project(window, monkeypatch, root, create=True)
        root = project.root
        assert project.chapters() == [] and project.volumes() == []

        _append_epub(window, monkeypatch, first)
        _wait_until(qt, window, lambda: window.chapters_list.count() == 1)
        assert [c.volume_id for c in project.chapters()] == [1]
        assert "First volume text." in window.source_edit.toPlainText()
        assert project.setting("source_language") == "en" and project.setting("target_language") == "vi"
        assert window.restart_btn.isVisible()
        text = project.chapters()[0].text
        with project.db:
            project.apply_analysis(1, 0, len(text), [AnalysisSpan(0, len(text), "narrator", "")], [], {})
        project.set_translation(project.spans(1)[0].id, "vi", "Bản dịch đã sửa tay.")
        audio = project.audio_path(1, "vi")
        audio.parent.mkdir(parents=True, exist_ok=True)
        audio.write_bytes(b"saved MP3")

        add = window.append_epub_action
        _append_epub(window, monkeypatch, second)
        assert not add.isEnabled() and not window.recap_action.isEnabled()
        _wait_until(qt, window, lambda: window.volume_combo.count() == 2)

        chapters = window.chapters_list
        assert window.volume_combo.currentData() == 2 and chapters.count() == 1
        assert 'Opening' in chapters.currentItem().text()
        assert "Second volume text." in window.source_edit.toPlainText()
        assert window.restart_btn.isVisible()
        assert window.project.root == root
        assert (root / "source" / "original.epub").read_bytes() == first.read_bytes()
        assert audio.read_bytes() == b"saved MP3"
        assert window.project.spans(1, "vi")[0].translation == "Bản dịch đã sửa tay."
        assert not warnings

        saved_scope = project.setting('quick_run_volume')
        window.volume_combo.setCurrentIndex(0)
        assert "First volume text." in window.source_edit.toPlainText()
        assert window.volume_combo.currentData() == 1 and chapters.count() == 1
        window.volume_combo.setCurrentIndex(1)
        assert "Second volume text." in window.source_edit.toPlainText()
        assert not window._busy() and project.setting('quick_run_volume') == saved_scope

        recap = []

        def read_recap():
            dialog = QApplication.activeModalWidget()
            if isinstance(dialog, QDialog):
                view = dialog.findChild(QPlainTextEdit)
                if view is not None:
                    recap.append((dialog.windowTitle(), view.isReadOnly(), view.toPlainText()))
                dialog.reject()

        QTimer.singleShot(0, read_recap)
        window.recap_action.trigger()
        assert len(recap) == 1 and "tập 2" in recap[0][0]
        assert recap[0][1] and "Chưa có tóm tắt" in recap[0][2]

        assert (root / "source" / "volume-0002.epub").read_bytes() == second.read_bytes()
        asked = []
        monkeypatch.setattr(ui, '_ask', lambda _, message: asked.append(message) or False)
        window.delete_volume_action.trigger()
        assert 'Tập 2: second' in asked[-1] and '1 chương' in asked[-1]
        assert len(project.volumes()) == 2
        monkeypatch.setattr(ui, '_ask', lambda *_: True)
        window.delete_volume_action.trigger()
        assert [(c.id, c.volume_id) for c in project.chapters()] == [(1, 1)]
        assert 'First volume text.' in window.source_edit.toPlainText()
        assert project.spans(1, 'vi')[0].translation == 'Bản dịch đã sửa tay.'
        assert audio.read_bytes() == b'saved MP3'
        assert second.is_file() and not (root / 'source' / 'volume-0002.epub').exists()
        window.delete_volume_action.trigger()
        assert window.project is project and not project.volumes()
        assert not window.resume_btn.isVisible()
        _append_epub(window, monkeypatch, second)
        _wait_until(qt, window, lambda: window.chapters_list.count() == 1)
        assert 'Second volume text.' in window.source_edit.toPlainText() and not warnings
    finally:
        window.close()


def test_open_legacy_project_from_library_list_then_append(tmp_path, monkeypatch):
    qt = _qt()
    first = _build_epub(tmp_path / "old.epub", ["en"], [("One", "Legacy volume.")])
    second = _build_epub(tmp_path / "next.epub", ["en"], [("Two", "Next volume.")])
    with open_epub(first, tmp_path / "library") as legacy:
        root = legacy.root
    first.unlink()

    window = _isolated_window(tmp_path, monkeypatch)
    window.show()
    monkeypatch.setattr(ui, '_info', lambda *_: None)
    warnings = []
    monkeypatch.setattr(ui, '_warn', lambda _, message: warnings.append(message))
    try:
        monkeypatch.setattr(ui.QInputDialog, 'getText', lambda *_, **kw: ('Bộ truyện cũ', True))
        monkeypatch.setattr(ui.QInputDialog, 'getItem', lambda *_: (str(root), True))
        monkeypatch.setattr(ui, '_ask', lambda *_: True)
        assert window.recent_list.count() == 1
        window.recent_list.itemActivated.emit(window.recent_list.item(0))
        _wait_until(qt, window, lambda: window.project is not None or warnings)
        assert not warnings
        project = window.project
        assert project.root != root and (root / 'project.db').is_file()
        assert window.recent_list.count() == 1 and window.recent_list.item(0).text() == 'Bộ truyện cũ'
        assert window.restart_btn.isVisible()
        assert "Legacy volume." in window.source_edit.toPlainText()
        _append_epub(window, monkeypatch, second)
        _wait_until(qt, window, lambda: window.volume_combo.count() == 2)
        assert window.project is project
        assert [c.volume_id for c in project.chapters()] == [1, 2]
        assert window.restart_btn.isVisible()
    finally:
        window.close()


def test_cancelled_pickers_and_unscoped_import_do_not_change_projects(tmp_path, monkeypatch):
    qt = _qt()
    epub = _build_epub(tmp_path / "book.epub", ["en"], [("One", "Scoped text.")])
    window = _isolated_window(tmp_path, monkeypatch)
    window.show()
    monkeypatch.setattr(ui, "_warn", lambda *_: None)
    monkeypatch.setattr(ui.QInputDialog, 'getText', lambda *_: ('', False))
    try:
        window.new_btn.click()
        window.import_epub(epub)
        _wait_until(qt, window, lambda: not window._busy())
        assert window.project is None and not list(tmp_path.rglob("project.db"))

        project = _pick_project(window, monkeypatch, tmp_path / "chosen", create=True)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: ("", ""))
        window.append_epub_btn.click()
        assert not window._busy() and project.volumes() == []
        _append_epub(window, monkeypatch, epub)
        _wait_until(qt, window, lambda: window.chapters_list.count() == 1)

        assert window.project.root == project.root
        assert "Scoped text." in window.source_edit.toPlainText()
        assert list(tmp_path.rglob("project.db")) == [project.root / "project.db"]

        endpoint = "http://127.0.0.1:8080/v1"
        project.allow_endpoint(endpoint)
        monkeypatch.setattr(ui.QInputDialog, 'getText', lambda *_: ('other', True))
        window.new_btn.click()
        other = window.project.root
        monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: 1 / 0)
        window.switch_menu.actions()[0].trigger()
        assert window.project.root == project.root and window.project.has_consent(endpoint)
        window.switch_menu.actions()[0].trigger()
        assert window.project.root == other and window.chapters_list.count() == 0
        assert not window.project.has_consent(endpoint)
        _append_epub(window, monkeypatch, epub)
        _wait_until(qt, window, lambda: window.chapters_list.count() == 1)
        assert window.project.root == other and [v.id for v in window.project.volumes()] == [1]
        with Project(project.root) as previous:
            assert previous.has_consent(endpoint) and [v.id for v in previous.volumes()] == [1]
    finally:
        window.close()


def test_reopen_recent_project_without_picker_after_restart(tmp_path, monkeypatch):
    _qt()
    roots = []
    for name in ['Truyện A', 'Truyện B']:
        window = _isolated_window(tmp_path, monkeypatch)
        try:
            roots.append(_pick_project(window, monkeypatch, tmp_path / name, create=True).root)
        finally:
            window.close()

    def no_picker(*_):
        raise AssertionError('Recent project should open directly')

    monkeypatch.setattr(QFileDialog, 'getExistingDirectory', no_picker)
    roots[1].rename(tmp_path / 'moved')
    window = _isolated_window(tmp_path, monkeypatch)
    window.show()
    try:
        recent = window.recent_list
        assert recent.isVisible() and window.project is None
        assert [recent.item(i).toolTip() for i in range(recent.count())] == [str(roots[0])]
        assert [action.toolTip() for action in window.switch_menu.actions()] == [str(roots[0])]
        recent.itemActivated.emit(recent.item(0))
        assert window.project.root == roots[0]
        monkeypatch.setattr(ui.QInputDialog, 'getText', lambda *_, **kw: ('Tên mới / phần II', True))
        window._rename_project()
        assert window.project.root == roots[0] and window.recent_list.item(0).text() == 'Tên mới / phần II'
        assert recent.count() == 1
    finally:
        window.close()


def test_permanent_delete_requires_confirmation_and_removes_only_selected_project(tmp_path, monkeypatch):
    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    root = tmp_path / 'Bộ truyện'
    warnings = []
    monkeypatch.setattr(ui, '_warn', lambda _, message: warnings.append(message))
    external = tmp_path / 'book.epub'
    external.write_bytes(b'original')
    try:
        name = root.name
        root = _pick_project(window, monkeypatch, root, create=True).root
        audio = root / 'audio' / 'chapter.mp3'
        audio.parent.mkdir()
        audio.write_bytes(b'audio')
        delete = next(a for a in window.project_menu.actions() if a.text() == 'Xóa dự án đang mở…')
        for response in [(name, False), ('wrong', True)]:
            monkeypatch.setattr(ui.QInputDialog, 'getText', lambda *_, result=response: result)
            delete.trigger()
            assert window.project.root == root and audio.is_file()
        monkeypatch.setattr(ui.QInputDialog, 'getText', lambda *_: (name, True))
        delete.trigger()
        assert window.project is None and not root.exists() and window.recent_list.count() == 0
        assert external.read_bytes() == b'original'
        root = _pick_project(window, monkeypatch, tmp_path / name, create=True).root
    finally:
        window.close()
    window = _isolated_window(tmp_path, monkeypatch)
    window.show()
    try:
        window.recent_list.setCurrentRow(0)
        with Project(root):
            window.delete_recent_action.trigger()
            assert 'cửa sổ khác' in warnings[-1] and (root / 'project.db').is_file()
        window.delete_recent_action.trigger()
        assert not root.exists() and not window.library_menu_btn.isVisible()
        assert external.is_file()
    finally:
        window.close()


def test_listen_selects_a_recording_in_the_current_volume(tmp_path, monkeypatch):
    _qt()
    window = _isolated_window(tmp_path, monkeypatch)
    project = Project(tmp_path / 'series', create=True)
    for name in ('Tập đầu', 'Tập sau'):
        epub = _build_epub(tmp_path / f'{name}.epub', ['en'], [(name, name)])
        project.append_volume(epub, ui.load_epub(epub)[0])
    for chapter, version in zip(project.chapters(), ('vi', 'original'), strict=True):
        recording = project.audio_path(chapter.id, version)
        recording.parent.mkdir(parents=True, exist_ok=True)
        recording.write_bytes(b'MP3 fixture')
    player = []
    monkeypatch.setattr(ui.QDesktopServices, 'openUrl', lambda url: player.append(url.toLocalFile()) or True)
    try:
        window._set_project(project)
        window.show()
        window.volume_combo.setCurrentIndex(1)
        assert window.listen_btn.isVisible() and not window.append_epub_btn.isVisible()
        window.listen_btn.click()
        assert window.tabs.currentWidget() is window.export_tab
        assert window.export_ver.currentData() == 'original'
        assert player == [recording.as_posix()]
    finally:
        window.close()
