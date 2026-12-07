"""Desktop Wordcaps editor with synchronized Qt video and audio."""

import contextlib
import json
import os
import re
import sys
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import (
    QEvent,
    QMimeData,
    QObject,
    QProcess,
    QProcessEnvironment,
    QRectF,
    QSettings,
    QSignalBlocker,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QSplitter,
    QStyle,
    QStyleOptionSlider,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)
from wordcaps_editor_core import (
    ROOT,
    Cue,
    ExportCancelled,
    VisualStyle,
    edit_cue,
    estimate_words,
    export_video,
    insert_cues,
    new_cue_slot,
    parse_time,
    preview_renderer,
    project_metadata,
    project_video,
    read_cues,
    render_srt,
    retime_cue,
    save_project,
    transcribe_media,
)
from wordcaps_timeline import Timeline

from wordcaps.whisper_models import KNOWN

VIDEO_FILTER = (
    "Video or audio (*.mp4 *.mov *.mkv *.webm *.m4v *.avi *.wmv *.mp3 *.wav *.m4a);;All files (*)"
)
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".wmv")
CUE_MIME = "application/vnd.wordcaps.cue+json"
THEME = """
QMainWindow, QDialog, QWidget#surface { background: #15161a; color: #f1f3f7; }
QWidget { color: #f1f3f7; font: 13px 'Segoe UI'; }
QFrame#panel, QFrame#transport {
    background: #202126; border: 1px solid #303239; border-radius: 12px;
}
QLabel#title { font-size: 23px; font-weight: 700; }
QLabel#heading { font-size: 16px; font-weight: 650; }
QLabel#muted { color: #a6a9b3; font-size: 12px; }
QPushButton, QComboBox, QLineEdit, QPlainTextEdit {
    background: #292b32; border: 1px solid #3a3d46; border-radius: 7px; padding: 7px 11px;
}
QPushButton:hover { background: #363943; }
QPushButton:pressed { background: #22242b; }
QPushButton:disabled { color: #828793; }
QPushButton:checked { background: #2d4f7f; border-color: #6ba0f2; }
QPushButton#primary { background: #3677eb; border-color: #5794ff; font-weight: 650; }
QPushButton#primary:hover { background: #4c88f4; }
QPushButton#primary:disabled { background: #292b32; border-color: #3a3d46; }
QPlainTextEdit { selection-background-color: #3f72c2; font-size: 16px; }
QLineEdit:focus, QPlainTextEdit:focus { border-color: #5694ff; }
QComboBox::drop-down { border: 0; width: 24px; }
QComboBox QAbstractItemView, QMenu {
    background: #25272e; border: 1px solid #3a3d46;
    selection-background-color: #34588f; padding: 4px;
}
QMenu::item { padding: 8px 18px; border-radius: 5px; }
QMenu::item:selected { background: #34588f; }
QTableWidget { background: #202126; border: 0; outline: 0; selection-background-color: #2e4d7e; }
QTableWidget::item { padding: 5px; border-bottom: 1px solid #2a2c33; }
QScrollBar:vertical { background: #22242a; border: 0; width: 8px; }
QScrollBar::handle:vertical { background: #494d57; border-radius: 4px; min-height: 28px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QSplitter::handle { background: #15161a; width: 7px; }
QSlider::groove:horizontal { height: 4px; background: #434752; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #64a0ff; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; margin: -5px 0; border-radius: 7px; background: #e4eaf4; }
QProgressBar { background: #2f323b; border: 0; border-radius: 4px; height: 8px; }
QProgressBar::chunk { background: #64a0ff; border-radius: 4px; }
"""


def label(text, kind="muted"):
    item = QLabel(text)
    item.setObjectName(kind)
    return item


def panel():
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(13, 13, 13, 13)
    layout.setSpacing(10)
    return frame, layout


def clock(milliseconds):
    seconds, ms = divmod(max(0, milliseconds), 1000)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02d}:{seconds:02d}.{ms // 100}"


class Stage(QWidget):
    def __init__(self):
        super().__init__()
        self.video = QImage()
        self.overlay = QImage()
        self.setMinimumSize(310, 270)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        box = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#0b0c10"))
        painter.drawRoundedRect(box, 12, 12)
        box.adjust(8, 8, -8, -8)
        if self.video.isNull():
            painter.setPen(QColor("#a6a9b3"))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "Open or link a video")
            return
        scale = min(box.width() / self.video.width(), box.height() / self.video.height())
        width, height = self.video.width() * scale, self.video.height() * scale
        target = QRectF(box.center().x() - width / 2, box.center().y() - height / 2, width, height)
        painter.drawImage(target, self.video)
        if not self.overlay.isNull():
            painter.drawImage(target, self.overlay)


class SeekSlider(QSlider):
    seek = Signal(int)

    def seek_at(self, x):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        control = QStyle.ComplexControl.CC_Slider
        groove = self.style().subControlRect(
            control, option, QStyle.SubControl.SC_SliderGroove, self
        )
        handle = self.style().subControlRect(
            control, option, QStyle.SubControl.SC_SliderHandle, self
        )
        first = groove.x() + handle.width() / 2
        span = max(1, groove.width() - handle.width())
        position = max(0, min(span, round(x - first)))
        value = QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), position, span, option.upsideDown
        )
        self.setValue(value)
        self.seek.emit(value)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.setSliderDown(True)
        self.seek_at(event.position().x())
        event.accept()

    def mouseMoveEvent(self, event):
        if not self.isSliderDown():
            return super().mouseMoveEvent(event)
        self.seek_at(event.position().x())
        event.accept()

    def mouseReleaseEvent(self, event):
        if not self.isSliderDown() or event.button() != Qt.MouseButton.LeftButton:
            return super().mouseReleaseEvent(event)
        self.setSliderDown(False)
        event.accept()


