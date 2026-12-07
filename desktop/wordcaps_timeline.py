"""Timeline ruler, caption blocks and asynchronously decoded audio waveform."""

import math
import subprocess
from pathlib import Path
from threading import Event, Thread

import numpy as np
from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QScrollBar, QVBoxLayout, QWidget
from wordcaps_editor_core import HIDDEN, ROOT

PEAK_MS = 10
SAMPLES_PER_PEAK = 80
LABEL_WIDTH = 106
RULER = 27
CAPTIONS = 52
VIDEO = 31
CAPTION_BOTTOM = RULER + CAPTIONS
AUDIO_TOP = CAPTION_BOTTOM + VIDEO


def waveform(path, stop):
    """Read only small PCM blocks and retain one pair of peaks every 10 ms."""
    args = [
        str(ROOT / "bin" / "ffmpeg.exe"),
        "-v",
        "error",
        "-threads",
        "2",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "8000",
        "-c:a",
        "pcm_s16le",
        "-f",
        "s16le",
        "pipe:1",
    ]
    chunks = []
    with subprocess.Popen(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=HIDDEN | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
    ) as process:
        try:
            while not stop.is_set():
                data = process.stdout.read(SAMPLES_PER_PEAK * 2 * 256)
                if not data:
                    break
                samples = np.frombuffer(data, dtype="<i2")
                if samples.size % SAMPLES_PER_PEAK:
                    samples = np.pad(
                        samples, (0, SAMPLES_PER_PEAK - samples.size % SAMPLES_PER_PEAK)
                    )
                blocks = samples.reshape(-1, SAMPLES_PER_PEAK)
                chunks.append(np.column_stack((blocks.min(axis=1), blocks.max(axis=1))))
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait()
    return np.concatenate(chunks) if chunks else np.empty((0, 2), dtype=np.int16)


