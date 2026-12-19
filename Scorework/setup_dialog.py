"""Model packs and read-only computer checks for the Scorework desktop."""

import html
import json
import shutil
import platform_support as host
from pathlib import Path

import model_store as store
import studio_ui as ui
import requirements_check as check
from PyQt6.QtCore import QProcess, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

HERE = Path(__file__).resolve().parent
STATES = {
    "missing": "Available",
    "incomplete": "Check files",
    "blocked": "Needs setup",
    "ready": "Installed",
}
INK = {"missing": "#a7aec6", "incomplete": "#ffbe8e", "blocked": "#ffbe8e", "ready": "#81e4c3"}
GROUPS = (
    ("Scores and instruments", ("playback", "piano", "song", "stems", "band")),
    ("Lyrics and timing", ("dictionary", "lyrics", "turbo", "reader", "separator", "phones")),
    (
        "Vocals and pronunciation",
        ("studio", "pitch", "guide", "speech", "chiaki", "rvc", "nishiren"),
    ),
    ("Listening checks", ("tone", "review")),
)


def label(text="", style="sub"):
    item = QLabel(text)
    item.setObjectName(style)
    item.setWordWrap(True)
    item.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return item


def button(text, fn, style="ghost"):
    item = QPushButton(text)
    item.setObjectName(style)
    item.setAutoDefault(False)
    item.clicked.connect(fn)
    return item


def require(parent, action, packs):
    """Route nested pages through the desktop's live inventory and installer."""
    current = parent
    while current is not None:
        if hasattr(current, "requestModels"):
            return current.requestModels(parent, action, packs)
        current = current.parentWidget()
    # Standalone widgets can also be hosted without the desktop installer.
    return True


