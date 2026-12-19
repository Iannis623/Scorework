"""Stop must cancel the nested decoder and remove its working audio."""

import os
from pathlib import Path
import sys
import tempfile
import traceback
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PyQt6.QtCore import QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Scorework"))
import word_dialog


def check(root):
    app = QApplication([])
    parent = QWidget()
    voice = root / "vocals.flac"
    voice.touch()
    reader = root / "fake_reader.py"
    # Simulate the worker and audio.cpp without installing either model.
    reader.write_text("""
import subprocess, sys
from pathlib import Path
if sys.platform == "win32":
    sys.path.insert(0, APP_DIR)
    import windows_worker
    windows_worker.offline_worker()
subprocess.run([sys.executable, "-c", '''
import sys, tempfile, time
from pathlib import Path
root = Path(sys.argv[1])
clip = Path(tempfile.mkdtemp()) / "part.wav"
clip.touch()
(root / "started").write_text(str(clip), encoding="utf-8")
time.sleep(1.0)
(root / "finished").touch()
''', str(Path(__file__).parent)])
""".replace("APP_DIR", repr(str(Path(word_dialog.__file__).parent))), encoding="utf-8")
    errors = []

    def stop():
        dlg = app.activeModalWidget()
        try:
            button = next(b for b in dlg.findChildren(QPushButton) if b.text() == "Transcribe vocals")
            button.click()
            started = root / "started"
            for _ in range(250):
                if started.is_file() and started.stat().st_size:
                    break
                QTest.qWait(20)
            part = Path(started.read_text(encoding="utf-8"))
            assert part.is_file() and button.text() == "Stop transcription"
            button.click()
            QTest.qWait(1200)
            assert not (root / "finished").exists()
            assert not part.exists() and button.text() == "Transcribe vocals"
        except Exception:
            errors.append(traceback.format_exc())
        finally:
            dlg.reject()

    with patch.object(word_dialog.word_listen, "__file__", str(reader)):
        QTimer.singleShot(60, stop)
        word_dialog.compare(parent, "[00:00.00]Test", voice=voice, interpreter=sys.executable,
                            app=root, backend="vulkan")
    assert not errors, errors


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="Scorework café ") as name:
        check(Path(name))
    print("Nested decoder cancellation and scratch audio cleanup passed")
