"""Entry point of the Linux installer and the Debian first-run launcher."""

import argparse
import io
import os
import platform
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


HOME = Path.home()
APP = HOME / ".local/share/scorework/app"
PY = "/usr/bin/python3"


def launch(files):
    os.execv(PY, [PY, "-I", "-B", str(APP / "scorework"), *files])


def ready(version):
    try:
        stored = (APP / "version.txt").read_text(encoding="ascii").strip()
        current = tuple(map(int, stored.split(".")))
        return (
            current >= tuple(map(int, version.split("."))) and (APP / "scorework").is_file()
            and (APP.parent / "env/bin/python").is_file()
        )
    except (OSError, ValueError):
        return False


def packages(names):
    """Elevate only the distro package manager. Never run this archive as root."""
    apt = "/usr/bin/apt-get"
    if not Path(apt).is_file():
        return  # Non-apt systems with the prerequisites can still use the per-user installer.
    status = subprocess.run(
        ["/usr/bin/dpkg-query", "-W", "-f=${Package}\t${Architecture}\t${db:Status-Status}\n", *names],
        capture_output=True, text=True, check=False,
    )
    installed = {
        row[0] for line in status.stdout.splitlines()
        if len(row := line.split("\t")) == 3 and row[1] in ("all", "amd64") and row[2] == "installed"
    }
    if set(names) <= installed:
        return
    helper = "/usr/bin/sudo" if sys.stdin and sys.stdin.isatty() else "/usr/bin/pkexec"
    if not Path(helper).is_file():
        raise RuntimeError("Open the Scorework .deb with your software center to install system libraries.")
    print("System libraries are needed. Authorize your package manager to continue.", flush=True)
    job = subprocess.run([helper, apt, "install", "-y", "--no-remove", *names], check=False)
    if job.returncode:
        raise RuntimeError("System packages were not installed. Open the .deb with your software center or try again.")


def window(source, version, automatic):
    from PyQt6.QtCore import QProcess, QTimer, Qt
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import (
        QApplication, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar,
        QPushButton, QVBoxLayout,
    )

    class Setup(QDialog):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Scorework setup")
            self.resize(550, 325)
            body = QVBoxLayout(self)
            body.setSpacing(15)
            body.setContentsMargins(26, 24, 26, 24)
            head = QHBoxLayout()
            logo = QLabel()
            logo.setPixmap(app.windowIcon().pixmap(43, 43))
            head.addWidget(logo)
            head.addSpacing(8)
            name = QLabel("Scorework")
            name.setStyleSheet("font-size:25px;font-weight:600")
            head.addWidget(name)
            head.addStretch()
            head.addWidget(QLabel(f"v{version}   ·   Linux x64"))
            body.addLayout(head)
            self.title = QLabel("Set up local transcription and playback")
            self.title.setWordWrap(True)
            self.title.setStyleSheet("font-size:17px;font-weight:600;color:#c5afff")
            body.addWidget(self.title)
            self.subtitle = QLabel(
                "Setup downloads the audio engine and playback sounds. Allow 4 GiB of free space "
                "for the base install. Existing projects and model packs are kept.\n\n"
                "Add piano, song and voice models later in Models."
            )
            self.subtitle.setWordWrap(True)
            self.subtitle.setTextFormat(Qt.TextFormat.PlainText)
            self.subtitle.setMinimumHeight(72)
            body.addWidget(self.subtitle)
            self.bar = QProgressBar()
            self.bar.setRange(0, 0)
            self.bar.setTextVisible(False)
            self.bar.setFixedHeight(6)
            self.bar.hide()
            body.addWidget(self.bar)
            self.log = QPlainTextEdit()
            self.log.setReadOnly(True)
            self.log.setMaximumBlockCount(250)
            self.log.setAccessibleName("Setup details")
            self.log.hide()
            body.addWidget(self.log, 1)
            body.addStretch()
            row = QHBoxLayout()
            self.more = QPushButton("Show details")
            self.more.setAutoDefault(False)
            self.more.setCheckable(True)
            self.more.toggled.connect(self.toggle)
            self.more.hide()
            row.addWidget(self.more)
            row.addStretch()
            self.cancel = QPushButton("Cancel")
            self.cancel.setAutoDefault(False)
            self.cancel.clicked.connect(self.reject)
            row.addWidget(self.cancel)
            self.go = QPushButton("Install and open")
            self.go.setObjectName("primary")
            self.go.setDefault(True)
            self.go.clicked.connect(self.install)
            row.addWidget(self.go)
            body.addLayout(row)
            self.proc = QProcess(self)
            self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            self.proc.readyReadStandardOutput.connect(self.read)
            self.proc.finished.connect(self.finished_setup)
            self.proc.errorOccurred.connect(self.error)
            self.stopping = False
            if automatic:
                QTimer.singleShot(0, self.install)

        def toggle(self, show):
            self.log.setVisible(show)
            self.more.setText("Hide details" if show else "Show details")
            self.resize(self.width(), 520 if show else 325)

        def install(self):
            if self.proc.state() != QProcess.ProcessState.NotRunning:
                return
            self.stopping = False
            self.title.setText("Setting up Scorework…")
            self.subtitle.setText("Checking this computer and any existing installation…")
            self.more.show()
            self.bar.show()
            self.go.hide()
            self.cancel.setText("Cancel")
            self.log.clear()
            self.proc.start(PY, ["-I", "-B", "-u", str(source / "install"), "--release"])

        def error(self, kind):
            if kind == QProcess.ProcessError.FailedToStart:
                self.log.appendPlainText(self.proc.errorString())
                self.finished_setup(1)

        def read(self):
            chunk = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace").strip()
            if chunk:
                self.log.appendPlainText(chunk)
                if not self.stopping:
                    text = chunk.splitlines()[-1].strip()
                    if text.startswith("+") or len(text) > 105:
                        text = "Preparing the local runtime and audio libraries…"
                    self.subtitle.setText(text)

        def finished_setup(self, code, status=QProcess.ExitStatus.NormalExit):
            self.read()
            if self.stopping:
                super().reject()
            elif status == QProcess.ExitStatus.NormalExit and code == 0:
                self.accept()
            else:
                self.title.setText("Setup couldn’t finish")
                self.subtitle.setText("Check the last message below. Fix the problem and choose Try again.")
                self.more.setChecked(True)
                self.bar.hide()
                self.cancel.setText("Close")
                self.go.setText("Try again")
                self.go.show()

        def reject(self):
            if self.proc.state() == QProcess.ProcessState.NotRunning:
                return super().reject()
            self.stopping = True
            self.cancel.setEnabled(False)
            self.title.setText("Cancelling setup…")
            self.proc.terminate()

    app = QApplication(["Scorework"])
    app.setStyle("Fusion")
    app.setWindowIcon(QIcon(str(source / "Scorework/scorework.svg")))
    app.setStyleSheet("""
        QWidget {background:#151721;color:#eff0fa;font-size:14px}
        QPushButton {border-radius:8px;background:#282c3a;border:1px solid #3c4359;padding:9px 14px}
        QPushButton:hover {background:#383d53}
        QPushButton#primary {background:#b9a2ff;color:#211934;font-weight:600}
        QPushButton#primary:hover {background:#ccbcff}
        QProgressBar {background:#292c3d;border:0;border-radius:3px}
        QProgressBar::chunk {background:#80e3c2;border-radius:3px}
        QPlainTextEdit {background:#101119;color:#bec6df;font:12px monospace;border:0;padding:7px}
    """)
    return Setup().exec() == QDialog.DialogCode.Accepted