def timecode(milliseconds):
    seconds, ms = divmod(max(0, milliseconds), 1000)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02d}:{seconds:02d}.{ms // 100}"


class TrackCanvas(QWidget):
    seek = Signal(int)
    select = Signal(int)
    edit = Signal(int, QRect)
    retime = Signal(int, int, int)
    scroll = Signal(int)
    zoom = Signal(float, int)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumHeight(163)
        self.cues = []
        self.duration = 0
        self.playhead = 0
        self.origin = 0
        self.scale = 0.055
        self.selected = None
        self.media_name = ""
        self.peaks = None
        self.wave_cache = None
        self.wave_key = None
        self.drag = None
        self.ghost = None
        self.pending_edit = None
        self.scrubbing = False

    def x(self, time):
        return LABEL_WIDTH + (time - self.origin) * self.scale

    def time(self, x):
        return max(0, min(self.duration, round(self.origin + (x - LABEL_WIDTH) / self.scale)))

    def clip_rect(self, start, end):
        return QRectF(self.x(start), RULER + 7, max(2, (end - start) * self.scale), CAPTIONS - 14)

    def at_clip(self, point):
        if not (RULER <= point.y() < CAPTION_BOTTOM):
            return None
        for index, cue in enumerate(self.cues):
            if self.clip_rect(cue.start, cue.end).contains(point):
                return index
        return None

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#14161b"))
        p.fillRect(QRectF(0, RULER, self.width(), CAPTIONS), QColor("#1d2028"))
        p.fillRect(QRectF(0, CAPTION_BOTTOM, self.width(), VIDEO), QColor("#171b22"))
        p.fillRect(QRectF(0, AUDIO_TOP, self.width(), self.height() - AUDIO_TOP), QColor("#182421"))
        p.fillRect(QRectF(0, 0, LABEL_WIDTH, self.height()), QColor("#22252c"))
        p.setFont(QFont("Segoe UI", 9))
        for text, y, color in (
            ("Time", 17, "#b3bac8"),
            ("Captions", RULER + 28, "#dee6f4"),
            ("Video", CAPTION_BOTTOM + 20, "#b3bac8"),
            ("Audio", AUDIO_TOP + 24, "#94dfc7"),
        ):
            p.setPen(QColor(color))
            p.drawText(12, y, text)
        p.save()
        p.setClipRect(QRectF(LABEL_WIDTH, 0, max(0, self.width() - LABEL_WIDTH), self.height()))
        self.paint_ruler(p)
        if self.media_name:
            video = QRectF(self.x(0), CAPTION_BOTTOM + 5, self.duration * self.scale, VIDEO - 10)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#2a364c"))
            p.drawRoundedRect(video, 4, 4)
            p.setPen(QColor("#d0ddf2"))
            p.drawText(video.adjusted(8, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter, self.media_name)
        self.paint_wave(p)
        for index, cue in enumerate(self.cues):
            start, end = cue.start, cue.end
            if self.ghost and index == self.drag[0]:
                start, end = self.ghost
            clip = self.clip_rect(start, end)
            if clip.right() < LABEL_WIDTH or clip.left() > self.width():
                continue
            selected = self.selected == index
            p.setBrush(QColor("#345d98" if selected else "#273e61"))
            p.setPen(QPen(QColor("#91baff" if selected else "#416394")))
            p.drawRoundedRect(clip, 5, 5)
            if clip.width() >= 14:
                p.setPen(QColor("#f0f4fc"))
                text = p.fontMetrics().elidedText(
                    " ".join(cue.text.split()), Qt.TextElideMode.ElideRight, int(clip.width() - 12)
                )
                p.drawText(clip.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter, text)
        p.setPen(QPen(QColor("#f9c86c"), 1.3))
        head = self.x(self.playhead)
        p.drawLine(int(head), 0, int(head), self.height())
        p.fillRect(QRectF(head - 4, 1, 8, 8), QColor("#f9c86c"))
        p.restore()
        p.setPen(QPen(QColor("#353946")))
        for y in (RULER, CAPTION_BOTTOM, AUDIO_TOP):
            p.drawLine(0, y, self.width(), y)
        p.drawLine(LABEL_WIDTH, 0, LABEL_WIDTH, self.height())

    def paint_ruler(self, painter):
        step = next(
            (
                step
                for step in (
                    100,
                    200,
                    500,
                    1000,
                    2000,
                    5000,
                    10000,
                    30000,
                    60000,
                    120000,
                    300000,
                    600000,
                )
                if step * self.scale >= 67
            ),
            1200000,
        )
        first = math.floor(self.origin / step) * step
        end = self.origin + (self.width() - LABEL_WIDTH) / self.scale
        for time in range(first, math.ceil(end) + 1, step):
            x = round(self.x(time))
            painter.setPen(QColor("#313740"))
            painter.drawLine(x, 17, x, self.height())
            painter.setPen(QColor("#abb5c7"))
            painter.drawText(x + 5, 15, timecode(time))

    def paint_wave(self, p):
        height = max(1, self.height() - AUDIO_TOP)
        key = (id(self.peaks), self.width(), height, self.scale, self.origin)
        if key != self.wave_key:
            self.wave_key = key
            self.wave_cache = QPixmap(self.width(), height)
            self.wave_cache.fill(Qt.GlobalColor.transparent)
            painter = QPainter(self.wave_cache)
            painter.setFont(QFont("Segoe UI", 9))
            self.draw_wave(painter, height)
            painter.end()
        p.drawPixmap(0, AUDIO_TOP, self.wave_cache)

    def draw_wave(self, p, height):
        middle = height / 2
        p.setPen(QColor("#2e5046"))
        p.drawLine(LABEL_WIDTH, round(middle), self.width(), round(middle))
        if self.peaks is None or not len(self.peaks):
            p.setPen(QColor("#91ada5"))
            message = (
                "Reading audio…" if self.peaks is None and self.media_name else "No linked audio"
            )
            p.drawText(LABEL_WIDTH + 10, 19, message)
            return
        bins_per_pixel = 1 / (self.scale * PEAK_MS)
        amplitude = max(1, height * 0.45)
        p.setPen(QColor("#73d4b5"))
        for pixel in range(
            LABEL_WIDTH, min(self.width(), math.ceil(self.x(len(self.peaks) * PEAK_MS)))
        ):
            first = max(
                0, math.floor(self.origin / PEAK_MS + (pixel - LABEL_WIDTH) * bins_per_pixel)
            )
            last = min(len(self.peaks), max(first + 1, math.ceil(first + bins_per_pixel)))
            if first >= last:
                continue
            peaks = self.peaks[first:last]
            top = middle - float(peaks[:, 1].max()) / 32768 * amplitude
            bottom = middle - float(peaks[:, 0].min()) / 32768 * amplitude
            p.drawLine(pixel, round(top), pixel, round(bottom))

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or event.position().x() < LABEL_WIDTH:
            return
        point = event.position()
        time = self.time(point.x())
        index = self.at_clip(point)
        if index is not None:
            cue = self.cues[index]
            clip = self.clip_rect(cue.start, cue.end)
            mode = "move"
            if clip.width() >= 16:
                if point.x() - clip.left() < 6:
                    mode = "start"
                elif clip.right() - point.x() < 6:
                    mode = "end"
            self.drag = (index, mode, point.x(), cue.start, cue.end)
            self.select.emit(index)
        else:
            self.scrubbing = True
        self.seek.emit(time)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            index = self.at_clip(event.position())
            if index is not None:
                self.drag = self.ghost = None
                self.scrubbing = False
                cue = self.cues[index]
                clip = self.clip_rect(cue.start, cue.end).toAlignedRect()
                visible = clip.intersected(self.rect())
                self.pending_edit = (index, visible.translated(self.mapToGlobal(QPoint())))
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        point = event.position()
        if self.drag:
            index, mode, x, start, end = self.drag
            shift = round((point.x() - x) / self.scale)
            if abs(point.x() - x) < 3 and self.ghost is None:
                return
            if mode == "start":
                start = max(0, min(start + shift, end - 30))
            elif mode == "end":
                end = max(start + 30, min(end + shift, self.duration))
            else:
                length = end - start
                start = max(0, min(start + shift, self.duration - length))
                end = start + length
            self.ghost = (start, end)
            self.update()
        elif self.scrubbing:
            self.seek.emit(self.time(point.x()))
        else:
            index = self.at_clip(point)
            if index is None:
                self.setCursor(Qt.CursorShape.ArrowCursor)
                return
            cue = self.cues[index]
            clip = self.clip_rect(cue.start, cue.end)
            edge = clip.width() >= 16 and min(point.x() - clip.left(), clip.right() - point.x()) < 6
            self.setCursor(Qt.CursorShape.SizeHorCursor if edge else Qt.CursorShape.OpenHandCursor)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.pending_edit is not None:
            index, anchor = self.pending_edit
            self.pending_edit = None
            event.accept()
            self.edit.emit(index, anchor)
            return
        drag, ghost = self.drag, self.ghost
        self.drag = self.ghost = None
        self.scrubbing = False
        if drag and ghost:
            self.retime.emit(drag[0], *ghost)
        self.update()

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.angleDelta().x()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom.emit(1.3 ** (delta / 120), self.time(event.position().x()))
        else:
            self.scroll.emit(round(-delta * 0.9 / self.scale))
        event.accept()


class Timeline(QWidget):
    audio_finished = Signal(int, object)

    def __init__(self):
        super().__init__()
        self.canvas = TrackCanvas()
        self.viewport = QScrollBar(Qt.Orientation.Horizontal)
        self.zoom_mode = 1.0
        self.wave_generation = 0
        self.wave_stop = Event()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        toolbar = QHBoxLayout()
        title = QLabel("Timeline")
        title.setObjectName("heading")
        toolbar.addWidget(title)
        self.clock = QLabel("00:00.0")
        self.clock.setObjectName("muted")
        toolbar.addWidget(self.clock)
        toolbar.addStretch()
        for title, tooltip, fn in (
            ("−", "Zoom out", lambda: self.change_zoom(1 / 1.4, self.canvas.playhead)),
            ("+", "Zoom in", lambda: self.change_zoom(1.4, self.canvas.playhead)),
            ("Fit", "Fit the full video in the timeline", self.fit),
        ):
            button = QPushButton(title)
            button.setToolTip(tooltip)
            button.clicked.connect(fn)
            toolbar.addWidget(button)
        layout.addLayout(toolbar)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(self.viewport)
        self.viewport.valueChanged.connect(self.set_origin)
        self.canvas.scroll.connect(
            lambda delta: self.viewport.setValue(self.viewport.value() + delta)
        )
        self.canvas.zoom.connect(self.change_zoom)
        self.audio_finished.connect(self.accept_wave)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.update_scale()

    def update_scale(self, anchor=None):
        area = max(1, self.canvas.width() - LABEL_WIDTH)
        previous = self.canvas.x(anchor) if anchor is not None else None
        self.canvas.scale = area / max(self.canvas.duration, 1000) * self.zoom_mode
        visible = max(1, round(area / self.canvas.scale))
        self.viewport.setPageStep(visible)
        self.viewport.setRange(0, max(0, self.canvas.duration - visible))
        if previous is not None:
            self.viewport.setValue(
                round(
                    anchor
                    - (max(LABEL_WIDTH, min(previous, self.canvas.width())) - LABEL_WIDTH)
                    / self.canvas.scale
                )
            )
        self.canvas.update()

    def set_origin(self, value):
        self.canvas.origin = value
        self.canvas.update()

    def change_zoom(self, multiplier, anchor):
        self.zoom_mode = max(1, min(256, self.zoom_mode * multiplier))
        self.update_scale(anchor)

    def fit(self):
        self.zoom_mode = 1
        self.update_scale()
        self.viewport.setValue(0)

    def set_duration(self, value):
        if self.canvas.duration != value:
            self.canvas.duration = value
            self.update_scale()

    def set_cues(self, cues, selected, duration):
        self.canvas.cues = cues
        self.canvas.selected = selected
        self.set_duration(max(duration, max((cue.end for cue in cues), default=0)))
        self.canvas.update()

    def set_playhead(self, time):
        self.canvas.playhead = time
        self.clock.setText(timecode(time))
        self.canvas.update()

    def load_media(self, path: Path):
        self.wave_stop.set()
        self.wave_stop = Event()
        self.wave_generation += 1
        generation, stop = self.wave_generation, self.wave_stop
        self.canvas.media_name = path.name
        self.canvas.peaks = None
        self.canvas.wave_key = None
        self.fit()

        def worker():
            try:
                peaks = waveform(path, stop)
            except OSError:
                peaks = np.empty((0, 2), dtype=np.int16)
            if not stop.is_set():
                self.audio_finished.emit(generation, peaks)

        Thread(target=worker, daemon=True).start()

    def clear_media(self):
        self.wave_stop.set()
        self.wave_generation += 1
        self.canvas.media_name = ""
        self.canvas.peaks = None
        self.canvas.wave_key = None
        self.canvas.update()

    def accept_wave(self, generation, peaks):
        if self.wave_generation == generation:
            self.canvas.peaks = peaks
            self.canvas.wave_key = None
            self.canvas.update()
