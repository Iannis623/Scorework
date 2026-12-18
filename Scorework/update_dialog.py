"""Check releases on request. Only an explicit restart hands off to the installer."""

from pathlib import Path

from PyQt6.QtCore import QProcess, QThread, QUrl, Qt, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QDialog, QHBoxLayout, QPlainTextEdit, QProgressBar, QVBoxLayout,
)

import releases
from setup_dialog import button, label
from model_store import size_text


class Fetch(QThread):
    progress = pyqtSignal(int)

    def __init__(self, parent, release, root):
        super().__init__(parent)
        self.release = release
        self.root = root
        self.result = None
        self.error = ""

    def run(self):
        try:
            if self.release:
                self.result = releases.download(
                    self.release, self.root, self.progress.emit, self.isInterruptionRequested
                )
            else:
                self.result = releases.latest()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class UpdateDialog(QDialog):
    def __init__(self, parent, root, prepare):
        super().__init__(parent)
        self.root = Path(root)
        self.prepare = prepare
        self.info = self.path = self.task = None
        self.cancelling = False
        self.setWindowTitle("Scorework · Updates")
        self.resize(555, 394)
        self.setStyleSheet("""
            QDialog { background: #151721 }
            QPlainTextEdit { background: #1b1e29; border: 1px solid #34394a; border-radius: 10px;
                             color: #d3d8e9; padding: 10px }
            QLabel#status { color: #81e4c3; font-size: 16px; font-weight: 600 }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(23, 21, 23, 20)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("Software updates", "head"))
        top.addStretch()
        top.addWidget(label("Installed   v" + releases.VERSION, "purple"))
        layout.addLayout(top)
        self.status = label("", "status")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.notes = QPlainTextEdit()
        self.notes.setAccessibleName("Release notes")
        self.notes.setReadOnly(True)
        self.notes.hide()
        layout.addWidget(self.notes, 1)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Installer download")
        self.progress.setMaximumHeight(7)
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)
        layout.addStretch()
        self.detail = label("", "sub")
        self.detail.setTextFormat(Qt.TextFormat.PlainText)
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        actions = QHBoxLayout()
        self.website = button("Release page", self.open_page)
        self.close_btn = button("Close", self.reject)
        self.action = button("Check again", self.activate, "primary")
        actions.addWidget(self.website)
        actions.addStretch()
        actions.addWidget(self.close_btn)
        actions.addWidget(self.action)
        layout.addLayout(actions)
        self.close_btn.setDefault(True)
        self.action.setAutoDefault(False)
        self.website.setAutoDefault(False)

    def open_page(self):
        page = self.info.page if self.info else releases.RELEASES
        QDesktopServices.openUrl(QUrl(page))

    def activate(self):
        if self.task:
            return
        if self.path is not None:
            self.restart()
            return
        update = self.info if self.info and self.info.newer and self.info.size else None
        self.progress.setRange(0, update.size if update else 0)
        self.progress.setValue(0)
        self.progress.show()
        self.close_btn.setText("Cancel")
        self.action.setEnabled(False)
        if update:
            self.status.setText(f"Downloading Scorework {update.version}…")
            self.detail.setText("Checking the installer against GitHub’s SHA-256 before use.")
        else:
            self.info = None
            self.notes.hide()
            self.status.setText("Checking GitHub Releases…")
            self.detail.setText("Only public release information is requested. No music or project data is sent.")
        self.task = Fetch(self, update, self.root / "updates")
        self.task.progress.connect(self.progress.setValue)
        self.task.finished.connect(self.finished_fetch)
        self.task.start()

    def finished_fetch(self):
        job, self.task = self.task, None
        job.deleteLater()
        self.progress.hide()
        self.close_btn.setText("Close")
        self.close_btn.setEnabled(True)
        self.action.setEnabled(True)
        if self.cancelling:
            if isinstance(job.result, Path):
                self.path = job.result
            self.reject()
            return
        if job.error:
            self.status.setText("Download stopped" if job.release else "Couldn’t check for updates")
            self.detail.setText(job.error[:350] + "\nYou can keep working offline.")
            self.action.setText("Try again")
            return
        if job.release:
            self.path = job.result
            self.status.setText(f"Scorework {self.info.version} is ready to install.")
            self.detail.setText(
                "SHA-256 verified. Scorework will save the sheet, close and reopen after setup. "
                "Close any other Scorework windows first."
            )
            self.action.setText("Install and restart")
            return
        info = self.info = job.result
        summary = info.notes.split("<!-- downloads -->", 1)[0].strip()
        self.notes.setPlainText(summary.replace("\n- ", "\n• "))
        self.notes.setVisible(bool(summary))
        self.action.setText("Check again")
        if not info.newer:
            self.status.setText("You’re up to date.")
            self.detail.setText("Latest public release   v" + info.version + "   ·   Checked on request")
        elif not info.size:
            self.status.setText(f"Scorework {info.version} is available.")
            self.detail.setText("The installer for this computer is missing. Check the release page or try again later.")
        else:
            self.status.setText(f"Scorework {info.version} is available.")
            self.detail.setText(
                "Your sessions, settings and model packs are kept. Setup may download updated dependencies."
            )
            self.action.setText("Download  ·  " + size_text(info.size))

    def restart(self):
        if not self.prepare():
            self.detail.setText("Finish running jobs and save your sheet before restarting.")
            return
        try:
            program, args = releases.command(self.info, self.path)
            ok, _ = QProcess.startDetached(program, args, str(self.root))
            if not ok:
                raise RuntimeError("The installer could not start. Check the release page.")
        except (OSError, RuntimeError, ValueError) as exc:
            self.detail.setText(str(exc))
            self.discard()
            self.action.setText("Download again")
            return
        # The detached installer still needs this file while the desktop closes.
        self.accept()

    def discard(self):
        if self.path:
            try:
                self.path.unlink(missing_ok=True)
                self.path.parent.rmdir()
            except OSError:
                pass
            self.path = None

    def reject(self):
        if self.task:
            self.cancelling = True
            self.task.requestInterruption()
            self.status.setText("Cancelling…")
            self.close_btn.setEnabled(False)
            return
        self.discard()
        super().reject()
