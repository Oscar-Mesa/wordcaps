"""Desktop timeline editing interactions."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton
from wordcaps_editor_core import Cue, estimate_words
from wordcaps_qt import CaptionEditDialog, Editor


def test_caption_shortcut_and_timeline_double_click(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = Editor()
    window.show()
    window.activateWindow()
    app.processEvents()
    try:
        first = Cue(estimate_words("First caption", 0, 500), [])
        window.load([first], "en", tmp_path / "captions.json")
        window.seek_to(900)
        window.table.setFocus()
        QTest.keyClick(window.table, Qt.Key.Key_A)
        assert len(window.cues) == 2 and window.cues[1].start == 900

        window.text.selectAll()
        QTest.keyClick(window.text, Qt.Key.Key_A)
        assert window.text.toPlainText() == "a"
        assert len(window.cues) == 2

        canvas = window.edit_timeline.canvas
        point = canvas.clip_rect(first.start, first.end).center().toPoint()
        opened = []

        def cancel_popup():
            popup = app.activeModalWidget()
            if not isinstance(popup, CaptionEditDialog):
                if popup is not None:
                    popup.reject()
                return
            opened.append((popup.findChildren(QLabel), popup.findChildren(QPushButton)))
            popup.text.setPlainText("Discard this caption")
            QTest.keyClick(popup.text, Qt.Key.Key_Escape)

        QTimer.singleShot(50, cancel_popup)
        QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=point)
        assert opened == [([], [])]
        assert window.cues[0] == first
        opened.clear()

        def save_popup():
            popup = app.activeModalWidget()
            if not isinstance(popup, CaptionEditDialog):
                if popup is not None:
                    popup.reject()
                return
            opened.append(popup.text.toPlainText())
            popup.text.setPlainText("Edited caption")
            QTest.keyClick(popup.text, Qt.Key.Key_Return)

        QTimer.singleShot(50, save_popup)
        QTest.mouseDClick(canvas, Qt.MouseButton.LeftButton, pos=point)
        assert opened == ["First caption"]
        assert window.cues[0].text == "Edited caption"
        assert window.cues[0].words[1][1:] == first.words[1][1:]
        assert window.cues[0].start == 0 and window.cues[0].end == 500
        window.undo()
        assert window.cues[0] == first
    finally:
        window.dirty = False
        window.close()
