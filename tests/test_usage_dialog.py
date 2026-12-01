import sqlite3
from contextlib import closing

from PySide6.QtWidgets import QApplication

from test_goal_ui import _isolated_window


def test_report_ranks_live_usage_alongside_legacy(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    library = tmp_path / 'library'
    library.mkdir()
    with closing(sqlite3.connect(library / 'token-usage.db')) as db, db:
        db.execute('CREATE TABLE totals(id INTEGER PRIMARY KEY, input INTEGER, output INTEGER, missing INTEGER)')
        db.execute('INSERT INTO totals VALUES (1, 5000, 2000, 0)')
    window = _isolated_window(tmp_path, monkeypatch)
    window.show()
    try:
        window.stats_action.trigger()
        report = window._usage_dialog
        assert report.isVisible() and not report.isModal()
        assert report.table.item(0, 0).text() == 'Chưa phân loại (bản cũ)'
        assert report.table.item(0, 4).text() == '7.000'
        assert not report.status.isVisible()
        context = {'request_id': 'a' * 32, 'chapter': 2, 'unit': 0}
        window.usage_received.emit('reconcile', 10, None, context)
        window.usage_received.emit('prescan', 60, 30, {**context, 'request_id': 'b' * 32})
        qt.processEvents()
        assert [report.table.item(row, 0).text() for row in range(3)] == [
            'Chưa phân loại (bản cũ)', 'Pre-scan toàn tập', 'Đối chiếu nhân vật']
        assert report.table.item(1, 4).text() == '90'
        assert report.table.item(2, 5).text() == '1'
        assert '7.100' in window.stats_action.toolTip()
        with closing(sqlite3.connect(library / 'token-usage.db')) as db:
            assert db.execute('SELECT kind,request_id,chapter,unit FROM attempts ORDER BY rowid').fetchall() == [
                ('reconcile', 'a' * 32, 2, 0), ('prescan', 'b' * 32, 2, 0)]
    finally:
        window.close()


def test_request_view_ranks_attempts_and_shows_timing_without_double_counting(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    window = _isolated_window(tmp_path, monkeypatch)
    window.show()
    try:
        window.stats_action.trigger()
        report = window._usage_dialog
        window.usage_received.emit('script', 100, 500, {
            'request_id': 'a' * 32, 'chapter': 7, 'unit': 0, 'model': 'slow-model',
            'host': 'localhost', 'operation': 'generate', 'reasoning_tokens': 80,
            'cached_tokens': 30, 'timings': {'connect': 100.0, 'first_token': 1500.0, 'total': 6500.0},
        })
        window.usage_received.emit('script', 30, 20, {
            'request_id': 'b' * 32, 'chapter': 7, 'unit': 0, 'model': 'repair-model',
            'operation': 'field_repair', 'timings': {'total': 350.0},
        })
        window.usage_received.emit('script', None, 10, {'request_id': 'c' * 32, 'chapter': 8})
        qt.processEvents()
        report.tabs.setCurrentIndex(1)
        assert report.requests.rowCount() == 3
        assert report.requests.item(0, 7).text() == '600'
        assert report.requests.item(0, 8).text() == '6.500'
        assert report.requests.item(1, 3).text() == 'Sửa trường / ID'
        assert report.requests.item(2, 5).text() == '—'
        assert report.requests.item(2, 7).text() == '10 + ?'
        report.requests.selectRow(0)
        assert 'Token suy luận: 80' in report.details.text()
        assert 'Token đầu vào cache: 30' in report.details.text()
        assert 'Kết nối / TLS: 0.100s' in report.details.text()
        assert 'Token đầu từ lúc bắt đầu: 1.500s' in report.details.text()
        report.filter_edit.setText('repair-model')
        assert report.requests.isRowHidden(0) and not report.requests.isRowHidden(1)
        report.filter_edit.setText('does-not-exist')
        assert report.status.isVisible() and 'khớp' in report.status.text()
        report.filter_edit.clear()
        assert report.table.item(0, 4).text() == '660'
    finally:
        window.close()