class CaptionEditDialog(QDialog):
    """Edit a caption without leaving the timeline."""

    def __init__(self, cue, parent):
        super().__init__(
            parent,
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.cue = cue
        self.updated = cue
        self.anchor = None
        self.setWindowTitle("Edit caption")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(330, 40)
        self.text = QPlainTextEdit(cue.text)
        self.text.setAccessibleName("Caption text")
        self.text.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.text.installEventFilter(self)
        self.text.textChanged.connect(self.fit_text)
        layout.addWidget(self.text)

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self.focus_caption)

    def focus_caption(self):
        if self.isVisible():
            self.fit_text()
            self.activateWindow()
            self.text.setFocus(Qt.FocusReason.PopupFocusReason)
            self.text.selectAll()

    def eventFilter(self, target, event):
        if target is self.text and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.reject()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            ):
                self.accept()
                return True
        return super().eventFilter(target, event)

    def fit_text(self):
        if self.anchor is None:
            return
        screen = QApplication.screenAt(self.anchor.center()) or self.screen()
        area = screen.availableGeometry()
        gap = 28
        above = self.anchor.top() - area.top() - gap
        below = area.bottom() - self.anchor.bottom() - gap

        self.text.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        document = self.text.document()
        document_layout = document.documentLayout()
        block = document.firstBlock()
        content_height = document.documentMargin()
        while block.isValid():
            content_height += document_layout.blockBoundingRect(block).height()
            block = block.next()
        padding = self.text.height() - self.text.viewport().height()
        requested = max(40, round(content_height + padding + 1))
        place_above = requested <= above or (requested > below and above >= below)
        available = above if place_above else below
        height = min(requested, max(40, available))
        self.setFixedHeight(height)
        if height < requested:
            self.text.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        x = max(
            area.left(),
            min(self.anchor.center().x() - self.width() // 2, area.right() - self.width() + 1),
        )
        y = self.anchor.top() - height - gap if place_above else self.anchor.bottom() + gap + 1
        self.move(x, max(area.top(), min(y, area.bottom() - height + 1)))

    def open_at(self, anchor):
        self.anchor = anchor
        self.fit_text()
        return self.exec()

    def accept(self):
        try:
            self.updated = edit_cue(self.cue, self.text.toPlainText(), self.cue.start, self.cue.end)
        except ValueError as error:
            QToolTip.showText(self.text.mapToGlobal(self.text.rect().bottomLeft()), str(error))
            return
        super().accept()


class TranscriptionDialog(QDialog):
    """Select a local model or download it before starting transcription."""

    def __init__(self, source, preferred_model, preferred_language, parent):
        super().__init__(parent)
        self.setWindowTitle("Transcribe")
        self.setMinimumWidth(290)
        self.downloading = False
        self.output = ""
        self.download_error = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.addWidget(label(source.name, "heading"))
        layout.addWidget(label("Model"))

        self.model = QComboBox()
        self.model.addItems(["large-v3", "base"])
        self.model.setCurrentText(preferred_model)
        self.download = QPushButton()
        self.download.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowDown))
        self.download.clicked.connect(self.start_download)
        model_row = QHBoxLayout()
        model_row.addWidget(self.model, 1)
        model_row.addWidget(self.download)
        layout.addLayout(model_row)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.detail = label("")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)

        self.language = QComboBox()
        for name, value in (("Spanish", "es"), ("English", "en"), ("Detect language", "auto")):
            self.language.addItem(name, value)
        self.language.setCurrentIndex(max(0, self.language.findData(preferred_language)))
        layout.addWidget(label("Language"))
        layout.addWidget(self.language)
        self.launch = QPushButton("Start transcription")
        self.launch.setObjectName("primary")
        self.launch.clicked.connect(self.accept)
        layout.addWidget(self.launch)

        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_progress)
        self.process.finished.connect(self.download_finished)
        self.process.errorOccurred.connect(self.process_error)
        self.model.currentTextChanged.connect(self.model_changed)
        self.model_changed(self.model.currentText())

    def model_available(self):
        return (ROOT / "models" / f"ggml-{self.model.currentText()}.bin").is_file()

    def model_changed(self, model):
        available = self.model_available()
        tooltip = f"Download {model} ({KNOWN[model]})"
        self.download.setToolTip(tooltip)
        self.download.setAccessibleName(tooltip)
        self.download.setVisible(not available and not self.downloading)
        self.launch.setEnabled(available and not self.downloading)
        self.progress.hide()
        self.detail.setText("" if available else "Download this model to transcribe.")
        self.detail.setVisible(not available)
        self.adjustSize()

    def start_download(self):
        if self.downloading or self.model_available():
            return
        self.downloading = True
        self.output = self.download_error = ""
        self.model.setEnabled(False)
        self.download.setEnabled(False)
        self.launch.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.detail.setText(f"Downloading {self.model.currentText()}…")
        self.detail.show()
        self.adjustSize()
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("WORDCAPS_MODELS", str(ROOT / "models"))
        environment.insert("PYTHONIOENCODING", "utf-8")
        self.process.setProcessEnvironment(environment)
        program, arguments = self.download_command()
        self.process.start(program, arguments)

    def download_command(self):
        python = ROOT / "venv" / "Scripts" / "python.exe"
        return str(python), ["-m", "wordcaps", "models", "download", self.model.currentText()]

    def read_progress(self):
        self.output += bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        lines = re.split(r"[\r\n]+", self.output)
        self.output = lines.pop()
        for line in lines:
            if match := re.fullmatch(r"\s*(\d{1,3})%\s*", line):
                percentage = min(100, int(match.group(1)))
                self.progress.setRange(0, 100)
                self.progress.setValue(percentage)
                self.detail.setText(f"Downloading {self.model.currentText()}… {percentage}%")
            elif line.startswith("wordcaps:"):
                self.download_error = line.removeprefix("wordcaps:").strip()

    def process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.download_error = (
                "The downloader could not start. Check your Wordcaps installation."
            )
            self.download_finished(1, QProcess.ExitStatus.CrashExit)

    def download_finished(self, code, status):
        self.read_progress()
        self.downloading = False
        self.model.setEnabled(True)
        self.download.setEnabled(True)
        self.model_changed(self.model.currentText())
        if code == 0 and status == QProcess.ExitStatus.NormalExit and self.model_available():
            self.detail.setText("Model installed.")
        else:
            self.detail.setText(self.download_error or "Download failed. Click the arrow to retry.")
        self.detail.show()
        self.adjustSize()

    def accept(self):
        if not self.downloading and self.model_available():
            super().accept()

    def reject(self):
        if not self.downloading:
            super().reject()


class JobSignals(QObject):
    update = Signal(str)
    success = Signal(object)
    error = Signal(str)
    cancelled = Signal()


class JobDialog(QDialog):
    def __init__(self, title, detail, parent, cancel=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.running = True
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.setMinimumWidth(430)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 23, 24, 23)
        layout.setSpacing(14)
        layout.addWidget(label(title, "title"))
        self.detail = label(detail)
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 0)
        layout.addWidget(self.progress)
        self.cancel = cancel
        self.cancel_button = None
        if cancel is not None:
            self.cancel_button = QPushButton("Cancel export")
            self.cancel_button.clicked.connect(self.request_cancel)
            layout.addWidget(self.cancel_button, alignment=Qt.AlignmentFlag.AlignRight)

    def request_cancel(self):
        if self.cancel is not None:
            self.cancel.set()
            self.cancel_button.setEnabled(False)
            self.detail.setText("Canceling and removing the temporary file…")

    def update_line(self, line):
        if self.cancel is not None and self.cancel.is_set():
            return
        percent = re.search(r"overlay\s+(\d+)%", line)
        segment = re.search(r"transcribing segment (\d+)/(\d+)", line)
        if percent:
            value = int(percent.group(1))
            self.progress.setRange(0, 100)
            self.progress.setValue(value)
            self.detail.setText(f"Rendering video · {value}%")
        elif segment:
            current, total = map(int, segment.groups())
            self.progress.setRange(0, total if total > 1 else 0)
            if total > 1:
                self.progress.setValue(current - 1)
            self.detail.setText(f"Transcribing segment {current} of {total}…")
        elif line.startswith("wrote"):
            self.progress.setRange(0, 100)
            self.progress.setValue(100)
            self.detail.setText("Saving file…")

    def reject(self):
        if self.running:
            self.request_cancel()
        else:
            super().reject()


