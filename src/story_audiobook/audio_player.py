"""Persistent in-app transport for chapter audio and short voice previews."""

from __future__ import annotations

from pathlib import Path
from time import monotonic

from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaMetaData, QMediaPlayer
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from .design import apply_design


def _time(milliseconds: int) -> str:
    seconds = milliseconds // 1000
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class AudioPlayer(QWidget):
    """Own one media source so previews and chapters never overlap."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_design()
        self.setObjectName("audioTransport")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAccessibleName("Trình phát sách nói")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self._duration = 0
        self._source_sig: tuple[int, int] | None = None
        self._closed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 12)
        layout.setSpacing(8)
        title_row = QHBoxLayout()
        self.title_label = QLabel("Chọn âm thanh để nghe", self)
        self.title_label.setObjectName("audioTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setWordWrap(True)
        self.title_label.setAccessibleName("Âm thanh đang chọn")
        title_row.addWidget(self.title_label, 1)
        rate_label = QLabel("Tốc độ", self)
        self.rate_combo = QComboBox(self)
        self.rate_combo.setAccessibleName("Tốc độ phát")
        rate_label.setBuddy(self.rate_combo)
        for rate in (0.75, 1.0, 1.25, 1.5, 2.0):
            self.rate_combo.addItem(f"{rate:g}×", rate)
        self.rate_combo.setCurrentIndex(1)
        title_row.addWidget(rate_label)
        title_row.addWidget(self.rate_combo)
        layout.addLayout(title_row)

        controls = QHBoxLayout()
        controls.setSpacing(12)
        self.play_button = QPushButton("Phát", self)
        self.play_button.setAutoDefault(False)
        self.play_button.setAccessibleName("Phát âm thanh")
        self.play_button.setToolTip("Phát hoặc tạm dừng. Phím cách khi đang ở trình phát.")
        self.play_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        self.play_button.setEnabled(False)
        controls.addWidget(self.play_button)
        self.seek_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.seek_slider.setAccessibleName("Vị trí phát")
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setSingleStep(1000)
        self.seek_slider.setPageStep(10000)
        self.seek_slider.setEnabled(False)
        controls.addWidget(self.seek_slider, 1)
        self.time_label = QLabel("00:00 / 00:00", self)
        self.time_label.setObjectName("audioTime")
        self.time_label.setAccessibleName("Thời gian đã phát và tổng thời lượng")
        controls.addWidget(self.time_label)
        layout.addLayout(controls)

        self.error_label = QLabel(self)
        self.error_label.setObjectName("designStatusError")
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setWordWrap(True)
        self.error_label.setAccessibleName("Lỗi phát âm thanh")
        self.error_label.hide()
        layout.addWidget(self.error_label)

        self.play_button.clicked.connect(self.toggle)
        self.seek_slider.valueChanged.connect(self._seek)
        self.seek_slider.sliderReleased.connect(lambda: self._seek(self.seek_slider.value()))
        self.rate_combo.currentIndexChanged.connect(self._rate_changed)
        self.player.positionChanged.connect(self._position_changed)
        self.player.durationChanged.connect(self._duration_changed)
        self.player.metaDataChanged.connect(self._metadata_changed)
        self.player.seekableChanged.connect(self.seek_slider.setEnabled)
        self.player.playbackStateChanged.connect(self._state_changed)
        self.player.errorOccurred.connect(self._media_error)

        self._space_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self._space_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._space_shortcut.setAutoRepeat(False)
        self._space_shortcut.activated.connect(self.toggle)

    def play(self, path: Path, label: str = "") -> None:
        """Play a new source, or resume the current source without losing its position."""
        path = path.resolve()
        if not path.is_file():
            self.clear()
            self.title_label.setText(label or path.name)
            self.error_label.setText(
                f"Không tìm thấy tệp âm thanh: {path.name}. Hãy tạo lại âm thanh hoặc chọn tệp khác."
            )
            self.error_label.show()
            return
        self.error_label.clear()
        self.error_label.hide()
        self.title_label.setText(label or path.name)
        self.title_label.setToolTip(str(path))
        stat_result = path.stat()
        sig = (stat_result.st_mtime_ns, stat_result.st_size)
        source = QUrl.fromLocalFile(str(path))
        if self.player.source() != source or self._source_sig != sig:
            self.player.stop()
            if self.player.source() == source:
                self.player.setSource(QUrl())
            self._source_sig = sig
            self._duration_changed(0)
            self._position_changed(0)
            self.seek_slider.setEnabled(False)
            self.player.setSource(source)
        elif (
            self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia
            or (self._duration > 0 and self.player.position() >= self._duration)
        ):
            self.player.setPosition(0)
        self.play_button.setEnabled(True)
        self.player.play()

    def stop(self) -> None:
        """Stop playback while retaining the selected source."""
        self.player.stop()

    def toggle(self) -> None:
        """Toggle the selected audio, including when invoked by the parent window."""
        if self.player.source().isEmpty() or not self.error_label.isHidden():
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            if self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia:
                self.player.setPosition(0)
            self.player.play()

    def clear(self) -> None:
        """Release the media file before changing or deleting a project."""
        self._source_sig = None
        self.player.stop()
        self.player.setSource(QUrl())
        self._duration_changed(0)
        self._position_changed(0)
        self.title_label.setText("Chọn âm thanh để nghe")
        self.title_label.setToolTip("")
        self.play_button.setEnabled(False)
        self.seek_slider.setEnabled(False)
        self.error_label.clear()
        self.error_label.hide()

    def shutdown(self) -> None:
        """Detach media and audio output cleanly before widget destruction."""
        if self._closed:
            return
        self._closed = True
        with QSignalBlocker(self.player):
            self.clear()
            deadline = monotonic() + 0.5
            while monotonic() < deadline and (
                self.player.mediaStatus() != QMediaPlayer.MediaStatus.NoMedia
                or self.player.playbackState() != QMediaPlayer.PlaybackState.StoppedState
            ):
                QCoreApplication.processEvents()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.shutdown()
        super().closeEvent(event)

    def _position_changed(self, position: int) -> None:
        if not self.seek_slider.isSliderDown():
            with QSignalBlocker(self.seek_slider):
                self.seek_slider.setValue(position)
        self.time_label.setText(f"{_time(position)} / {_time(self._duration)}")

    def _duration_changed(self, duration: int) -> None:
        self._duration = duration
        with QSignalBlocker(self.seek_slider):
            self.seek_slider.setRange(0, duration)
        self._position_changed(self.player.position())

    def _metadata_changed(self) -> None:
        duration = self.player.metaData().value(QMediaMetaData.Key.Duration)
        if self.player.duration() == 0 and isinstance(duration, int):
            self._duration_changed(duration)

    def _seek(self, position: int) -> None:
        if not self.seek_slider.isSliderDown():
            self.player.setPosition(position)

    def _rate_changed(self, index: int) -> None:
        self.player.setPlaybackRate(float(self.rate_combo.itemData(index)))

    def _state_changed(self, state: QMediaPlayer.PlaybackState) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_button.setText("Tạm dừng" if playing else "Phát")
        self.play_button.setAccessibleName("Tạm dừng âm thanh" if playing else "Phát âm thanh")
        icon = QStyle.StandardPixmap.SP_MediaPause if playing else QStyle.StandardPixmap.SP_MediaPlay
        self.play_button.setIcon(self.style().standardIcon(icon))

    def _media_error(self, error: QMediaPlayer.Error, message: str) -> None:
        if error == QMediaPlayer.Error.NoError:
            return
        self._source_sig = None
        self.player.stop()
        self.player.setSource(QUrl())
        self.play_button.setEnabled(False)
        self.seek_slider.setEnabled(False)
        detail = message or self.player.errorString()
        self.error_label.setText(
            f"Không phát được âm thanh. {detail} Hãy kiểm tra tệp hoặc tạo lại âm thanh."
        )
        self.error_label.show()
