"""Model packs and read-only computer checks for the Scorework desktop."""

import html
import json
import shutil
import platform_support as host
from pathlib import Path

import model_store as store
import model_removal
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
        self.changing_files = False
        self.rows = {}
        self.saved = {}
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
            QPushButton#remove { color:#ffb6ae; background: transparent; border-color:#694447 }
            QPushButton#remove:hover { background:#472f37; border-color:#eb958b }
            QPushButton#remove:disabled { color:#868ca2; border-color:#353746 }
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
        self.summary.setWordWrap(False)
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
        filters = QHBoxLayout()
        self.search = ui.search_field("Search models…", "Search models and tasks")
        self.search.textChanged.connect(self.filter)
        filters.addWidget(self.search, 1)
        self.on_disk = QCheckBox("On disk")
        self.on_disk.setToolTip("Show packs with local files or a saved copy, with model sizes")
        self.on_disk.toggled.connect(self.draw)
        filters.addWidget(self.on_disk)
        library.addLayout(filters)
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
        self.copy_info = label()
        words.addWidget(self.copy_info)
        copies = QHBoxLayout()
        self.verify_all = button(
            "Verify installed models", lambda: self.run(["--verify", "all", "--json"])
        )
        self.verify_all.setToolTip(
            "Check installed models and their requirements offline. No files are downloaded."
        )
        copies.addWidget(self.verify_all)
        self.repair = button("Repair…", self.repair_pack)
        self.repair.setToolTip("Verify this pack and fetch replacements for damaged or missing files.")
        self.retire = button("Move aside…", self.move_aside)
        self.retire.setToolTip("Keep this pack for offline recovery. Uses the same disk space.")
        self.restore = button("Restore…", self.bring_back)
        self.delete_saved = button("Delete saved copy…", lambda: self.remove_pack(saved=True))
        for w in (self.repair, self.retire, self.restore, self.delete_saved):
            copies.addWidget(w)
        copies.addStretch()
        words.addLayout(copies)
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
        self.log.setAccessibleName("Model management details")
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
        self.remove = button("Remove…", self.remove_pack, "remove")
        self.remove.setToolTip("Permanently remove this model to free disk space")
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
            for w in (self.folder, self.remove, self.refresh):
                w.setParent(self)
                w.hide()
        else:
            for w in (self.action, self.folder, self.cancel):
                actions.addWidget(w)
            actions.addStretch()
            actions.addWidget(self.remove)
            body.addLayout(actions)
            bottom.addWidget(label("Processing stays local. Only installation needs downloads."), 1)
            bottom.addWidget(self.refresh)
            bottom.addWidget(self.done_btn)
            self.alternative.setParent(self)
            self.alternative.hide()
        box.addLayout(bottom)
        self.list.currentItemChanged.connect(self.changed)
        self.list.setCurrentItem(self.rows.get(key, self.rows["computer"]))
        self.rescan()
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

    def showEvent(self, event):
        super().showEvent(event)
        # A compact dialog can be resized before the scroll area first appears.
        # Qt can keep its preferred layout width even after shrinking the pane.
        QTimer.singleShot(0, self.fit_details)

    def fit_details(self):
        content = self.scroll.widget()
        content.layout().setGeometry(content.rect())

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
            description = " ".join((key, row.text(0), row.text(1), row.toolTip(0),
                                    group.text(0) if group else ""))
            hidden = not all(word in description.casefold() for word in words)
            if self.on_disk.isChecked():
                hidden |= key not in self.saved and (
                    key not in store.CATALOG or self.data["models"][key]["state"] == "missing"
                )
            row.setHidden(hidden)
            if not hidden:
                if group:
                    group.setHidden(False)
                if first is None:
                    first = row
        self.no_results.setText("No packs on disk." if self.on_disk.isChecked() and not words
                                 else "No matching packs. Try a shorter search.")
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
            item = self.data["models"][problem]
            self.meta.setText(store.CATALOG[problem]["title"] + " needs attention")
            self.about.setText("Check the installed files first. Your edits will stay open.")
            self.info.setText("Manage this standalone copy in its own folder." if item.get("external") else
                              "Choose Verify to check the files offline or Repair to replace damaged files.")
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

    def draw(self, *_):
        ready = 0
        self.saved = {}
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
            saved = None if self.request else store.saved_pack(self.root, key)
            if saved:
                self.saved[key] = saved
            ready += status == "ready"
            state = "Saved copy" if status == "missing" and saved else STATES[status]
            row.setText(1, store.size_text(store.installed_size(key))
                        if self.on_disk.isChecked() and status in ("ready", "blocked") else state)
            row.setForeground(1, QColor(INK[status]))
            row.setToolTip(0, f"{state} · {store.CATALOG[key]['about']}")
            row.setToolTip(1, state)
        summary = f"{ready} of {len(store.CATALOG)} packs ready"
        try:
            free = shutil.disk_usage(self.root if self.root.is_dir() else Path.home()).free
            summary += f"   ·   {store.size_text(free)} free"
        except OSError:
            pass
        self.summary.setText(summary)
        if not self.request:
            self.filter(self.search.text())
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
        if not key or not hasattr(self, "data"):
            return
        if not self.proc:
            self.log.hide()
        self.scroll.verticalScrollBar().setValue(0)
        self.action.setEnabled(not self.proc)
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.verify_all.hide()
        self.repair.hide()
        self.retire.setVisible(False)
        self.restore.setVisible(False)
        self.delete_saved.hide()
        self.copy_info.hide()
        self.remove.hide()
        self.folder.setVisible(not self.request)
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
                "Choose a pack to install or verify it. Select On disk to see installed models, "
                "remove a pack or restore a saved copy. Use Run checks to test the worker and FFmpeg."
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
            self.verify_all.setVisible(
                any(item["state"] != "missing" for item in self.data["models"].values())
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
            parts += item["issues"][:3]
            if not item["external"]:
                parts.append("Repair checks the pack, downloads replacements and keeps a backup "
                             "of changed files. Other packs stay installed.")
                self.repair.show()
                self.repair.setEnabled(host.interpreter(self.root).is_file() or
                                       not (pack.get("installer") or pack.get("libraries")))
                if not self.repair.isEnabled():
                    parts.append(f"Run {host.INSTALL} to restore the audio worker first.")
        elif todo:
            parts.append("To add  ·  " + ", ".join(store.CATALOG[n]["title"] for n in todo))
            parts.append(
                "Approximate size  ·  "
                + store.size_text(sum(store.installed_size(n) for n in todo))
            )
            if not host.interpreter(self.root).is_file():
                parts.append(f"Run {host.INSTALL} from the source folder to prepare the worker first.")
        else:
            count = len(pack["files"])
            parts.append(f"Use Verify to check {count} local {'file' if count == 1 else 'files'} offline.")
            uses = [w[0] for name, w in store.WORKFLOWS.items()
                    if name != "complete" and key in store.plan(w[2])]
            if uses:
                parts.append("Used by  ·  " + ", ".join(uses))
        active = item["state"] != "missing"
        if active and item["external"]:
            parts.append("Manage this standalone installation in its own folder.")
        elif active:
            used = store.dependents(key, self.data["models"])
            if used:
                parts.append("To free space, remove these dependent packs first · "
                             + ", ".join(store.CATALOG[k]["title"] for k in used))
            self.remove.show()
            self.remove.setAccessibleName("Remove " + pack["title"])
            self.retire.setVisible(item["managed"] and not used and key not in self.saved)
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
        self.folder.setEnabled(active)
        if key in self.saved:
            self.copy_info.setText("A separate saved copy is also on this computer." if active else
                                   "A saved copy is available. Restore checks it and uses it offline.")
            self.copy_info.show()
            self.restore.setVisible(not active)
            self.delete_saved.show()
            self.folder.setVisible(active)
        elif self.retire.isVisibleTo(self):
            self.copy_info.setText("Keep a copy for later without freeing space.")
            self.copy_info.show()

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

    def repair_pack(self):
        key = self.key()
        if self.proc or self.request or key not in store.CATALOG:
            return
        item = self.data["models"][key]
        if item["state"] != "incomplete" or item["external"]:
            return
        pack = store.CATALOG[key]
        box = QMessageBox(self)
        box.setWindowTitle("Repair local model")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(
            f"Repair <b>{html.escape(pack['title'])}</b>?<br><br>"
            "Scorework checks the installed files and downloads replacements. "
            f"The full pack is about {store.size_text(item['size'])}, plus supporting libraries. "
            f'<a href="{html.escape(pack["terms"])}">{html.escape(pack["license"])}</a>'
            "<br><br>Replaced files and private libraries are kept in "
            f"<b>{html.escape(str(self.root / 'repair-backups'))}</b>. "
            "Your songs and other packs stay in place."
        )
        confirm = box.addButton("Repair", QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.exec()
        if box.clickedButton() is confirm:
            self.run(["--repair", key])

    def remove_pack(self, *, saved=False):
        key = self.key()
        if self.proc or self.request or key not in store.CATALOG:
            return
        title = store.CATALOG[key]["title"]
        if not saved:
            used = store.dependents(key, store.inventory(self.root))
            if used:
                box = QMessageBox(self)
                box.setWindowTitle("Other packs still need this model")
                box.setTextFormat(Qt.TextFormat.PlainText)
                box.setText(f"Remove these packs before removing {title}.")
                box.setInformativeText("\n".join(store.CATALOG[k]["title"] for k in used))
                jump = box.addButton("Show first pack", QMessageBox.ButtonRole.ActionRole)
                box.addButton(QMessageBox.StandardButton.Cancel)
                box.exec()
                if box.clickedButton() is jump:
                    self.search.clear()
                    self.list.setCurrentItem(self.rows[used[0]])
                    self.list.setFocus()
                return
        try:
            plan = model_removal.preview(self.root, key, saved=saved)
            if saved and plan.source != self.saved.get(key):
                raise RuntimeError("The saved copy changed. Check the refreshed list and try again.")
        except (RuntimeError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "Could not remove this model", str(exc))
            self.rescan()
            return
        box = QMessageBox(self)
        box.setWindowTitle("Delete saved copy" if saved else "Remove model")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(f"Permanently delete the saved copy of {title}?" if saved else
                    f"Permanently remove {title}?")
        if saved:
            note = (
                "The installed version stays in place. This copy will no longer be available to restore."
                if self.data["models"][key]["state"] != "missing" else
                "You’ll need to install this pack again to use it."
            )
        elif key in self.saved:
            note = "Your separate saved copy stays available to restore."
        else:
            note = "You can install it again from Models."
        if not plan.managed:
            note += "\n\nScorework will verify these older files before removing them."
        if store.library_folder(key):
            note += "\nUnrecognized helper libraries will be kept in the retired folder."
        box.setInformativeText(f"About {store.size_text(plan.size)} of model files. "
                               "Your projects, recordings and other packs stay in place.\n\n" + note)
        confirm = box.addButton("Delete saved copy" if saved else "Remove model",
                                QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is confirm:
            self.run(["--remove-saved" if saved else "--remove", key, "--yes",
                      "--expect-files", plan.token])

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
            self.on_disk,
            self.alternative,
            self.extras,
            self.refresh,
            self.done_btn,
            self.action,
            self.folder,
            self.verify_all,
            self.repair,
            self.retire,
            self.restore,
            self.remove,
            self.delete_saved,
        ):
            w.setEnabled(not active)
        self.progress.setVisible(active)
        if self.request:
            self.done_btn.setVisible(not active)
            self.action.setVisible(not active)
            self.alternative.setVisible(not active and bool(self.alternative.text()))
        self.cancel.setVisible(active and not self.changing_files)
        self.cancel.setEnabled(active and not self.changing_files)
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
        self.checking_all = self.verifying and args[1] == "all"
        self.progress.setRange(0, 0)
        if self.verifying:
            self.check_messages = bytearray()
            args = [*args, "--verify-progress"]
        self.repairing = args[0] == "--repair"
        if self.repairing:
            args = [*args, "--wait-to-apply"]
        self.changing_files = args[0] in ("--remove", "--remove-saved", "--retire", "--restore")
        self.removing = args[0] in ("--remove", "--remove-saved")
        self.raw = bytearray()
        self.diagnostic = "--doctor" in args
        status = "Checking this computer…" if self.diagnostic else "Starting…"
        if self.removing:
            status = "Checking local files for removal…"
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

    def verification_progress(self, block, *, final=False):
        """Decode complete progress lines and keep diagnostics on stderr."""
        self.check_messages.extend(block)
        pos = len(self.check_messages) if final else self.check_messages.rfind(b"\n") + 1
        data = bytes(self.check_messages[:pos])
        del self.check_messages[:pos]
        other = []
        for line in data.decode(errors="replace").splitlines():
            if line.startswith("@scorework-verify "):
                try:
                    _, n, total, key = line.split()
                    n, total = int(n), int(total)
                    if 1 <= n <= total <= len(store.CATALOG) and key in store.CATALOG:
                        title = store.CATALOG[key]["title"]
                        self.progress.setRange(0, total)
                        self.progress.setValue(n - 1)
                        self.log.appendPlainText(f"Checking {n} of {total}  ·  {title}")
                        continue
                except ValueError:
                    pass
            other.append(line)
        if other:
            self.log.appendPlainText("\n".join(other))

    def read(self):
        if not self.proc:
            return
        output = bytes(self.proc.readAllStandardOutput())
        errors = bytes(self.proc.readAllStandardError())
        if self.verifying:
            self.verification_progress(errors)
            errors = b""
        if self.diagnostic or self.verifying:
            self.raw.extend(output)
            output = b""
        if self.repairing and not self.changing_files:
            # QProcess can split a line at any byte. Wait for a complete
            # marker and close the cancellation window before applying.
            self.raw.extend(output)
            pos = self.raw.rfind(b"\n") + 1
            output = bytes(self.raw[:pos])
            del self.raw[:pos]
            if b"@scorework-repair-ready" in output.splitlines() and not self.cancelled:
                self.changing_files = True
                self.cancel.hide()
                self.proc.write(b"apply\n")
                self.proc.closeWriteChannel()
                output = output.replace(b"@scorework-repair-ready", b"")
        text = (output + errors).decode(errors="replace").strip()
        if text:
            self.log.appendPlainText(text)

    def finished(self, code, *_):
        if not self.proc:
            return
        self.read()
        if self.verifying:
            self.verification_progress(b"", final=True)
        p, self.proc = self.proc, None
        p.deleteLater()
        self.busy(False)
        self.changing_files = False
        if self.removing and not code:
            # Keep focus on the same pack and its reinstall action. Never
            # silently switch the next removal button to a different model.
            self.on_disk.setChecked(False)
            self.search.clear()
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
            problems = []
            if self.verifying and not self.cancelled:
                try:
                    results = json.loads(self.raw)
                    for key, item in results.items():
                        issues = item["issues"]
                        title = store.CATALOG[key]["title"]
                        store.remember_verification(self.root, key, issues)
                        if issues:
                            problems.append(key)
                            self.log.appendPlainText(title + "  ·  " + "; ".join(issues[:3]))
                    count = len(results)
                    self.log.appendPlainText(
                        f"{count - len(problems)} of {count} packs verified."
                        if count != 1 else ("Check the file above." if problems else "Verified " + title)
                    )
                except (ValueError, KeyError, TypeError, AttributeError):
                    self.log.appendPlainText("Could not read the file check.")
            self.rescan()
            if problems and self.checking_all:
                self.search.clear()
                self.on_disk.setChecked(False)
                self.list.setCurrentItem(self.rows[problems[0]])
                self.list.scrollToItem(self.rows[problems[0]])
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
                self.meta.setText(
                    "Verification failed  ·  Check the files below"
                    if problems else "Verification stopped  ·  See details below"
                )
            self.log.appendPlainText("Check the messages above.")
        self.log.show()

    def stop(self):
        if not self.proc or self.changing_files:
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
