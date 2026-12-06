"""Windows smoke tests for the interactive model downloader."""

import sys

import pytest
import wordcaps_qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from wordcaps_qt import TranscriptionDialog


@pytest.mark.parametrize("success", [True, False])
def test_transcription_is_locked_until_a_model_is_downloaded(monkeypatch, tmp_path, success):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(wordcaps_qt, "ROOT", tmp_path)
    models = tmp_path / "models"
    models.mkdir()
    (models / "ggml-base.bin").touch()
    dialog = TranscriptionDialog(tmp_path / "clip.mp4", "base", "es", None)
    dialog.show()
    try:
        assert dialog.launch.isEnabled()
        assert not dialog.download.isVisible()
        dialog.model.setCurrentText("large-v3")
        assert dialog.download.isVisible()
        assert not dialog.launch.isEnabled()

        script = (
            "from pathlib import Path; import os,time; "
            "print(' 42%', flush=True); time.sleep(.65); "
            + (
                "(Path(os.environ['WORDCAPS_MODELS'])/'ggml-large-v3.bin').touch()"
                if success
                else "raise SystemExit('wordcaps: download interrupted')"
            )
        )
        monkeypatch.setattr(dialog, "download_command", lambda: (sys.executable, ["-c", script]))
        dialog.download.click()
        assert dialog.downloading
        assert dialog.progress.isVisible()
        assert not dialog.launch.isEnabled()
        elapsed = 0
        while dialog.progress.value() != 42 and elapsed < 4000:
            QTest.qWait(20)
            elapsed += 20
        assert dialog.progress.value() == 42
        assert not dialog.launch.isEnabled()

        elapsed = 0
        while dialog.downloading and elapsed < 4000:
            QTest.qWait(20)
            elapsed += 20
        assert not dialog.downloading
        assert dialog.launch.isEnabled() == success
        assert dialog.download.isVisible() != success
        if not success:
            assert "download interrupted" in dialog.detail.text()
    finally:
        if dialog.process.state() != dialog.process.ProcessState.NotRunning:
            dialog.process.kill()
            dialog.process.waitForFinished()
        dialog.close()
        app.processEvents()
