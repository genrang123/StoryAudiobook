from __future__ import annotations

import wave
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer, Qt, QUrl
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

from story_audiobook.audio_player import AudioPlayer


@pytest.fixture(scope="module")
def audio_qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def transport(audio_qt):
    widget = AudioPlayer()
    widget.audio_output.setMuted(True)
    widget.show()
    yield widget
    widget.clear()
    widget.close()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture
def wav_path(tmp_path: Path) -> Path:
    path = tmp_path / "chapter.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0\0" * 8000 * 12)
    return path


def _until(predicate):
    if predicate():
        return
    loop = QEventLoop()
    poll = QTimer()
    deadline = QTimer()
    deadline.setSingleShot(True)
    def observe():
        if predicate():
            loop.quit()
    poll.timeout.connect(observe)
    deadline.timeout.connect(loop.quit)
    poll.start(10)
    deadline.start(3000)
    loop.exec()
    poll.stop()
    deadline.stop()
    assert predicate(), 'Qt media state did not settle within three seconds'


def _load(transport: AudioPlayer, path: Path) -> None:
    transport.play(path, "Chương một")
    _until(lambda: transport.player.duration() == 12000 and transport.player.isSeekable())
    transport.player.pause()
    _until(lambda: transport.player.playbackState() == QMediaPlayer.PlaybackState.PausedState)


def test_wav_source_duration_seek_rate_and_stop(transport, wav_path):
    _load(transport, wav_path)
    assert transport.player.source() == QUrl.fromLocalFile(str(wav_path.resolve()))
    assert transport.title_label.text() == "Chương một"
    assert transport.seek_slider.maximum() == 12000
    assert transport.seek_slider.isEnabled()
    assert transport.time_label.text().endswith(" / 00:12")

    transport.seek_slider.setValue(3500)
    _until(lambda: transport.player.position() == 3500)
    assert transport.time_label.text() == "00:03 / 00:12"
    transport.rate_combo.setCurrentIndex(3)
    assert transport.player.playbackRate() == 1.5

    transport.stop()
    assert transport.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState
    assert transport.player.position() == 0
    assert Path(transport.player.source().toLocalFile()) == wav_path.resolve()


def test_same_file_resumes_and_clear_releases_source(transport, wav_path):
    _load(transport, wav_path)
    transport.seek_slider.setValue(4500)
    source_changes = QSignalSpy(transport.player.sourceChanged)
    transport.play(wav_path, "Nghe tiếp")
    assert source_changes.count() == 0
    assert transport.player.position() >= 4500
    _until(lambda: transport.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)
    transport.toggle()
    assert transport.player.playbackState() == QMediaPlayer.PlaybackState.PausedState
    transport.toggle()
    assert transport.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    transport.clear()
    _until(lambda: transport.player.mediaStatus() == QMediaPlayer.MediaStatus.NoMedia)
    assert transport.player.source().isEmpty()
    assert transport.player.position() == 0
    assert not transport.play_button.isEnabled()
    assert not transport.seek_slider.isEnabled()
    assert transport.time_label.text() == "00:00 / 00:00"
    wav_path.unlink()
    assert not wav_path.exists()


def test_missing_file_shows_failure_and_releases_previous_audio(transport, wav_path):
    _load(transport, wav_path)
    missing = wav_path.with_name("missing.wav")
    transport.play(missing, "Âm thanh bị mất")
    QCoreApplication.processEvents()
    assert transport.error_label.isVisible()
    assert missing.name in transport.error_label.text()
    assert "tạo lại" in transport.error_label.text()
    assert transport.player.source().isEmpty()
    assert not transport.play_button.isEnabled()
    transport.toggle()
    assert transport.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState

    _load(transport, wav_path)
    assert transport.error_label.isHidden()
    assert transport.play_button.isEnabled()


def test_backend_failure_is_visible_and_recoverable(transport, wav_path):
    invalid = wav_path.with_name("broken.mp3")
    invalid.write_bytes(b"This is not an MP3 file")
    transport.play(invalid)
    _until(lambda: not transport.error_label.isHidden())
    assert "Không phát được" in transport.error_label.text()
    assert not transport.play_button.isEnabled()
    _load(transport, wav_path)
    assert transport.error_label.isHidden()
    assert transport.play_button.isEnabled()


def test_space_toggles_only_inside_transport(audio_qt, wav_path):
    window = QWidget()
    layout = QVBoxLayout(window)
    editor = QLineEdit(window)
    player = AudioPlayer(window)
    player.audio_output.setMuted(True)
    layout.addWidget(editor)
    layout.addWidget(player)
    window.show()
    window.activateWindow()
    try:
        _load(player, wav_path)
        editor.setFocus()
        QCoreApplication.processEvents()
        QTest.keyClicks(editor, "hello world")
        assert editor.text() == "hello world"
        assert player.player.playbackState() == QMediaPlayer.PlaybackState.PausedState

        player.seek_slider.setFocus()
        QCoreApplication.processEvents()
        QTest.keyClick(player.seek_slider, Qt.Key.Key_Space)
        _until(lambda: player.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)
        QTest.keyClick(player.seek_slider, Qt.Key.Key_Space)
        assert player.player.playbackState() == QMediaPlayer.PlaybackState.PausedState
    finally:
        player.shutdown()
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_completed_audio_restarts_without_reloading(transport, wav_path):
    _load(transport, wav_path)
    transport.player.setPosition(transport.player.duration() - 100)
    transport.toggle()
    _until(lambda: transport.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia)
    source_changes = QSignalSpy(transport.player.sourceChanged)
    transport.play(wav_path)
    assert source_changes.count() == 0
    assert transport.player.position() < 1000
    assert transport.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState


def test_media_error_releases_source_and_reloads_regenerated_file(transport, wav_path):
    target = wav_path.with_name("regen.mp3")
    target.write_bytes(b"This is not an MP3 file")
    transport.play(target)
    _until(lambda: not transport.error_label.isHidden())
    assert transport.player.source().isEmpty()
    target.write_bytes(wav_path.read_bytes())
    _load(transport, target)
    assert transport.error_label.isHidden()
    assert transport.play_button.isEnabled()


def test_overwritten_file_reloads_when_signature_changes(transport, wav_path):
    _load(transport, wav_path)
    with wave.open(str(wav_path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0\0" * 8000 * 6)
    transport.play(wav_path, "Đã cập nhật")
    _until(lambda: transport.player.duration() == 6000)
    assert transport.title_label.text() == "Đã cập nhật"
