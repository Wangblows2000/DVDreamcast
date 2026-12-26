"""The single wizard window: step rail, page area, footer; owns the project and the background tasks."""
from __future__ import annotations
import logging, shutil, tempfile
from pathlib import Path
from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QHBoxLayout, QMainWindow, QMessageBox,
                               QPushButton, QStackedWidget, QVBoxLayout, QWidget)
from dvdreamcast import model
from dvdreamcast.settings import Settings
from . import pages, recommendation
from .backend import Backend
from .widgets import label, scroll, set_name
from .worker import Task

log = logging.getLogger("dvdreamcast")
STEPS = ("Import", "Review", "Output", "Summary", "Build", "Result")
IMPORT, REVIEW, OUTPUT, SUMMARY, BUILD, RESULT = range(6)


class MainWindow(QMainWindow):
    def __init__(self, backend=None, settings=None):
        super().__init__()
        self.backend, self.settings = backend or Backend(), settings or Settings()
        self.project: model.Project | None = None
        self.project_path: Path | None = None
        self.result = None
        self.report_paths = None
        self.tasks: set[Task] = set()
        self.closing = False
        self.reached = IMPORT
        self.rec, self.rec_key, self.rec_wanted = None, None, None
        self.thumb_dir = Path(tempfile.mkdtemp(prefix="dvdc-thumbs-"))
        self.setWindowTitle("DVDreamcast")
        self.setAcceptDrops(True)
        em = self.fontMetrics().height()
        self.setMinimumSize(min(em * 42, 800), min(em * 30, 560))
        self.resize(em * 62, em * 44)

        root = QWidget()
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        rv = QVBoxLayout(rail)
        rv.setContentsMargins(0, em, 0, em)
        rv.addWidget(label("  DVDreamcast", "h2"))
        rv.addSpacing(em)
        self.steps = QButtonGroup(self)
        for i, name in enumerate(STEPS):
            b = QPushButton(f"{i + 1}  {name}")
            b.setObjectName("step")
            b.setCheckable(True)
            set_name(b, f"Step {i + 1} of {len(STEPS)}: {name}")
            b.clicked.connect(lambda _=False, i=i: self.go(i))
            self.steps.addButton(b, i)
            rv.addWidget(b)
        rv.addStretch(1)
        rail.setFixedWidth(max(em * 10, rail.sizeHint().width()))
        lay.addWidget(rail)

        right = QVBoxLayout()
        right.setContentsMargins(em, em, em, em)
        self.title, self.intro = label("", "h1"), label("", "muted")
        right.addWidget(self.title)
        right.addWidget(self.intro)
        right.addSpacing(em // 2)
        self.stack = QStackedWidget()
        self.pages = [cls(self) for cls in (pages.ImportPage, pages.ReviewPage, pages.OutputPage, pages.SummaryPage,
                                             pages.BuildPage, pages.ResultPage)]
        for p in self.pages:
            self.stack.addWidget(scroll(p))
        right.addWidget(self.stack, 1)
        foot = QHBoxLayout()
        self.save_button = QPushButton("Save project…")
        self.save_button.clicked.connect(self.save_project_as)
        self.back = QPushButton("Back")
        self.back.clicked.connect(lambda: self.go(self.step - 1))
        self.next = QPushButton("Next")
        self.next.setObjectName("primary")
        self.next.clicked.connect(lambda: self.go(self.step + 1))
        foot.addWidget(self.save_button)
        foot.addStretch(1)
        foot.addWidget(self.back)
        foot.addWidget(self.next)
        right.addLayout(foot)
        lay.addLayout(right, 1)
        self.setCentralWidget(root)
        QShortcut(QKeySequence.StandardKey.Open, self, activated=lambda: self.pages[IMPORT].browse())
        QShortcut(QKeySequence.StandardKey.Save, self, activated=self.save_project_as)
        geo = self.settings["geometry"]
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        self.step = IMPORT
        self.go(IMPORT)

    # ---- navigation
    @property
    def building(self) -> bool:
        return self.pages[BUILD].task is not None

    def go(self, step: int):
        if step < 0 or step >= len(STEPS):
            return
        if step == BUILD and self.step == SUMMARY and not self.building:
            e = self.pages[SUMMARY].estimate
            if e and e.discs > 1:
                answer = self.ask_split(e.discs)
                if answer == "one":
                    chosen = self.project.extra.setdefault("chosen", [])
                    chosen += [] if "profile" in chosen else ["profile"]
                    self.project.build.profile = self.one_disc() or "balanced"
                    self.invalidate()
                    self.go(SUMMARY)
                if answer != "split":
                    return
        if self.building and step != BUILD:
            self.refresh()
            return
        previous, self.step = self.step, step
        self.reached = max(self.reached, step)
        page = self.pages[step]
        self.stack.setCurrentIndex(step)
        page.enter(previous)
        self.refresh()
        if self.isVisible():
            QTimer.singleShot(0, page.focus_first)       # new widgets are only shown after this

    def refresh(self):
        """Titles, rail and footer buttons for the current page."""
        page = self.pages[self.step]
        self.title.setText(page.title)
        self.intro.setText(page.intro)
        self.intro.setVisible(bool(page.intro))
        for i, b in enumerate(self.steps.buttons()):
            # steps after a changed or missing earlier step are not reachable
            ok = i == self.step or (not self.building and self.project is not None and i <= self.reached
                                    and (i < BUILD or (i == RESULT and self.result is not None))) or i == IMPORT
            b.setEnabled(ok and not (self.building and i != BUILD))
            b.setChecked(i == self.step)
        self.back.setVisible(self.step in (REVIEW, OUTPUT, SUMMARY, BUILD) and not self.building)
        self.back.setEnabled(not self.building)
        self.next.setVisible(self.step < BUILD)
        self.next.setText(page.next_text)
        self.next.setEnabled(page.can_next())
        self.save_button.setVisible(self.project is not None and self.step in (REVIEW, OUTPUT, SUMMARY))

    def invalidate(self):
        """A choice changed: later steps must be visited again."""
        self.reached = self.step
        self.result = None
        self.autosave()
        self.refresh()
        self.recommend()

    # ---- project
    def set_project(self, project: model.Project, path=None):
        project.default_choices()
        self.project, self.project_path = project, Path(path) if path else None
        self.result, self.report_paths = None, None
        self.reached = IMPORT
        o = project.build
        if not path:                              # fresh analysis: start from the user's usual choices
            s = self.settings
            o.output = s["output"] if s["output"] in ("gdi", "cdi") else "gdi"
            o.profile = s["profile"] if s["profile"] in ("quality", "balanced", "content") else "balanced"
            o.cdr_minutes = 74 if s["cdr_minutes"] == 74 else 80
        if not o.output_dir:
            src = Path(project.source.path)
            o.output_dir = self.settings["output_dir"] or str(
                (src.parent if src.parent.is_dir() else Path.home()) / "Dreamcast discs")
        if not o.output_name:
            o.output_name = project.name or Path(project.source.path).stem
        if not path:
            from dvdreamcast.report import safe_name
            self.project_path = self.settings.path.parent / "projects" / \
                f"{safe_name(o.output_name)}-{project.project_id & 0xFFFFFFFF:08x}.json"
        self.autosave()
        if self.project_path and self.project_path.is_file():
            self.settings.add_recent(self.project_path)
        self.rec, self.rec_key, self.rec_wanted = None, None, None
        self.go(REVIEW)
        self.recommend()

    # ---- recommendation
    def recommend(self):
        """Work out (in the background) which preset suits the current choices."""
        if not self.project:
            return
        wanted = recommendation.key(self.project)
        if wanted == self.rec_wanted:
            return
        self.rec_wanted = wanted
        project, backend = self.project, self.backend
        snapshot = model.Project.from_json(project.to_json())
        task = Task(lambda t: recommendation.compute(backend, snapshot), self)
        task.succeeded.connect(lambda r, k=wanted, p=project: self._recommended(k, p, r))
        task.failed.connect(lambda m, d, c: log.warning("no recommendation: %s\n%s", m, d))
        self.start(task)

    def _recommended(self, wanted, project, rec):
        if wanted != self.rec_wanted or project is not self.project or self.closing:
            return
        first, self.rec, self.rec_key = self.rec is None, rec, wanted
        if first and not self.building and self.step < BUILD:      # preselect, unless the user has decided
            chosen = project.extra.get("chosen", [])
            profile, output = self.suggested(rec)
            if "profile" not in chosen:
                project.build.profile = profile
            if "output" not in chosen and not self.settings["output_chosen"]:
                project.build.output = output
            self.autosave()
        self.pages[OUTPUT].show_recommendation()
        if self.step == SUMMARY:
            self.pages[SUMMARY].show_recommendation()

    def suggested(self, rec=None):
        return recommendation.suggested(rec or self.rec, self.project, self.settings["output_chosen"])

    def use_recommendation(self):
        if not self.rec:
            return
        self.project.build.profile, self.project.build.output = self.suggested()
        self.invalidate()
        self.go(self.step)

    def autosave(self):
        if not (self.project and self.project_path):
            return
        try:
            self.project_path.parent.mkdir(parents=True, exist_ok=True)
            self.project.save(self.project_path)
            self.settings["last_project"] = str(self.project_path)
        except OSError as e:
            log.warning("could not save the project: %s", e)

    def save_project_as(self):
        if not self.project:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save project", f"{self.project.build.output_name}.json",
                                              "Project files (*.json)")
        if path:
            self.project_path = Path(path)
            self.autosave()
            self.settings.add_recent(path)

    def open_path(self, path):
        """An ISO is analysed, a project file is loaded."""
        if self.building:
            return
        path = Path(path)
        imp = self.pages[IMPORT]
        if not path.is_file():
            self.show_error("File not found", f"This file does not exist any more:\n{path}")
            return
        if path.suffix.lower() != ".json":
            self.go(IMPORT)
            imp.analyze(path)
            return
        try:
            project = model.Project.load(path)
        except (model.ProjectError, OSError, UnicodeError) as e:
            self.show_error("Could not open the project", str(e))
            return
        if not Path(project.source.path).is_file():
            self.show_error("The DVD image is missing", "This project was made from a file that is not there any more:\n"
                            f"{project.source.path}\n\nChoose its new location.")
            iso = self.ask_iso()
            if not iso:
                return
            if project.source.size and Path(iso).stat().st_size != project.source.size:
                self.show_error("Not the same DVD image", "The file you chose has a different size from the one this "
                                "project was made from. Import it as a new DVD instead.")
                return
            project.source.path = str(iso)
        self.set_project(project, path)

    def offer_resume(self):
        self.pages[IMPORT].enter(IMPORT)

    def ask_iso(self) -> str:
        return QFileDialog.getOpenFileName(self, "Choose a DVD image", "",
                                           "DVD images (*.iso *.ISO *.img);;All files (*)")[0]

    # ---- tasks and dialogs
    def start(self, task: Task):
        self.tasks.add(task)
        task.finished.connect(lambda t=task: self._finished(t))
        task.start()
        return task

    def _finished(self, task):
        self.tasks.discard(task)
        if self.closing and not self.tasks:
            self.close()

    def show_error(self, title: str, message: str, details: str = ""):
        log.error("%s: %s\n%s", title, message, details)
        files = [h.baseFilename for h in log.handlers if isinstance(h, logging.FileHandler)
                 and Path(h.baseFilename).name == "dvdreamcast.log"]
        if files:
            message += f"\n\nThe log file is {files[0]}"
        box = QMessageBox(QMessageBox.Icon.Warning, title, message, QMessageBox.StandardButton.Ok, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        if details:
            box.setDetailedText(details)
        box.exec()

    def one_disc(self):
        return recommendation.one_disc_preset(self.rec, self.project.build.output)

    def ask_split(self, discs: int) -> str:
        """"split", "one" or "" (stay)."""
        text = "\n\n".join(self.pages[SUMMARY].split_text)
        box = QMessageBox(QMessageBox.Icon.Warning, f"This needs {discs} discs", text,
                          QMessageBox.StandardButton.NoButton, self)
        many = box.addButton(f"Make {discs} discs", QMessageBox.ButtonRole.AcceptRole)
        other = self.one_disc()
        one = other and box.addButton(f"Use one disc instead ({'Balanced' if other == 'balanced' else 'Maximum content'})",
                                      QMessageBox.ButtonRole.ActionRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.exec()
        return "split" if box.clickedButton() is many else "one" if one and box.clickedButton() is one else ""

    def confirm(self, title: str, text: str, yes: str, no: str) -> bool:
        box = QMessageBox(QMessageBox.Icon.Question, title, text, QMessageBox.StandardButton.NoButton, self)
        y = box.addButton(yes, QMessageBox.ButtonRole.DestructiveRole)
        n = box.addButton(no, QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(n)
        box.setEscapeButton(n)
        box.exec()
        return box.clickedButton() is y

    # ---- window events
    def dragEnterEvent(self, e):
        if self._dropped(e):
            e.acceptProposedAction()
            self.pages[IMPORT].mark_drop(True)

    def dragLeaveEvent(self, _):
        self.pages[IMPORT].mark_drop(False)

    def dropEvent(self, e):
        self.pages[IMPORT].mark_drop(False)
        path = self._dropped(e)
        if path:
            e.acceptProposedAction()
            self.open_path(path)

    def _dropped(self, e):
        urls = e.mimeData().urls() if e.mimeData().hasUrls() else []
        for u in urls:
            p = u.toLocalFile()
            if not self.building and p.lower().endswith((".iso", ".img", ".json")):
                return p
        return None

    def closeEvent(self, e):
        if self.building and not self.closing:
            if not self.confirm("Stop building?", "A disc is being built. If you quit now, it stops; you can resume "
                                "it the next time you start DVDreamcast.", "Stop and quit", "Keep building"):
                e.ignore()
                return
        if self.tasks:                      # close once the threads have stopped
            self.closing = True
            for t in self.tasks:
                t.cancel.set()
            self.hide()
            e.ignore()
            return
        self.autosave()
        self.settings["geometry"] = bytes(self.saveGeometry().toBase64()).decode()
        shutil.rmtree(self.thumb_dir, ignore_errors=True)
        e.accept()
        if self.closing:
            QApplication.instance().quit()