class Editor(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Wordcaps · Subtitle editor")
        self.resize(1470, 860)
        self.setMinimumSize(1030, 610)
        self.setAcceptDrops(True)
        self.settings = QSettings("Wordcaps", "Desktop")
        self.cues, self.active = [], None
        self.edit_base = None
        self.source = self.video_path = None
        self.project_path = None
        self.recovery_path = None
        self.recovery_state = None
        self.recovery_error = False
        self.playhead_ms = 0
        self.ended = False
        self.frame_time = None
        self.language = "es"
        self.dirty = False
        self.undo_history = []
        self.redo_history = []
        self.history_group = None
        self.loading = False
        self.focus_mode = False
        self.job = None
        self.renderer = None
        self.render_size = None
        self.color = self.settings.value("highlight", "#FFDD00", type=str)
        self.fonts = {
            "Montserrat Black": "montserrat-black",
            "Montserrat ExtraBold": "montserrat-extrabold",
        }
        fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for name, filename in (
            ("Arial Black", "ariblk.ttf"),
            ("Arial Bold", "arialbd.ttf"),
            ("Segoe UI Bold", "segoeuib.ttf"),
            ("Verdana Bold", "verdanab.ttf"),
        ):
            path = fonts / filename
            if path.is_file():
                self.fonts[name] = str(path)
        custom = self.settings.value("font_file", "", type=str)
        if custom and Path(custom).is_file():
            self.fonts[Path(custom).stem] = custom
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(0.75)
        self.sink = QVideoSink(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoSink(self.sink)
        self.build()
        self.sink.videoFrameChanged.connect(self.show_frame)
        self.player.positionChanged.connect(self.update_position)
        self.player.durationChanged.connect(self.duration_changed)
        self.player.mediaStatusChanged.connect(self.media_status)
        self.player.playbackStateChanged.connect(self.play_state)
        self.player.errorOccurred.connect(lambda _error, message: self.set_status(message))
        QShortcut(QKeySequence("Ctrl+O"), self, activated=self.open_document)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save)
        QShortcut(QKeySequence("Ctrl+Shift+S"), self, activated=lambda: self.save(save_as=True))
        QShortcut(QKeySequence("Ctrl+Space"), self, activated=self.toggle_play)
        QShortcut(
            QKeySequence("Escape"),
            self,
            activated=lambda: self.toggle_focus() if self.focus_mode else None,
        )
        QApplication.instance().installEventFilter(self)
        self.recovery_timer = QTimer(self)
        self.recovery_timer.timeout.connect(self.autosave)
        self.recovery_timer.start(3000)
        self.update_project_actions()

    def build(self):
        surface = QWidget()
        surface.setObjectName("surface")
        self.setCentralWidget(surface)
        outer = QVBoxLayout(surface)
        outer.setContentsMargins(16, 14, 16, 10)
        outer.setSpacing(11)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(label("Wordcaps", "title"))
        self.filename = label("")
        bar.addWidget(self.filename, 1)
        for text, action in (
            ("Open SRT / JSON", self.open_document),
            ("Save", self.save),
            ("Link video", self.choose_video),
            ("Transcribe", self.choose_transcription),
        ):
            button = QPushButton(text)
            button.clicked.connect(action)
            bar.addWidget(button)
        self.recent_button = QPushButton("Last project")
        self.recent_button.clicked.connect(self.open_recent)
        bar.addWidget(self.recent_button)
        self.recovery_button = QPushButton("Recover edits")
        self.recovery_button.clicked.connect(self.open_recovery)
        bar.addWidget(self.recovery_button)
        export = QPushButton("Export  ▾")
        export.setObjectName("primary")
        menu = QMenu(export)
        for name, kind in (
            ("Transparent MOV · ProRes 4444", "mov"),
            ("Captioned MP4 · GPU AMD", "mp4"),
            ("Karaoke SRT for DaVinci", "karaoke"),
            ("Standard SRT", "srt"),
            ("Save project as…", "json"),
        ):
            action = menu.addAction(name)
            action.triggered.connect(lambda _checked=False, key=kind: self.export(key))
        export.setMenu(menu)
        bar.addWidget(export)
        outer.addLayout(bar)

        splitter = QSplitter()
        self.sidebar, left = panel()
        self.sidebar.setMinimumWidth(220)
        list_header = QHBoxLayout()
        list_header.addWidget(label("Captions", "heading"), 1)
        add = QPushButton("+  Caption")
        add.setToolTip("Add a caption at the playhead (A)")
        add.clicked.connect(self.add_phrase)
        list_header.addWidget(add)
        left.addLayout(list_header)
        self.table = QTableWidget(0, 2)
        self.table.horizontalHeader().hide()
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.currentCellChanged.connect(self.select_cue)
        left.addWidget(self.table, 1)
        self.count = label("0 captions")
        left.addWidget(self.count)
        splitter.addWidget(self.sidebar)

        center = QWidget()
        layout = QVBoxLayout(center)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.stage = Stage()
        layout.addWidget(self.stage, 1)
        transport = QFrame()
        transport.setObjectName("transport")
        tools = QHBoxLayout(transport)
        tools.setContentsMargins(10, 6, 10, 6)
        self.play = QPushButton("▶  Play")
        self.play.setToolTip("Play or pause · Space outside text fields · Ctrl + Space")
        self.play.clicked.connect(self.toggle_play)
        tools.addWidget(self.play)
        self.timecode = label("00:00.0 / 00:00.0")
        tools.addWidget(self.timecode)
        self.timeline = SeekSlider(Qt.Orientation.Horizontal)
        self.timeline.setRange(0, 0)
        self.timeline.seek.connect(self.seek_to)
        self.timeline.actionTriggered.connect(self.seek_action)
        tools.addWidget(self.timeline, 1)
        self.follow = QPushButton("Follow video")
        self.follow.setCheckable(True)
        self.follow.setChecked(self.settings.value("follow_video", False, type=bool))
        self.follow.setToolTip("Select the active caption in the list and inspector")
        self.follow.toggled.connect(self.toggle_follow)
        tools.addWidget(self.follow)
        self.sound = QPushButton("Mute")
        self.sound.clicked.connect(self.toggle_sound)
        tools.addWidget(self.sound)
        self.focus = QPushButton("Expand viewer")
        self.focus.clicked.connect(self.toggle_focus)
        tools.addWidget(self.focus)
        layout.addWidget(transport)
        splitter.addWidget(center)

        self.inspector, right = panel()
        self.inspector.setMinimumWidth(275)
        right.addWidget(label("Caption", "heading"))
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Select a caption to edit")
        self.text.setEnabled(False)
        self.text.setFixedHeight(90)
        self.text.textChanged.connect(self.edit_changed)
        right.addWidget(self.text)
        timing = QHBoxLayout()
        self.start, self.end = QLineEdit(), QLineEdit()
        for value, name in ((self.start, "Start (s)"), (self.end, "End (s)")):
            value.setEnabled(False)
            field = QVBoxLayout()
            field.addWidget(label(name))
            value.textChanged.connect(self.edit_changed)
            field.addWidget(value)
            timing.addLayout(field)
        right.addLayout(timing)
        right.addSpacing(8)
        right.addWidget(label("Appearance", "heading"))
        self.font = QComboBox()
        self.font.addItems(self.fonts)
        self.font.setCurrentText(self.settings.value("font", "Montserrat Black", type=str))
        self.font.currentTextChanged.connect(self.style_changed)
        font_row = QHBoxLayout()
        font_row.addWidget(self.font, 1)
        font_button = QPushButton("Browse…")
        font_button.clicked.connect(self.choose_font)
        font_row.addWidget(font_button)
        right.addLayout(font_row)
        self.size = self.add_slider(right, "Size", "size", 20, 140, 58, 10)
        self.stroke = self.add_slider(right, "Outline", "stroke", 0, 32, 14)
        self.baseline = self.add_slider(right, "Vertical position", "baseline", 15, 95, 70)
        self.color_button = QPushButton()
        self.color_button.clicked.connect(self.choose_color)
        self.set_color_label()
        right.addWidget(self.color_button)
        right.addStretch()
        splitter.addWidget(self.inspector)
        splitter.setChildrenCollapsible(False)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([245, 840, 295])
        workspace = QSplitter(Qt.Orientation.Vertical)
        workspace.setChildrenCollapsible(False)
        workspace.addWidget(splitter)
        self.edit_timeline = Timeline()
        self.edit_timeline.canvas.seek.connect(self.seek_to)
        self.edit_timeline.canvas.select.connect(self.choose_timeline_cue)
        self.edit_timeline.canvas.edit.connect(self.edit_timeline_cue)
        self.edit_timeline.canvas.retime.connect(self.move_timeline_cue)
        workspace.addWidget(self.edit_timeline)
        workspace.setStretchFactor(0, 1)
        workspace.setSizes([550, 230])
        outer.addWidget(workspace, 1)
        self.status = label("Open an SRT or JSON file, or transcribe a video.")
        outer.addWidget(self.status)

    def add_slider(self, layout, title, key, minimum, maximum, default, divisor=1):
        row = QHBoxLayout()
        row.addWidget(label(title))
        value = label("")
        row.addStretch()
        row.addWidget(value)
        layout.addLayout(row)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(minimum, maximum)
        slider.setValue(self.settings.value(key, default, type=int))
        value.setText(f"{slider.value() / divisor:g}%")
        slider.valueChanged.connect(lambda number: value.setText(f"{number / divisor:g}%"))
        slider.valueChanged.connect(self.style_changed)
        layout.addWidget(slider)
        return slider

    def set_status(self, text):
        self.status.setText(text)

    def set_color_label(self):
        self.color_button.setText(f"●   Highlight   {self.color}")
        self.color_button.setStyleSheet(f"color: {self.color}")

    def choose_color(self):
        color = QColorDialog.getColor(QColor(self.color), self, "Highlight color")
        if color.isValid():
            self.color = color.name().upper()
            self.set_color_label()
            self.style_changed()

    def choose_font(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose font", "", "Fonts (*.ttf *.otf *.ttc)")
        if path:
            name = Path(path).stem
            if name not in self.fonts:
                self.font.addItem(name)
            self.fonts[name] = path
            self.settings.setValue("font_file", path)
            self.font.setCurrentText(name)
            self.style_changed()

    def style(self):
        return VisualStyle(
            self.fonts[self.font.currentText()],
            self.size.value() / 1000,
            self.stroke.value() / 100,
            self.baseline.value() / 100,
            self.color,
        )

    def style_changed(self, *_):
        if self.loading:
            return
        for name, value in (
            ("font", self.font.currentText()),
            ("size", self.size.value()),
            ("stroke", self.stroke.value()),
            ("baseline", self.baseline.value()),
            ("highlight", self.color),
        ):
            self.settings.setValue(name, value)
        if self.source or self.video_path:
            self.dirty = True
        self.rebuild_renderer()

    def appearance(self):
        return {
            "font": self.font.currentText(),
            "font_file": self.style().font,
            "size": self.size.value(),
            "stroke": self.stroke.value(),
            "baseline": self.baseline.value(),
            "highlight": self.color,
        }

    def restore_appearance(self, values):
        if not isinstance(values, dict):
            return
        self.loading = True
        try:
            name, file = values.get("font"), values.get("font_file")
            if isinstance(name, str) and isinstance(file, str):
                if name not in self.fonts and Path(file).is_file():
                    self.fonts[name] = file
                    self.font.addItem(name)
                if name in self.fonts:
                    self.font.setCurrentText(name)
            for key, control in (
                ("size", self.size),
                ("stroke", self.stroke),
                ("baseline", self.baseline),
            ):
                value = values.get(key)
                if isinstance(value, int):
                    control.setValue(value)
            if isinstance(values.get("highlight"), str) and QColor(values["highlight"]).isValid():
                self.color = QColor(values["highlight"]).name().upper()
                self.set_color_label()
        finally:
            self.loading = False
        self.rebuild_renderer()

    def eventFilter(self, target, event):
        event_type = event.type()
        if (
            event_type
            not in (
                QEvent.Type.MouseButtonPress,
                QEvent.Type.KeyPress,
                QEvent.Type.ShortcutOverride,
            )
            or self.job
            or QApplication.activeModalWidget()
            or QApplication.activePopupWidget()
            or not isinstance(target, QWidget)
            or target.window() is not self
        ):
            return super().eventFilter(target, event)
        focus = QApplication.focusWidget()
        editing = isinstance(focus, (QPlainTextEdit, QLineEdit))
        if event_type == QEvent.Type.MouseButtonPress:
            if editing and target is not focus and not focus.isAncestorOf(target):
                focus.clearFocus()
        elif not editing:
            key, modifiers = event.key(), event.modifiers()
            if modifiers == Qt.KeyboardModifier.NoModifier:
                command = {
                    Qt.Key.Key_Space: self.toggle_play,
                    Qt.Key.Key_A: self.add_phrase,
                    Qt.Key.Key_Delete: self.delete_cue,
                }.get(key)
            elif modifiers == Qt.KeyboardModifier.ControlModifier:
                command = {
                    Qt.Key.Key_C: self.copy_cue,
                    Qt.Key.Key_V: self.paste_cue,
                    Qt.Key.Key_Z: self.undo,
                    Qt.Key.Key_Y: self.redo,
                }.get(key)
            else:
                command = None
            if command is not None:
                event.accept()
                if event_type == QEvent.Type.KeyPress and not event.isAutoRepeat():
                    command()
                return True
        return super().eventFilter(target, event)

    def rebuild_renderer(self):
        if self.render_size:
            try:
                self.renderer = preview_renderer(self.cues, *self.render_size, self.style())
                self.update_overlay()
            except (ValueError, OSError, RuntimeError) as error:
                self.renderer = None
                self.stage.overlay = QImage()
                self.stage.update()
                self.set_status(str(error))

    def show_frame(self, frame):
        if not frame.isValid():
            return
        image = frame.toImage()
        if image.isNull():
            return
        self.stage.video = image
        timestamp = frame.startTime()
        self.frame_time = timestamp / 1_000_000 if timestamp >= 0 else None
        ratio = min(1, 900 / max(image.width(), image.height()))
        size = (max(2, round(image.width() * ratio)), max(2, round(image.height() * ratio)))
        if size != self.render_size:
            self.render_size = size
            self.rebuild_renderer()
        self.update_overlay(self.frame_time)
        self.stage.update()

    def update_overlay(self, timestamp=None):
        if self.renderer:
            t = self.player.position() / 1000 if timestamp is None else timestamp
            w, h = self.render_size
            self.stage.overlay = QImage(
                self.renderer.frame_bytes(t), w, h, w * 4, QImage.Format.Format_RGBA8888
            ).copy()
        else:
            self.stage.overlay = QImage()
        self.stage.update()

    def update_position(self, position):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.playhead_ms = position
            self.edit_timeline.set_playhead(position)
            self.follow_position(position)
        self.display_position(self.playhead_ms)
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self.update_overlay(self.frame_time)

    def display_position(self, position):
        if not self.timeline.isSliderDown():
            self.timeline.setValue(position)
        self.timecode.setText(f"{clock(position)} / {clock(self.player.duration())}")

    def duration_changed(self, duration):
        self.timeline.setRange(0, duration)
        self.sync_timeline()
        self.update_position(self.player.position())

    def media_status(self, status):
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.ended = True
            self.playhead_ms = self.player.duration()
            self.edit_timeline.set_playhead(self.playhead_ms)
            self.display_position(self.playhead_ms)
            self.update_overlay(self.frame_time)
        elif (
            status == QMediaPlayer.MediaStatus.LoadedMedia
            and self.video_path
            and not self.ended
            and self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState
        ):
            self.seek_to(self.playhead_ms)

    def seek_action(self, action):
        if action != QSlider.SliderAction.SliderMove.value or not self.timeline.isSliderDown():
            self.seek_to(self.timeline.sliderPosition())

    def seek_to(self, position):
        if (
            self.video_path
            and self.player.playbackState() != QMediaPlayer.PlaybackState.PausedState
        ):
            self.player.pause()
        self.playhead_ms = position
        self.edit_timeline.set_playhead(position)
        if self.video_path:
            duration = self.player.duration()
            self.ended = bool(duration and position >= duration)
            preview = max(0, duration - 100) if self.ended else position
            self.player.setPosition(preview)
        self.display_position(position)
        self.follow_position(position)

    def toggle_follow(self, enabled):
        self.settings.setValue("follow_video", enabled)
        if enabled:
            self.follow_position(self.playhead_ms)

    def follow_position(self, position):
        if (
            not self.follow.isChecked()
            or self.loading
            or isinstance(QApplication.focusWidget(), (QPlainTextEdit, QLineEdit))
        ):
            return
        index = max(
            (index for index, cue in enumerate(self.cues) if cue.start <= position < cue.end),
            key=lambda index: self.cues[index].start,
            default=None,
        )
        if index is None or index == self.active:
            return
        if self.active is not None:
            try:
                self.draft()
            except (ValueError, OverflowError):
                return
        self.select_cue(index, 0, -1, 0, seek=False)
        with QSignalBlocker(self.table):
            self.table.setCurrentCell(index, 0)
        self.table.scrollToItem(self.table.item(index, 0))

    def sync_timeline(self):
        self.edit_timeline.set_cues(self.cues, self.active, self.player.duration())

    def choose_timeline_cue(self, index):
        self.table.selectRow(index)
        self.table.scrollToItem(self.table.item(index, 0))

    def edit_timeline_cue(self, index, anchor):
        if not self.commit():
            return
        cue = self.cues[index]
        self.player.pause()
        dialog = CaptionEditDialog(cue, self)
        result = dialog.open_at(anchor)
        updated = dialog.updated
        dialog.deleteLater()
        if result != QDialog.DialogCode.Accepted or updated == cue:
            return
        cues = self.cues.copy()
        cues[index] = updated
        self.update_cues(cues, index)
        self.set_status("Caption updated.")

    def move_timeline_cue(self, index, start, end):
        if not self.commit():
            return
        try:
            cues, selected = retime_cue(self.cues, index, start, end)
        except ValueError as error:
            self.set_status(str(error))
            return
        self.update_cues(cues, selected)
        self.seek_to(start)
        self.set_status(f"Caption adjusted · {start / 1000:.3f} s to {end / 1000:.3f} s")

    def play_state(self, state):
        self.play.setText(
            "❚❚  Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "▶  Play"
        )
        if state == QMediaPlayer.PlaybackState.PausedState and not self.ended:
            self.playhead_ms = self.player.position()
            self.edit_timeline.set_playhead(self.playhead_ms)

    def toggle_play(self):
        if self.video_path is None:
            self.choose_video()
        elif self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            if (
                self.ended
                or self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia
                or (self.playhead_ms >= self.player.duration() > 0)
            ):
                self.ended = False
                self.playhead_ms = 0
                self.player.setPosition(0)
            self.player.play()

    def toggle_sound(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.sound.setText("Unmute" if self.audio.isMuted() else "Mute")

    def toggle_focus(self):
        self.focus_mode = not self.focus_mode
        self.sidebar.setVisible(not self.focus_mode)
        self.inspector.setVisible(not self.focus_mode)
        self.focus.setText("Show panels" if self.focus_mode else "Expand viewer")

    def choose_video(self):
        path, _ = QFileDialog.getOpenFileName(self, "Link video", self.directory(), VIDEO_FILTER)
        if path:
            self.attach(Path(path))

    def attach(self, path, position=0):
        self.player.stop()
        self.ended = False
        self.frame_time = None
        self.stage.video = QImage()
        self.stage.overlay = QImage()
        self.stage.update()
        self.video_path = path
        self.filename.setText(path.name)
        self.render_size = self.renderer = None
        self.playhead_ms = position
        self.edit_timeline.set_playhead(position)
        self.edit_timeline.load_media(path)
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.dirty = True

    def detach_video(self):
        self.player.stop()
        self.player.setSource(QUrl())
        self.video_path = None
        self.ended = False
        self.frame_time = None
        self.stage.video = self.stage.overlay = QImage()
        self.render_size = self.renderer = None
        self.edit_timeline.clear_media()
        self.stage.update()

    def directory(self):
        path = self.project_path or self.source or self.video_path
        if path:
            return str(path.parent)
        recent = self.stored_path("recent_project")
        return str(recent.parent) if recent else ""

    def stored_path(self, key):
        value = self.settings.value(key, "", type=str)
        path = Path(value) if value else None
        return path if path and path.is_file() else None

    def update_project_actions(self):
        recent = self.stored_path("recent_project")
        self.recent_button.setEnabled(recent is not None)
        self.recent_button.setToolTip(str(recent) if recent else "No saved projects yet")
        recovery = self.stored_path("saved_recovery")
        self.recovery_button.setVisible(recovery is not None and recovery != self.recovery_path)
        if recovery:
            self.recovery_button.setToolTip(str(recovery))

    def remember_project(self, path):
        self.settings.setValue("recent_project", str(path))
        self.settings.sync()
        self.update_project_actions()

    def open_recent(self):
        path = self.stored_path("recent_project")
        if path:
            self.open_path(path)

    def open_recovery(self):
        path = self.stored_path("saved_recovery")
        if path:
            self.open_path(path)

    def autosave(self):
        source = self.project_path or self.source or self.video_path
        if not self.dirty or source is None:
            return
        appearance = self.appearance()
        state = (self.cues.copy(), self.video_path, appearance)
        if self.recovery_state == state:
            return
        try:
            if self.recovery_path is None:
                directory = ROOT / "recovery"
                directory.mkdir(exist_ok=True)
                self.recovery_path = directory / f"{uuid4().hex}.wordcaps.json"
            save_project(
                self.recovery_path,
                self.cues,
                self.language,
                self.video_path,
                appearance,
                self.playhead_ms,
                recovery_of=source,
            )
        except OSError as error:
            if not self.recovery_error:
                self.set_status(f"Could not save a recovery copy · {error}")
                self.recovery_error = True
            return
        self.recovery_error = False
        self.recovery_state = state
        self.settings.setValue("saved_recovery", str(self.recovery_path))
        self.settings.sync()
        self.update_project_actions()

    def clear_recovery(self):
        if self.recovery_path is None:
            return
        path = self.recovery_path
        try:
            path.unlink(missing_ok=True)
        except OSError:
            return
        if self.settings.value("saved_recovery", "", type=str) == str(path):
            self.settings.remove("saved_recovery")
            self.settings.sync()
        self.recovery_path = self.recovery_state = None
        self.update_project_actions()

    def can_replace(self):
        if not self.commit():
            return False
        if not self.dirty:
            return True
        buttons = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self,
            "Unsaved changes",
            "Save your edits before leaving?",
            buttons.Save | buttons.Discard | buttons.Cancel,
            buttons.Save,
        )
        if answer == buttons.Discard:
            self.clear_recovery()
            return True
        return answer == buttons.Save and self.save()

    def open_document(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open captions", self.directory(), "Captions (*.srt *.json)"
        )
        if path:
            self.open_path(Path(path))

    def open_path(self, source):
        if not self.can_replace():
            return
        try:
            cues, language = read_cues(source)
            metadata = project_metadata(source)
            linked = project_video(source, metadata) if metadata is not None else None
            if metadata is not None:
                self.detach_video()
            self.load(cues, language, source, allow_empty=metadata is not None)
        except (OSError, ValueError, TypeError, KeyError) as error:
            QMessageBox.critical(self, "Could not open", str(error))
            return
        if metadata is not None:
            origin = metadata.get("recovery_of")
            recovering = isinstance(origin, str) and bool(origin)
            if recovering:
                self.source = Path(origin)
                if source.resolve().is_relative_to((ROOT / "recovery").resolve()):
                    self.recovery_path = source
            else:
                self.project_path = source
                self.remember_project(source)
            self.restore_appearance(metadata.get("appearance"))
            position = metadata.get("playhead_ms", 0)
            position = max(0, position) if isinstance(position, int) else 0
            if cues:
                index = max((i for i, cue in enumerate(cues) if cue.start <= position), default=0)
                self.choose_timeline_cue(index)
            if linked and linked.is_file():
                self.attach(linked, position)
                self.set_status(f"Project opened · {source.name}")
            elif linked:
                self.set_status(f"Could not find {linked.name}. Use Link video to find it.")
            else:
                self.set_status(f"Project opened · {source.name}")
            self.dirty = recovering
            if recovering:
                self.set_status("Edits recovered. Select Save to create a project.")
            self.filename.setText(f"{'Recovery' if recovering else 'Project'} · {self.source.name}")
            self.update_project_actions()
            return
        stem = (
            source.stem.removesuffix(".captioned").removesuffix(".davinci").removesuffix(".editado")
        )
        companion = next(
            (
                source.with_name(stem + ext)
                for ext in VIDEO_SUFFIXES
                if source.with_name(stem + ext).is_file()
            ),
            None,
        )
        if companion:
            self.attach(companion)
            self.dirty = False
        else:
            self.set_status("Captions opened. Link a video to see the preview.")

    def load(self, cues, language, source, *, allow_empty=False):
        if not cues and not allow_empty:
            raise ValueError("The file has no captions.")
        self.loading = True
        self.cues, self.language, self.source = cues, language, source
        self.project_path = None
        self.recovery_path = self.recovery_state = None
        self.active = None
        self.dirty = False
        self.undo_history.clear()
        self.redo_history.clear()
        self.history_group = None
        self.table.setRowCount(len(cues))
        for index in range(len(cues)):
            self.update_row(index)
        self.count.setText(f"{len(cues)} captions")
        self.filename.setText(source.name)
        if not cues:
            self.clear_editor()
        self.loading = False
        if cues:
            self.select_cue(0, 0, -1, 0)
            self.table.selectRow(0)
        else:
            self.seek_to(0)
        self.sync_timeline()
        self.rebuild_renderer()
        self.set_status("Select a caption to edit and seek to its start.")

    def clear_editor(self):
        for field in (self.text, self.start, self.end):
            field.clear()
            field.setEnabled(False)

    def history_state(self):
        return self.cues.copy(), self.active, self.playhead_ms

    def remember(self, group=None):
        now = monotonic()
        if (
            group is None
            or self.history_group is None
            or (self.history_group[0] != group or now - self.history_group[1] > 0.75)
        ):
            self.undo_history.append(self.history_state())
            del self.undo_history[:-100]
        self.history_group = (group, now) if group is not None else None
        self.redo_history.clear()

    def apply_history(self, source, destination, action):
        if not self.commit() or not source:
            return
        destination.append(self.history_state())
        cues, selected, position = source.pop()
        self.history_group = None
        self.update_cues(cues, selected, record=False)
        self.seek_to(position)
        self.set_status(action)

    def undo(self):
        self.apply_history(self.undo_history, self.redo_history, "Change undone.")

    def redo(self):
        self.apply_history(self.redo_history, self.undo_history, "Change redone.")

    def update_cues(self, cues, selected, *, record=True):
        if record:
            self.remember()
        self.loading = True
        self.active = None
        self.cues = cues
        self.dirty = True
        self.table.setRowCount(len(cues))
        for index in range(len(cues)):
            self.update_row(index)
        self.count.setText(f"{len(cues)} captions")
        if not cues:
            self.clear_editor()
        self.loading = False
        if selected is not None and 0 <= selected < len(cues):
            self.select_cue(selected, 0, -1, 0)
            self.table.selectRow(selected)
            self.table.scrollToItem(self.table.item(selected, 0))
        self.sync_timeline()
        self.rebuild_renderer()

    def add_phrase(self):
        if not self.commit():
            return
        if self.source is None and self.video_path is None:
            self.set_status("Open captions or link a video before adding a caption.")
            return
        if self.source is None:
            self.source = self.video_path
        self.player.pause()
        position = self.playhead_ms
        duration = self.player.duration() or max(
            position + 1500, max((cue.end for cue in self.cues), default=0) + 1500
        )
        try:
            start, end = new_cue_slot(self.cues, position, duration)
            cue = Cue(estimate_words("New caption", start, end), [])
            cues, selected = insert_cues(self.cues, [cue], start)
        except ValueError as error:
            self.set_status(str(error))
            return
        self.update_cues(cues, selected)
        self.seek_to(start)
        self.text.setFocus()
        self.text.selectAll()
        self.set_status(f"Caption added at {clock(start)}. Type the caption.")

    def delete_cue(self):
        if self.active is None or not self.commit():
            return
        index, position = self.active, self.playhead_ms
        cues = self.cues[:index] + self.cues[index + 1 :]
        self.update_cues(cues, min(index, len(cues) - 1) if cues else None)
        self.seek_to(position)
        self.set_status("Caption deleted. Press Ctrl + Z to restore it.")

    def copy_cue(self):
        if self.active is None or not self.commit():
            return
        cue = self.cues[self.active]
        mime = QMimeData()
        mime.setText(cue.text)
        mime.setData(
            CUE_MIME,
            json.dumps({"words": cue.words, "lines": cue.lines}, ensure_ascii=False).encode(
                "utf-8"
            ),
        )
        QApplication.clipboard().setMimeData(mime)
        self.set_status("Caption copied. Move the playhead into a gap and press Ctrl + V.")

    def paste_cue(self):
        if self.source is None and self.video_path is None:
            self.set_status("Open captions or link a video before pasting a caption.")
            return
        if not self.commit():
            return
        if self.source is None:
            self.source = self.video_path
        clipboard = QApplication.clipboard().mimeData()
        if clipboard is None or not clipboard.hasText():
            return
        self.player.pause()
        position = self.playhead_ms
        try:
            if clipboard.hasFormat(CUE_MIME):
                data = json.loads(bytes(clipboard.data(CUE_MIME)))
                cue = Cue(
                    [(str(word), int(first), int(last)) for word, first, last in data["words"]],
                    list(data.get("lines", [])),
                )
                if not cue.words or cue.end <= cue.start:
                    raise ValueError("The copied caption has an invalid time range.")
                if (
                    self.player.duration()
                    and position + cue.end - cue.start > self.player.duration()
                ):
                    raise ValueError("The caption does not fit before the end of the video.")
            else:
                text = clipboard.text().strip()
                if not text:
                    return
                limit = self.player.duration() or position + 1500
                start, end = new_cue_slot(self.cues, position, limit)
                cue = Cue(estimate_words(text, start, end), [])
            cues, selected = insert_cues(self.cues, [cue], position)
        except (ValueError, KeyError, TypeError) as error:
            self.set_status(str(error))
            return
        self.update_cues(cues, selected)
        self.set_status(f"Caption pasted at {clock(position)}.")

    def drop_subtitles(self, paths):
        if not self.cues:
            self.open_path(paths[0])
            if not self.cues or len(paths) == 1:
                return
            paths = paths[1:]
        box = QMessageBox(self)
        box.setWindowTitle("Drop captions")
        box.setText("How should the file be added?")
        append = box.addButton("Insert at playhead", QMessageBox.ButtonRole.AcceptRole)
        replace = box.addButton("Open as project", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(append)
        box.exec()
        if box.clickedButton() == replace:
            self.open_path(paths[0])
            return
        if box.clickedButton() != append or not self.commit():
            return
        try:
            position = self.playhead_ms
            merged = self.cues
            total = 0
            for path in paths:
                incoming, _ = read_cues(path)
                if not incoming:
                    raise ValueError(f"{path.name} has no captions.")
                span = max(cue.end for cue in incoming) - min(cue.start for cue in incoming)
                if self.player.duration() and position + span > self.player.duration():
                    raise ValueError(
                        "The captions would extend past the video. Move the playhead back."
                    )
                merged, selected = insert_cues(merged, incoming, position)
                if not total:
                    first = selected
                total += len(incoming)
                position += span
        except (OSError, ValueError, KeyError, TypeError) as error:
            QMessageBox.warning(self, "Could not insert captions", str(error))
            return
        self.update_cues(merged, first)
        self.set_status(f"Added {total} captions at the playhead.")

    def update_row(self, index):
        cue = self.cues[index]
        self.table.setItem(index, 0, QTableWidgetItem(clock(cue.start)))
        self.table.setItem(index, 1, QTableWidgetItem(" ".join(cue.text.split())))

    def draft(self):
        return edit_cue(
            self.edit_base,
            self.text.toPlainText(),
            parse_time(self.start.text()),
            parse_time(self.end.text()),
        )

    def commit(self):
        if self.active is None:
            return True
        try:
            cue = self.draft()
        except (ValueError, OverflowError) as error:
            QMessageBox.warning(self, "Check the caption", str(error))
            return False
        self.apply_cue(cue)
        return True

    def apply_cue(self, cue):
        if cue != self.cues[self.active]:
            self.remember(group=("edit", self.active))
            self.cues[self.active] = cue
            self.dirty = True
            self.update_row(self.active)
            self.sync_timeline()
            self.rebuild_renderer()

    def edit_changed(self):
        if not self.loading and self.active is not None:
            with contextlib.suppress(ValueError, OverflowError):
                self.apply_cue(self.draft())

    def select_cue(self, row, _column, _previous_row, _previous_column, *, seek=True):
        if self.loading or row < 0 or row == self.active:
            return
        if not self.commit():
            self.table.selectRow(self.active)
            return
        self.loading = True
        self.history_group = None
        self.active = row
        cue = self.cues[row]
        self.edit_base = cue
        self.text.setPlainText(cue.text)
        self.start.setText(f"{cue.start / 1000:.3f}")
        self.end.setText(f"{cue.end / 1000:.3f}")
        for field in (self.text, self.start, self.end):
            field.setEnabled(True)
        self.loading = False
        self.sync_timeline()
        if seek:
            self.seek_to(cue.start)

    def choose_transcription(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Transcribe video or audio", self.directory(), VIDEO_FILTER
        )
        if not path or not self.can_replace():
            return
        default_model = "large-v3" if (ROOT / "models" / "ggml-large-v3.bin").is_file() else "base"
        options = TranscriptionDialog(
            Path(path),
            self.settings.value("model", default_model, type=str),
            self.settings.value("language", "es", type=str),
            self,
        )
        result = options.exec()
        model, language = options.model.currentText(), options.language.currentData()
        options.deleteLater()
        if result == QDialog.DialogCode.Accepted:
            self.start_transcription(Path(path), model, language)

    def start_transcription(self, source, model, language):
        self.settings.setValue("model", model)
        self.settings.setValue("language", language)

        def done(result):
            self.load(*result, source)
            self.attach(source)
            self.dirty = True

        self.start_job(
            "Transcribing",
            "Preparing audio and the Whisper model…",
            lambda progress: transcribe_media(source, model, language, progress),
            done,
        )

    def start_job(self, title, detail, function, done, cancel=None):
        self.player.pause()
        dialog = JobDialog(title, detail, self, cancel)
        signals = JobSignals(self)
        self.job = dialog, signals
        signals.update.connect(dialog.update_line)

        def finish(result, failed=False, cancelled=False):
            dialog.running = False
            dialog.accept()
            dialog.deleteLater()
            self.job = None
            signals.deleteLater()
            if cancelled:
                self.set_status("Export canceled. No incomplete file was saved.")
            elif failed:
                QMessageBox.critical(self, title, result)
            else:
                try:
                    done(result)
                except (OSError, ValueError) as error:
                    QMessageBox.critical(self, title, str(error))

        signals.success.connect(finish)
        signals.error.connect(lambda error: finish(error, True))
        signals.cancelled.connect(lambda: finish(None, cancelled=True))

        def worker():
            try:
                result = function(signals.update.emit)
            except ExportCancelled:
                signals.cancelled.emit()
            except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
                signals.error.emit(str(error))
            else:
                signals.success.emit(result)

        dialog.show()
        Thread(target=worker, daemon=True).start()

    def export(self, kind):
        if kind == "json":
            self.save(save_as=True)
            return
        if not self.cues or not self.commit():
            if not self.cues:
                self.set_status("Open or generate captions before exporting.")
            return
        if kind in ("mov", "mp4") and self.video_path is None:
            self.choose_video()
            if self.video_path is None:
                return
        stem = (
            self.source.stem.removesuffix(".captioned")
            .removesuffix(".davinci")
            .removesuffix(".editado")
        )
        suffix, file_filter = {
            "mov": (".karaoke.mov", "QuickTime (*.mov)"),
            "mp4": (".subtitulado.mp4", "Video MP4 (*.mp4)"),
            "srt": (".srt", "Captions (*.srt)"),
            "karaoke": (".davinci.srt", "Captions (*.srt)"),
        }[kind]
        target, _ = QFileDialog.getSaveFileName(
            self, "Export", str(Path(self.directory()) / (stem + suffix)), file_filter
        )
        if not target:
            return
        output = Path(target)
        extension = "." + suffix.rsplit(".", 1)[-1]
        if output.suffix.lower() != extension:
            output = output.with_name(output.name + extension)
        if output.resolve() == self.source.resolve() or (
            self.video_path is not None and output.resolve() == self.video_path.resolve()
        ):
            QMessageBox.warning(
                self, "Choose a different name", "Choose a destination other than the input file."
            )
            return
        if kind in ("mov", "mp4"):
            video, cues, visual = self.video_path, self.cues.copy(), self.style()
            cancel = Event()
            transparent = kind == "mov"
            detail = (
                "Transparent ProRes 4444 · Two CPU encoder threads"
                if transparent
                else "H.264 with burned-in captions · AMD AMF"
            )
            self.start_job(
                f"Exporting {kind.upper()}",
                detail,
                lambda progress: export_video(
                    video, output, cues, visual, progress, cancel, transparent=transparent
                ),
                lambda _: self.set_status(f"Saved to {output}"),
                cancel,
            )
            return
        try:
            content = render_srt(self.cues, self.color if kind == "karaoke" else None)
            output.write_text(content, encoding="utf-8")
        except OSError as error:
            QMessageBox.critical(self, "Could not save", str(error))
            return
        self.set_status(f"Saved to {output}")

    def save(self, _checked=False, *, save_as=False):
        if not (self.cues or self.video_path or self.source):
            self.set_status("Open video or captions to start a project.")
            return False
        if not self.commit():
            return False
        destination = self.project_path
        if destination is None or save_as:
            source = self.source or self.video_path
            stem = source.stem
            for suffix in (".wordcaps", ".captioned", ".davinci", ".editado"):
                stem = stem.removesuffix(suffix)
            default = source.with_name(stem + ".wordcaps.json")
            name, _ = QFileDialog.getSaveFileName(
                self, "Save project", str(destination or default), "Wordcaps project (*.json)"
            )
            if not name:
                return False
            destination = Path(name)
            if destination.suffix.lower() != ".json":
                destination = destination.with_name(destination.name + ".json")
        try:
            save_project(
                destination,
                self.cues,
                self.language,
                self.video_path,
                self.appearance(),
                self.playhead_ms,
            )
        except OSError as error:
            QMessageBox.critical(self, "Could not save the project", str(error))
            return False
        self.project_path = destination
        self.dirty = False
        self.history_group = None
        self.clear_recovery()
        self.remember_project(destination)
        self.filename.setText(f"Project · {destination.name}")
        self.set_status(f"Project saved to {destination}")
        return True

    def dragEnterEvent(self, event):
        if not self.job and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        subtitles = []
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.suffix.lower() in (".json", ".srt"):
                subtitles.append(path)
            elif path.suffix.lower() in VIDEO_SUFFIXES:
                self.attach(path)
        if subtitles:
            self.drop_subtitles(subtitles)
        event.acceptProposedAction()

    def closeEvent(self, event):
        if self.job or not self.can_replace():
            event.ignore()
        else:
            self.player.stop()
            self.edit_timeline.wave_stop.set()
            QApplication.instance().removeEventFilter(self)
            event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(THEME)
    window = Editor()
    window.show()
    sys.exit(app.exec())