class ModelDialog(QDialog):
    def __init__(self, parent, root, key=None, *, request=None, alternative=None, optional=()):
        super().__init__(parent)
        self.root = root
        self.request = request
        self.optional = frozenset(optional)
        self.use_alternative = False
        self.setWindowTitle("Scorework · Models and setup")
        self.setMinimumSize(720, 470)
        screen = self.screen().availableGeometry()
        self.resize(min(930, screen.width()-48), min(640, screen.height()-60))
        self.proc = None
        self.cancelled = False
        self.rows = {}
        self.setStyleSheet("""
            QDialog { background: #12141b }
            QTreeWidget { background: #1b1e29; border: 1px solid #34394a; border-radius: 12px;
                          padding: 7px; outline: 0; font-size: 13px }
            QTreeWidget:focus { border-color:#8cebcf }\n            QTreeWidget::item { padding: 6px 5px }
            QTreeWidget::item:hover { background: #292e3d }
            QTreeWidget::item:selected { background: #383151; color: #eee8ff }
            QFrame#details { background: #1b1e29; border: 1px solid #34394a; border-radius: 12px }
            QLabel { background: transparent }
            QLabel#category { color: #a7aec6; font-size: 13px }
            QPlainTextEdit { background: #171922; border: 1px solid #34394a; border-radius: 8px;
                             color: #c3ccdd; font: 12px monospace; padding: 4px }
            QScrollArea { background: transparent; border: 0 }
            QScrollArea > QWidget > QWidget { background: transparent }
        """)
        box = QVBoxLayout(self)
        box.setContentsMargins(21, 18, 21, 15)
        box.setSpacing(12)
        top = QHBoxLayout()
        title = label("Install missing models" if request else "Models and setup", "head")
        title.setWordWrap(False)
        top.addWidget(title)
        top.addStretch()
        self.summary = label("", "green")
        top.addWidget(self.summary)
        box.addLayout(top)
        content = QHBoxLayout()
        content.setSpacing(14)
        box.addLayout(content, 1)
        self.list = QTreeWidget()
        self.list.setColumnCount(2)
        self.list.setHeaderHidden(True)
        self.list.setRootIsDecorated(False)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setMinimumWidth(324)
        header = self.list.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 106)
        self.list.setMaximumWidth(360)
        self.list.setAccessibleName("Model packs and setup")
        self.catalog = QWidget()
        library = QVBoxLayout(self.catalog)
        library.setContentsMargins(0, 0, 0, 0)
        self.search = ui.search_field("Search models and tasks…")
        self.search.textChanged.connect(self.filter)
        library.addWidget(self.search)
        library.addWidget(self.list, 1)
        self.no_results = label("No matching packs. Try a shorter search.")
        self.no_results.hide()
        library.addWidget(self.no_results)
        content.addWidget(self.catalog, 4)
        self.add_row("computer", "This computer")
        for group, names in (("Quick setup", tuple(store.WORKFLOWS)), *GROUPS):
            heading = QTreeWidgetItem(self.list, [group.upper()])
            heading.setFirstColumnSpanned(True)
            heading.setFlags(Qt.ItemFlag.NoItemFlags)
            font = heading.font(0)
            font.setBold(True)
            font.setPixelSize(11)
            heading.setFont(0, font)
            for name in names:
                title = (
                    store.WORKFLOWS[name][0]
                    if name in store.WORKFLOWS
                    else store.CATALOG[name]["title"]
                )
                self.add_row(name, title)
        panel = QFrame()
        panel.setObjectName("details")
        body = QVBoxLayout(panel)
        body.setContentsMargins(18, 17, 18, 14)
        body.setSpacing(12)
        content.addWidget(panel, 6)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        words = QVBoxLayout(inner)
        words.setContentsMargins(1, 0, 8, 3)
        words.setSpacing(12)
        self.heading = label("", "head")
        self.meta = label("", "purple")
        self.about = label("")
        self.info = label("")
        self.terms = label("")
        self.terms.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.terms.setOpenExternalLinks(True)
        self.terms.setTextFormat(Qt.TextFormat.RichText)
        for w in (self.heading, self.meta, self.about, self.info, self.terms):
            words.addWidget(w)
        words.addStretch()
        scroll.setWidget(inner)
        self.scroll = scroll
        body.addWidget(scroll, 1)
        self.extras = QCheckBox("Include optional models")
        self.extras.setChecked(True)
        self.extras.setVisible(bool(self.optional))
        self.extras.toggled.connect(self.changed)
        body.addWidget(self.extras)
        self.log = QPlainTextEdit()
        self.log.setAccessibleName("Installation and verification details")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(120)
        self.log.setMaximumHeight(84)
        self.log.hide()
        body.addWidget(self.log)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setMaximumHeight(5)
        self.progress.hide()
        body.addWidget(self.progress)
        actions = QHBoxLayout()
        self.action = button("Install…", self.activate, "primary")
        self.retire = button("Move aside…", self.move_aside)
        self.restore = button("Restore…", self.bring_back)
        self.folder = button("Folder", self.open_folder)
        self.cancel = button("Stop installation" if request else "Cancel", self.stop)
        self.cancel.hide()
        bottom = QHBoxLayout()
        self.refresh = button("Refresh", self.rescan)
        self.done_btn = button("Done", self.accept)
        self.alternative = button(alternative or "", self.continue_without)
        self.alternative.setVisible(bool(alternative))
        if request:
            body.addWidget(label("No recordings are uploaded."))
            bottom.addWidget(self.done_btn)
            bottom.addStretch()
            bottom.addWidget(self.alternative)
            bottom.addWidget(self.action)
            bottom.addWidget(self.cancel)
            # The full model manager owns folder, retirement and restore.
            for w in (self.folder, self.retire, self.restore, self.refresh):
                w.setParent(self)
                w.hide()
        else:
            for w in (self.action, self.folder, self.retire, self.restore, self.cancel):
                actions.addWidget(w)
            actions.addStretch()
            body.addLayout(actions)
            bottom.addWidget(label("Processing stays local. Only installation needs downloads."), 1)
            bottom.addWidget(self.refresh)
            bottom.addWidget(self.done_btn)
            self.alternative.setParent(self)
            self.alternative.hide()
        box.addLayout(bottom)
        self.list.currentItemChanged.connect(self.changed)
        self.rescan()
        self.list.setCurrentItem(self.rows.get(key, self.rows["computer"]))
        if request:
            self.catalog.hide()
            self.summary.hide()
            self.refresh.hide()
            self.setMinimumSize(450, 340)
            self.resize(min(600, screen.width()-48), min(590, screen.height()-65))
            self.setWindowTitle("Models needed · " + request[0])
            self.done_btn.setText("Cancel")
            self.done_btn.clicked.disconnect()
            self.done_btn.clicked.connect(self.reject)
            self.done_btn.setDefault(True)
            self.done_btn.setFocus()
        else:
            self.search.setFocus()

    def continue_without(self):
        self.use_alternative = True
        self.reject()

    def filter(self, text):
        first = group = None
        words = text.casefold().split()
        for i in range(self.list.topLevelItemCount()):
            row = self.list.topLevelItem(i)
            key = row.data(0, Qt.ItemDataRole.UserRole)
            if not key:
                group = row
                row.setHidden(True)
                continue
            description = " ".join((key, row.text(0), row.toolTip(0), group.text(0) if group else ""))
            hidden = not all(word in description.casefold() for word in words)
            row.setHidden(hidden)
            if not hidden:
                if group:
                    group.setHidden(False)
                if first is None:
                    first = row
        self.no_results.setVisible(first is None)
        if first and (not self.list.currentItem() or self.list.currentItem().isHidden()):
            self.list.setCurrentItem(first)
        self.scroll.parentWidget().setVisible(first is not None)

    def requested(self):
        return tuple(k for k in self.request[1] if self.extras.isChecked() or k not in self.optional)

    def request_info(self):
        action, packs = self.request
        missing = [k for k in check.missing(packs, self.data) if self.data["models"][k]["state"] != "blocked"]
        todo = [k for k in missing if k not in self.optional or self.extras.isChecked()]
        extras = [k for k in missing if k in self.optional]
        # If every missing pack is optional, the footer already offers a
        # direct way to skip the whole group.
        self.extras.setVisible(bool(extras) and len(extras) != len(missing))
        if extras:
            size = store.size_text(sum(store.installed_size(k) for k in extras))
            self.extras.setText(f"Include optional models  ·  {size}")
            self.extras.setToolTip("Clear this to continue with the required models only.")
        self.heading.setText(action)
        self.folder.hide()
        if action == "Edit vocals":
            self.about.setText("To change the singing, install these local models. You can edit "
                               "and save the lyrics without downloading anything.")
        else:
            self.about.setText("Review the terms below. Scorework will download the selected files "
                               "and resume this task. Your edits stay open.")
        self.info.setText("")
        self.terms.setText("")
        if not todo:
            self.meta.setText("All required models are ready.")
            self.about.setText("You can continue now.")
            self.action.setText("Continue")
            return
        total_bytes = sum(store.installed_size(k) for k in todo)
        total = store.size_text(total_bytes)
        self.meta.setText(f"{len(todo)} missing pack" + ("s" if len(todo) > 1 else "") +
                          "  ·  " + total + " plus supporting libraries")
        rows = []
        for k in sorted(todo, key=lambda key: key in self.optional):
            pack = store.CATALOG[k]
            prefix = "Optional  ·  " if k in self.optional else ""
            rows.append(f'{prefix}<b>{html.escape(pack["title"])}</b>  ·  {store.size_text(store.installed_size(k))}'
                        f'  ·  <a style="color:#c6acff" href="{html.escape(pack["terms"])}">'
                        f'{html.escape(pack["license"])}</a><br>{html.escape(pack["about"])}')
        self.terms.setText("<br><br>".join(rows))
        self.action.setText("Install and continue")
        problem = next((k for k in todo if self.data["models"][k]["state"] == "incomplete"), None)
        if problem:
            self.info.setText(store.CATALOG[problem]["title"] +
                              " has damaged or incomplete files. Check the files in Models before retrying.")
            self.action.setText("Check files…")
        elif "song" in todo and self.compatibility("song"):
            self.info.setText(self.compatibility("song"))
            self.action.setEnabled(False)
        elif not host.interpreter(self.root).is_file():
            self.info.setText("The audio worker is missing. Run the Scorework installer first.")
            self.action.setEnabled(False)
        else:
            try:
                free = shutil.disk_usage(self.root if self.root.is_dir() else Path.home()).free
            except OSError:
                # The installer also checks space at the actual destination.
                return
            if free < total_bytes:
                self.info.setText(
                    f"Only {store.size_text(free)} free. Make room for {total} and temporary files."
                )
                self.action.setEnabled(False)

    def add_row(self, key, title):
        row = QTreeWidgetItem(self.list, [title, ""])
        row.setData(0, Qt.ItemDataRole.UserRole, key)
        row.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.rows[key] = row

    def key(self):
        item = self.list.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def rescan(self, *_):
        self.data = check.report(self.root)
        self.draw()

    def draw(self):
        ready = 0
        for key, row in self.rows.items():
            if key == "computer":
                missing = check.failures(self.data)
                row.setText(1, "Setup needed" if missing else "Ready")
                row.setForeground(1, QColor(INK["blocked" if missing else "ready"]))
                continue
            if key in store.WORKFLOWS:
                todo = self.todo(key)
                row.setText(1, ("Add " + str(len(todo))) if todo else "Ready")
                row.setForeground(1, QColor(INK["missing" if todo else "ready"]))
                row.setToolTip(0, store.WORKFLOWS[key][1])
                continue
            status = self.data["models"][key]["state"]
            ready += status == "ready"
            row.setText(1, STATES[status])
            row.setForeground(1, QColor(INK[status]))
            row.setToolTip(0, store.CATALOG[key]["about"])
        self.summary.setText(f"{ready} of {len(store.CATALOG)} packs ready")
        self.changed()

    def todo(self, key):
        return [
            k
            for k in store.plan([key])
            if self.data["models"][k]["state"] not in ("ready", "blocked")
        ]

    def compatibility(self, key):
        if "song" not in store.plan([key]):
            return ""
        return " ".join(
            v["fix"]
            for v in self.data["system"].values()
            if not v["ok"] and v["feature"] == "Song lead sheets"
        )

    def problem_pack(self, key):
        return next(
            (
                k
                for k in store.plan([key])
                if k != key and self.data["models"][k]["state"] == "incomplete"
            ),
            None,
        )

    def offer_repair(self, key):
        problem = self.problem_pack(key)
        if problem:
            title = store.CATALOG[problem]["title"]
            self.action.setText("Check files…")
            self.action.setEnabled(True)
            self.terms.setText(f"Check {html.escape(title)} before installing more packs.")

    def workflow(self, key):
        title, about, _ = store.WORKFLOWS[key]
        todo = self.todo(key)
        self.heading.setText(title)
        total_bytes = sum(store.installed_size(k) for k in todo)
        total = store.size_text(total_bytes)
        self.meta.setText(
            f"{len(todo)} packs to add   ·   {total}" if todo else "Ready on this computer"
        )
        self.about.setText((about + "\n\n" + self.compatibility(key)).strip())
        rows = []
        for k in store.plan([key]):
            item = self.data["models"][k]
            pack = store.CATALOG[k]
            label = store.size_text(item["size"]) if k in todo else "Installed"
            color = "#c5afff" if k in todo else "#81e4c3"
            rows.append(
                f"<tr><td>{html.escape(pack['title'])}</td>"
                f'<td align="right" style="color:{color}">{label}</td></tr>'
            )
        self.info.setTextFormat(Qt.TextFormat.RichText)
        self.info.setText('<table width="100%" cellspacing="5">' + "".join(rows) + "</table>")
        if todo:
            disk = self.root if self.root.is_dir() else Path.home()
            free = shutil.disk_usage(disk).free
            if free < total_bytes:
                note = f"Only {store.size_text(free)} free. Make room for the packs and temporary files."
            else:
                note = "Existing packs are reused. Review each license before downloading."
        else:
            note = "All required packs detected. Verify checks their files locally."
        self.terms.setText(note)
        self.verify_action = not todo
        self.action.setText("Install…" if todo else "Verify")
        has_worker = host.interpreter(self.root).is_file()
        self.action.setEnabled(not todo or (has_worker and free >= total_bytes))
        if todo and not has_worker:
            self.terms.setText(f"Run {host.INSTALL} from the source folder first to prepare the worker.")
        self.offer_repair(key)
        self.folder.setVisible(False)

    def changed(self, *_):
        key = self.key()
        if not key:
            return
        if not self.proc:
            self.log.hide()
        self.scroll.verticalScrollBar().setValue(0)
        self.action.setEnabled(not self.proc)
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.retire.setVisible(False)
        self.restore.setVisible(False)
        self.folder.setVisible(True)
        if self.request:
            self.request_info()
            self.info.setVisible(bool(self.info.text()))
            self.terms.setVisible(bool(self.terms.text()))
            return
        if key in store.WORKFLOWS:
            self.workflow(key)
            return
        if key == "computer":
            issues = check.failures(self.data)
            optional = [
                k + " · " + row["fix"]
                for k, row in self.data["system"].items()
                if not row["ok"] and not row["required"]
            ]
            self.heading.setText("This computer")
            self.meta.setText("Setup needed" if issues else "Desktop and worker detected")
            self.about.setText(
                "Select a pack to add a feature. Each pack lists its size, prerequisites and terms. "
                "Use Run checks to test the Python worker and FFmpeg."
            )
            parts = []
            if issues:
                parts += (
                    ["Required"]
                    + issues
                    + [
                        "Run Install.cmd from the source folder to prepare the Windows worker."
                        if host.WINDOWS else
                        "From the source folder run ./install. Use ./install --system to include Ubuntu packages."
                    ]
                )
            if optional:
                parts += ["Optional"] + optional
            if not parts:
                parts += [
                    "System tools detected. Use Single instrument to try a recording, or choose Piano scores or Song lead sheets to install another workflow."
                ]
            self.info.setText("\n\n".join(parts))
            self.terms.setText(
                f"Models live in {self.root / 'models'}." if host.WINDOWS else
                "Models live in ~/.local/share/scorework/models. A standalone SheetSage2 installation can also be used."
            )
            self.action.setText("Run checks")
            self.folder.setEnabled((self.root / "models").exists())
            return
        pack = store.CATALOG[key]
        item = self.data["models"][key]
        todo = self.todo(key)
        self.heading.setText(pack["title"])
        self.meta.setText(
            STATES[item["state"]]
            + "   ·   "
            + store.size_text(item["size"])
            + ("   ·   External installation" if item["external"] else "")
        )
        self.about.setText((pack["about"] + "\n\n" + self.compatibility(key)).strip())
        parts = []
        if pack["requires"]:
            parts.append(
                "Requires " + ", ".join(store.CATALOG[n]["title"] for n in pack["requires"]) + "."
            )
        if item["state"] == "incomplete":
            parts += item["issues"][:3] + [
                "Check the folder before reinstalling. Existing files are protected."
            ]
        elif todo:
            parts.append("To add  ·  " + ", ".join(store.CATALOG[n]["title"] for n in todo))
            parts.append(
                "Approximate size  ·  "
                + store.size_text(sum(store.installed_size(n) for n in todo))
            )
            if not host.interpreter(self.root).is_file():
                parts.append(f"Run {host.INSTALL} from the source folder to prepare the worker first.")
        else:
            parts.append(
                f"{len(pack['files'])} catalogued files. Verify checks their SHA-256 hashes offline."
            )
            uses = [w[0] for w in store.WORKFLOWS.values() if key in store.plan(w[2])]
            if uses:
                parts.append("Used by  ·  " + ", ".join(uses))
        self.info.setText("\n\n".join(parts))
        self.terms.setText(
            html.escape(pack["license"])
            + f'<br><a style="color:#c6acff" href="{pack["terms"]}">Source and terms ↗</a>'
        )
        verify = not todo or item["state"] == "incomplete"
        self.verify_action = verify
        self.action.setText("Verify" if verify else "Install…")
        self.action.setEnabled(verify or host.interpreter(self.root).is_file())
        self.offer_repair(key)
        self.folder.setEnabled(item["state"] != "missing")
        self.retire.setVisible(item["managed"] and not item["external"])
        if item["state"] == "missing" and store.saved_pack(self.root, key):
            self.restore.show()
            self.folder.hide()
            self.info.setText(
                self.info.text()
                + "\n\nA local copy is available. Restore checks it and uses it offline."
            )

    def open_folder(self):
        key = self.key()
        if key == "computer":
            path = self.root / "models"
        else:
            path = store.location(self.root, key) / store.roots(key)[0]
            if not path.is_dir():
                path = path.parent
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def activate(self):
        if self.request:
            todo = [k for k in check.missing(self.requested(), self.data) if self.data["models"][k]["state"] != "blocked"]
            problem = next((k for k in todo if self.data["models"][k]["state"] == "incomplete"), None)
            if problem:
                repair = ModelDialog(self, self.root, problem)
                repair.exec()
                repair.deleteLater()
                self.rescan()
            elif todo:
                self.run(["--models", ",".join(todo)])
            else:
                self.accept()
            return
        key = self.key()
        if key == "computer":
            self.run(["--doctor", "--json"])
            return
        problem = self.problem_pack(key)
        if problem:
            self.list.setCurrentItem(self.rows[problem])
            return
        if self.verify_action:
            self.run(["--verify", key, "--json"])
            return
        names = self.todo(key)
        rows = [
            f"<b>{html.escape(store.CATALOG[k]['title'])}</b> · "
            f'<a style="color:#c6acff" href="{store.CATALOG[k]["terms"]}">'
            f"{html.escape(store.CATALOG[k]['license'])}</a>"
            for k in names
        ]
        total = store.size_text(sum(store.installed_size(k) for k in names))
        if len(rows) > 7:
            review = QDialog(self)
            review.setWindowTitle("Review model downloads")
            review.resize(620, 550)
            layout = QVBoxLayout(review)
            layout.setContentsMargins(22, 20, 22, 20)
            layout.setSpacing(12)
            layout.addWidget(label(f"Download {len(names)} packs  ·  {total}", "head"))
            layout.addWidget(label("Allow extra space for supporting libraries. Review the terms "
                                   "for each selected pack. No recordings are uploaded."))
            area = QScrollArea()
            area.setWidgetResizable(True)
            terms = label("<br><br>".join(rows))
            terms.setTextFormat(Qt.TextFormat.RichText)
            terms.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            terms.setOpenExternalLinks(True)
            area.setWidget(terms)
            layout.addWidget(area, 1)
            actions = QHBoxLayout()
            actions.addStretch()
            cancel = button("Cancel", review.reject)
            cancel.setDefault(True)
            actions.addWidget(cancel)
            actions.addWidget(button("Download", review.accept, "primary"))
            layout.addLayout(actions)
            if review.exec() == QDialog.DialogCode.Accepted:
                self.run(["--models", key])
            return
        box = QMessageBox(self)
        box.setWindowTitle("Install local models")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(
            f"Download about {total} plus any supporting libraries?<br><br>"
            + "<br><br>".join(rows)
            + "<br><br>Review the terms for each pack. No recordings are uploaded."
        )
        yes = box.addButton("Download", QMessageBox.ButtonRole.AcceptRole)
        no = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(no)
        box.exec()
        if box.clickedButton() is yes:
            self.run(["--models", key])

    def move_aside(self):
        key = self.key()
        answer = QMessageBox.question(
            self,
            "Move this pack aside?",
            f"{store.CATALOG[key]['title']} will move to the retired folder. "
            "You can recover the files there. This does not free disk space or change saved songs.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.run(["--retire", key])

    def bring_back(self):
        key = self.key()
        answer = QMessageBox.question(
            self,
            "Restore saved pack?",
            f"Verify and restore the last saved copy of {store.CATALOG[key]['title']}? "
            "No files will be downloaded or overwritten.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.run(["--restore", key])

    def busy(self, active):
        for w in (
            self.list,
            self.search,
            self.alternative,
            self.extras,
            self.refresh,
            self.done_btn,
            self.action,
            self.folder,
            self.retire,
            self.restore,
        ):
            w.setEnabled(not active)
        self.progress.setVisible(active)
        if self.request:
            self.done_btn.setVisible(not active)
            self.action.setVisible(not active)
            self.alternative.setVisible(not active and bool(self.alternative.text()))
        self.cancel.setVisible(active)
        self.cancel.setEnabled(active)
        if self.request:
            if active:
                self.cancel.setText("Stop installation")
                self.cancel.setFocus()
            else:
                self.done_btn.setFocus()

    def run(self, args):
        if self.proc:
            return
        self.cancelled = False
        self.verifying = args[0] == "--verify"
        self.raw = bytearray()
        self.diagnostic = "--doctor" in args
        status = "Checking this computer…" if self.diagnostic else "Starting…"
        self.log.setPlainText("Verifying local files…" if self.verifying else status)
        self.log.show()
        self.busy(True)
        self.proc = p = QProcess(self)
        p.readyReadStandardOutput.connect(self.read)
        p.readyReadStandardError.connect(self.read)
        p.finished.connect(self.finished)
        host.start_group(
            p, host.interpreter(self.root) if host.WINDOWS else "/usr/bin/python3",
            ["-I", "-B", "-u", str(HERE / "setup_cli.py"), *args],
        )
        if not p.waitForStarted(2000) and self.proc:
            self.log.appendPlainText(p.errorString())
            self.finished(1)

    def read(self):
        if not self.proc:
            return
        output = bytes(self.proc.readAllStandardOutput())
        errors = bytes(self.proc.readAllStandardError())
        if self.diagnostic or self.verifying:
            self.raw.extend(output)
            output = b""
        text = (output + errors).decode(errors="replace").strip()
        if text:
            self.log.appendPlainText(text)

    def finished(self, code, *_):
        if not self.proc:
            return
        self.read()
        p, self.proc = self.proc, None
        p.deleteLater()
        self.busy(False)
        if self.diagnostic and not self.cancelled:
            try:
                self.data = json.loads(self.raw)
                self.data["models"] = store.inventory(self.root)
                self.draw()
                self.log.setPlainText(check.summary(self.data))
            except (ValueError, KeyError):
                self.rescan()
                self.log.appendPlainText("Could not read the computer check.")
        else:
            if self.verifying and not self.cancelled:
                try:
                    for key, item in json.loads(self.raw).items():
                        issues = item["issues"]
                        store.remember_verification(self.root, key, issues)
                        message = "; ".join(issues[:3]) if issues else "Verified " + key
                        self.log.appendPlainText(message)
                except (ValueError, KeyError, TypeError, AttributeError):
                    self.log.appendPlainText("Could not read the file check.")
            self.rescan()
        if self.request:
            if not code and not self.cancelled and not check.missing(self.requested(), self.data):
                self.accept()
                return
            if self.action.text() == "Install and continue":
                self.action.setText("Retry installation")
                self.about.setText(
                    ("Installation stopped." if self.cancelled else "Installation didn’t finish.")
                    + " Your work is still open. Retry to install the remaining files."
                )
        if self.cancelled:
            self.log.appendPlainText("Cancelled. Completed packs stay available.")
        elif code:
            if self.verifying:
                self.meta.setText("Verification failed  ·  Check the files below")
                self.rows[self.key()].setText(1, "Check files")
                self.rows[self.key()].setForeground(1, QColor(INK["incomplete"]))
            self.log.appendPlainText("Check the messages above.")
        self.log.show()

    def stop(self):
        if not self.proc:
            return
        self.cancelled = True
        self.cancel.setEnabled(False)
        if self.request:
            self.cancel.setText("Stopping…")
        p = self.proc
        pid = p.processId()
        if not pid:
            return
        host.stop_group(p)

        def force():
            if self.proc is p and p.state() != QProcess.ProcessState.NotRunning:
                host.stop_group(p, force=True)

        QTimer.singleShot(5000, force)

    def reject(self):
        if self.proc:
            self.stop()
        else:
            super().reject()

    def closeEvent(self, event):
        if self.proc:
            event.ignore()
            self.stop()
        else:
            super().closeEvent(event)
