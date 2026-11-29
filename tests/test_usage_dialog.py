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
        window.usage_received.emit('reconcile', 10, None)
        window.usage_received.emit('script', 60, 30)
        qt.processEvents()
        assert [report.table.item(row, 0).text() for row in range(3)] == [
            'Chưa phân loại (bản cũ)', 'Dịch và phân đoạn', 'Đối chiếu nhân vật']
        assert report.table.item(1, 4).text() == '90'
        assert report.table.item(2, 5).text() == '1'
        assert '7.100' in window.stats_action.toolTip()
    finally:
        window.close()
