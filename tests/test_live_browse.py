import sqlite3
import threading
import time
from contextlib import closing

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from story_audiobook import app as ui
from story_audiobook.importers import DraftChapter
from story_audiobook.store import AnalysisSpan, Project
from test_goal_ui import _isolated_window


def test_browse_committed_analysis_while_worker_is_writing(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    first_text = 'The lights went out.'
    second_opening = 'The door opened.'
    second_text = second_opening + ' A voice called.'
    project = Project(tmp_path / 'book', create=True)
    project.edit_chapters([DraftChapter('One', first_text), DraftChapter('Two', second_text)])
    writer = project.db
    ready = threading.Event()
    release = threading.Event()
    completed = []
    warnings = []
    requests = []

    def unexpected_request(*args, **kwargs):
        requests.append((args, kwargs))
        raise AssertionError('Chapter navigation must not send a chat request')

    monkeypatch.setattr(ui.ChatClient, 'complete', unexpected_request)
    monkeypatch.setattr(ui, '_warn', lambda _, text: warnings.append(text))
    monkeypatch.setattr(ui, '_ask', lambda *_: False)

    def write_analysis(_progress):
        with writer:
            project.apply_analysis(1, 0, len(first_text), [AnalysisSpan(0, len(first_text), 'narrator', '')], [], {})
            project.apply_analysis(2, 0, len(second_opening),
                                   [AnalysisSpan(0, len(second_opening), 'narrator', '')], [], {})
            writer.executemany('INSERT INTO chapter_runs VALUES (?, ?, ?, ?)',
                               [(1, 'analyze', '', 'done'), (2, 'analyze', '', 'running')])
        try:
            project.apply_analysis(2, len(second_opening), len(second_text),
                                   [AnalysisSpan(len(second_opening), len(second_text), 'narrator', '')], [], {})
            writer.execute("UPDATE chapter_runs SET state='done' WHERE chapter=2")
            ready.set()
            assert release.wait(6), 'Test did not release the open transaction'
        finally:
            writer.rollback()

    def wait_until(predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(.01)
        return predicate()

    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    chapters = window.chapters_list
    spans = window.spans_table
    try:
        assert chapters.currentRow() == 0
        assert spans.rowCount() == 0
        window._start_worker(write_analysis, completed.append)
        assert ready.wait(3), 'Worker did not reach the uncommitted write'

        with closing(sqlite3.connect(project.root / 'project.db')) as observer:
            before_version = observer.execute('PRAGMA data_version').fetchone()
            before_changes = writer.total_changes
            assert wait_until(lambda: spans.rowCount() == 1 and project.status(1, 'analyze', '') == 'done')
            assert chapters.currentRow() == 0
            assert spans.item(0, 1).text() == first_text
            assert window.source_edit.isVisible() and not spans.isVisible()
            QTest.mouseClick(window.segments_btn, Qt.MouseButton.LeftButton)
            assert spans.isVisible() and window.source_edit.isVisible()
            assert chapters.isEnabled()

            QTest.mouseClick(chapters.viewport(), Qt.MouseButton.LeftButton,
                             pos=chapters.visualItemRect(chapters.item(1)).center())
            assert chapters.currentRow() == 1
            assert window.source_edit.toPlainText() == second_text
            assert spans.rowCount() == 1
            assert spans.item(0, 1).text() == second_opening
            assert window.translation_input.isReadOnly()
            assert not window.save_role_btn.isEnabled()
            assert not window.save_tr_btn.isEnabled()

            QTest.mouseClick(chapters.viewport(), Qt.MouseButton.LeftButton,
                             pos=chapters.visualItemRect(chapters.item(0)).center())
            assert chapters.currentRow() == 0
            assert window.source_edit.toPlainText() == first_text
            assert spans.rowCount() == 1
            assert spans.item(0, 1).text() == first_text
            assert window._busy() and writer.in_transaction
            assert writer.total_changes == before_changes
            assert observer.execute('PRAGMA data_version').fetchone() == before_version
            QTest.mouseClick(window.segments_btn, Qt.MouseButton.LeftButton)
            assert not spans.isVisible() and window.source_edit.isVisible()
            assert requests == []
    finally:
        release.set()
        assert wait_until(lambda: not window._busy()), 'Worker did not stop after release'
        window.close()
    assert completed == [None]
    assert warnings == []


def test_reopened_project_switches_visible_chapters_with_linear_layout_work(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    lines = [('The room was quiet.\n', 24), ('Someone opened a window slowly.\n', 32)]
    root = tmp_path / 'library' / 'book'
    with Project(root, create=True) as project:
        project.edit_chapters([DraftChapter(f'Chapter {i}', line * count)
                               for i, (line, count) in enumerate(lines, 1)])
        with project.db:
            for chapter, (line, _) in zip(project.chapters(), lines):
                project.apply_analysis(chapter.id, 0, len(chapter.text), [
                    AnalysisSpan(start, start + len(line), 'narrator', '')
                    for start in range(0, len(chapter.text), len(line))
                ], [], {})

    window = _isolated_window(tmp_path, monkeypatch)
    try:
        window._open_project(False, folder=str(root))
        window.show()
        window.segments_btn.setChecked(True)
        qt.processEvents()
        table = window.spans_table
        delegate = table.itemDelegate()
        size_hint = delegate.sizeHint
        measurements = []

        def measured_size_hint(option, index):
            measurements.append(index.row())
            return size_hint(option, index)

        monkeypatch.setattr(delegate, 'sizeHint', measured_size_hint)
        for row in (1, 0):
            measurements.clear()
            chapters = window.chapters_list
            QTest.mouseClick(chapters.viewport(), Qt.MouseButton.LeftButton,
                             pos=chapters.visualItemRect(chapters.item(row)).center())
            qt.processEvents()
            line, count = lines[row]
            assert chapters.currentRow() == row
            assert window.source_edit.toPlainText() == line * count
            assert table.isVisible() and table.rowCount() == count
            assert table.item(count - 1, 1).text() == line.strip()
            assert len(measurements) <= count * 10, 'Per-cell column sizing stalls chapter navigation'
    finally:
        window.close()


def test_busy_disables_sidebar_buttons_guards_set_project_and_reads_via_reader(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    project = Project(tmp_path / 'book', create=True)
    project.edit_chapters([DraftChapter('One', 'Hello world.')])
    project.set_setting('quick_import_state', 'ready')
    project.set_setting('conversion_mode', 'quick')
    started = threading.Event()
    release = threading.Event()
    completed = []

    def hold_worker(_progress):
        started.set()
        assert release.wait(5)

    window = _isolated_window(tmp_path, monkeypatch)
    window._set_project(project)
    window.show()
    try:
        window._start_worker(hold_worker, completed.append)
        assert started.wait(3)
        assert window._busy() and window._reader is not None
        assert not window.library_btn.isEnabled()
        assert not window.sidebar_settings.isEnabled()
        assert not window.address_btn.isEnabled()

        def forbid_writer(*_args, **_kwargs):
            raise AssertionError('UI read accessed self.project directly while busy')

        with monkeypatch.context() as m:
            m.setattr(project, 'setting', forbid_writer)
            window._set_project(None)
            assert window.project is project
            assert window._quick_mode() is True
            window._phase_view = None
            window._update_controls()
            window._update_header()
            window._update_readiness()
    finally:
        release.set()
        deadline = time.monotonic() + 3
        while window._busy() and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(0.01)
        window.close()
    assert completed == [None]