def main():
    parser = argparse.ArgumentParser(description="Install Scorework for this Linux desktop.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--install-only", action="store_true", help="Use the terminal and do not open Scorework")
    modes.add_argument("--dry-run", action="store_true", help="Preview the setup without downloads or changes")
    modes.add_argument("--update", action="store_true", help="Upgrade and reopen after confirmation in Scorework")
    modes.add_argument("--launch", nargs=argparse.REMAINDER, help="Debian desktop launcher")
    args = parser.parse_args()
    if os.geteuid() == 0:
        raise RuntimeError("Run as your regular user. Only system packages need administrator rights.")
    if platform.machine() != "x86_64" or sys.version_info < (3, 10):
        raise RuntimeError("Use x86-64 Linux with Python 3.10 or later.")
    with zipfile.ZipFile(sys.argv[0]) as bundle:
        version = bundle.read("version.txt").decode("ascii").strip()
        if args.launch is not None and ready(version):
            launch(args.launch)
        names = bundle.read("packages.txt").decode("ascii").split()
        if args.dry_run:
            print("Scorework", version, "· system packages on Ubuntu:", " ".join(names))
            print("Private audio runtime, playback sounds and desktop launcher under", HOME)
            return 0
        packages(names)
        source_zip = bundle.read("source.zip")
    with tempfile.TemporaryDirectory(prefix="scorework-setup-") as work:
        with zipfile.ZipFile(io.BytesIO(source_zip)) as archive:
            archive.extractall(work)
        source = Path(work) / ("Scorework-" + version)
        if args.install_only:
            return subprocess.call([PY, "-I", "-B", "-u", source / "install", "--release"])
        if not window(source, version, args.update or args.launch is not None):
            return 1
    launch(args.launch or [])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ImportError, zipfile.BadZipFile) as exc:
        print(f"Scorework setup failed. {exc}", file=sys.stderr)
        if not sys.stderr or not sys.stderr.isatty():
            for tool in ("/usr/bin/kdialog", "/usr/bin/zenity"):
                if Path(tool).is_file():
                    flag = ["--error"] if tool.endswith("kdialog") else ["--error", "--text"]
                    subprocess.run([tool, *flag, str(exc)], check=False)
                    break
        sys.exit(1)
