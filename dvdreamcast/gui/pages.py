"""The six wizard pages."""
from __future__ import annotations
import logging, re, shutil, time
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QBoxLayout, QButtonGroup, QComboBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QLineEdit,
                               QListWidget, QListWidgetItem, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox,
                               QToolButton, QVBoxLayout, QWidget)
from dvdreamcast import model, report
from . import backend as bk, recommendation
from .widgets import Card, Check, Choice, breakable, clear, label, set_name
from .worker import LogRelay, Task

OUTPUTS = (("gdi", "GDI image", "For optical drive emulators such as GDEMU or MODE, and for software emulators. A GDI "
            "cannot be burned to a normal CD-R."),
           ("cdi", "CDI image", "For burning to an 80 minute CD-R. It needs a console that can start MIL-CDs: most "
            "consoles made before about late 2000 can."))
PROFILES = (("quality", "Maximum quality", "The sharpest video. Several discs only if one disc cannot give an acceptable "
             "picture."),
            ("balanced", "Balanced", "Always one disc. Refuses when the picture would be poor."),
            ("content", "Maximum content", "Always one disc. Keeps everything, whatever the quality."))


def button(text, slot, name="", primary=False) -> QPushButton:
    b = set_name(QPushButton(text), name or text)
    b.clicked.connect(lambda _=False: slot())
    if primary:
        b.setObjectName("primary")
    return b


def row(*widgets, stretch=True) -> QHBoxLayout:
    h = QHBoxLayout()
    for w in widgets:
        h.addWidget(w)
    if stretch:
        h.addStretch(1)
    return h


def removed_by_choices(p: model.Project) -> list[str]:
    """What the ticked boxes leave out, in words."""
    out = []
    for t in p.titles:
        c = p.build.titles.get(t.id)
        if not c:
            continue
        if not c.include:
            out.append(f"{t.name} (the whole video)")
            continue
        out += [f"Audio of {t.name}: {report.track_label(a)}" for a in t.audio if a.index not in c.audio]
        out += [f"Subtitles of {t.name}: {report.track_label(s)}" for s in t.subs if s.index not in c.subs]
    if p.menus and not p.build.include_menus:
        out.append("The DVD menus")
    return out


def expander(text: str, body: str, name: str):
    """A button that shows more text (keyboard reachable, unlike a tooltip)."""
    b = set_name(QPushButton(text), name)
    b.setCheckable(True)
    more = label(body, "muted")
    more.hide()
    b.toggled.connect(more.setVisible)
    return b, more


class Page(QWidget):
    title = intro = ""
    next_text = "Next"

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, self.fontMetrics().height() // 2, 0)

    def enter(self, previous: int):
        pass

    def can_next(self) -> bool:
        return True

    def focus_first(self):
        for w in self.findChildren(QWidget):
            if w.isVisible() and w.isEnabled() and w.focusPolicy() & Qt.FocusPolicy.TabFocus:
                w.setFocus(Qt.FocusReason.TabFocusReason)
                return


class ImportPage(Page):
    title = "Choose a DVD"
    intro = "Start from an ISO image of a DVD video disc that is not copy protected."

    def __init__(self, win):
        super().__init__(win)
        self.task: Task | None = None
        self.resume = Card("banner")
        self.resume_text = label()
        self.resume.add(self.resume_text)
        self.resume.box.addLayout(row(button("Resume build", self.resume_build, primary=True),
                                      button("Forget it", self.forget_build)))
        self.drop = Card("drop")
        em = self.fontMetrics().height()
        self.drop.box.setContentsMargins(em, em, em, em)
        self.choose = button("Choose DVD image…", self.browse, primary=True)
        self.open = button("Open project file…", self.browse_project)
        head = label("Drop an ISO file or a project file here", "h2")
        head.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h = row(self.choose, self.open)
        h.insertStretch(0, 1)
        self.drop.add(head)
        self.drop.box.addLayout(h)
        self.busy = Card()
        self.busy_text = label("", "h2")
        self.bar = set_name(QProgressBar(), "Reading the DVD")
        self.bar.setRange(0, 1000)
        self.busy_step = label("", "muted")
        self.busy.add(self.busy_text, self.bar, self.busy_step)
        self.busy.box.addLayout(row(button("Cancel", self.cancel, "Cancel reading the DVD")))
        self.recent_head = label("Recent projects", "h2")
        self.recent = set_name(QListWidget(), "Recent projects")
        self.recent.itemActivated.connect(lambda it: win.open_path(it.data(Qt.ItemDataRole.UserRole)))
        self.recent.setWordWrap(True)
        self.recent.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.recent.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for w in (self.resume, self.drop, self.busy, self.recent_head, self.recent):
            self.lay.addWidget(w)
        self.lay.addStretch(1)
        self.busy.hide()

    def can_next(self):
        return self.win.project is not None and self.task is None

    def enter(self, previous):
        paths = [p for p in self.win.settings["recent"] if Path(p).is_file()]
        self.recent.clear()
        for p in paths:
            name = re.sub(r"-[0-9a-f]{8}$", "", Path(p).stem)     # autosaves carry the project id
            it = QListWidgetItem(breakable(f"{name}\n{p}"))
            it.setData(Qt.ItemDataRole.UserRole, p)
            self.recent.addItem(it)
        self.recent.setVisible(bool(paths))
        self.recent_head.setVisible(bool(paths))
        if paths:
            h = sum(self.recent.sizeHintForRow(i) for i in range(len(paths)))
            self.recent.setFixedHeight(min(h, self.fontMetrics().height() * 14) + 6)
        pend = self.win.settings["pending_build"]
        ok = isinstance(pend, dict) and Path(str(pend.get("project", ""))).is_file()
        self.resume.setVisible(bool(ok))
        if ok:
            self.resume_text.setText(breakable(f"A build of “{pend.get('name', 'a disc')}” was not finished. Work already "
                                               "done is kept and will not be repeated."))

    def resume_build(self):
        pend = self.win.settings["pending_build"]
        self.win.open_path(pend["project"])
        if self.win.project and str(self.win.project_path) == str(Path(pend["project"])):
            self.win.reached = 3
            self.win.go(3)          # through the summary, so size and removals are shown again

    def forget_build(self):
        pend = self.win.settings["pending_build"]
        work = Path(str((pend or {}).get("work_dir", "")))
        if work.name.startswith("dvdreamcast-work-") and work.is_dir():      # only ever our own folder
            shutil.rmtree(work, ignore_errors=True)
        self.win.settings["pending_build"] = None
        self.resume.hide()

    def mark_drop(self, over):
        self.drop.setProperty("over", over)
        self.drop.style().unpolish(self.drop)
        self.drop.style().polish(self.drop)

    def browse(self):
        if self.task or self.win.building:
            return
        path = self.win.ask_iso()
        if path:
            self.win.open_path(path)

    def browse_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open project", "", "Project files (*.json);;All files (*)")
        if path:
            self.win.open_path(path)

    def analyze(self, path: Path):
        if self.task:
            return
        self.busy_text.setText(breakable(f"Reading {path.name}…"))
        self.bar.setValue(0)
        self.busy_step.setText("")
        self._busy(True)
        backend = self.win.backend
        self.task = Task(lambda t: backend.analyze(path, progress=t.progress, cancel=t.cancel), self)
        self.task.progressed.connect(self._progress)
        self.task.succeeded.connect(self._done)
        self.task.failed.connect(self._failed)
        self.win.start(self.task)
        self.win.refresh()

    def cancel(self):
        if self.task:
            self.task.cancel.set()
            self.busy_step.setText("Cancelling…")

    def _busy(self, on):
        self.busy.setVisible(on)
        self.drop.setEnabled(not on)
        self.recent.setEnabled(not on)

    def _progress(self, f, msg):
        self.bar.setValue(int(f * 1000))
        self.busy_step.setText(breakable(msg))

    def _end(self):
        cancelled = self.task.cancel.is_set()
        self.task = None
        self._busy(False)
        self.win.refresh()
        return cancelled

    def _done(self, project):
        if not self._end() and not self.win.closing:
            self.win.set_project(project)

    def _failed(self, message, details, cancelled):
        self._end()
        if not cancelled and not self.win.closing:
            self.win.show_error("This DVD could not be read", message, details)


class ReviewPage(Page):
    title = "What is on the DVD"
    intro = "Everything is kept unless you untick it."

    def __init__(self, win):
        super().__init__(win)
        self.shown = None
        self.columns = []
        self.thumbs: dict[str, object] = {}
        self.thumb_task: Task | None = None

    def can_next(self):
        p = self.win.project
        return bool(p) and any(c.include for c in p.build.titles.values())

    def _direction(self):
        """Audio and subtitles side by side when there is room at this font size, else one above the other."""
        wide = self.width() >= self.fontMetrics().height() * 38
        return QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom

    def resizeEvent(self, e):
        super().resizeEvent(e)
        for c in self.columns:
            c.setDirection(self._direction())

    def enter(self, previous):
        p = self.win.project
        if p is self.shown:
            return
        self.shown = p
        clear(self.lay)
        self.thumbs = {}
        self.columns: list[QBoxLayout] = []
        self.title_checks: dict[str, Check] = {}
        self.track_checks: dict[tuple, Check] = {}
        notes = list(dict.fromkeys(p.source.notes + p.nav.notes))
        if notes:
            c = Card("banner")
            c.add(label("Differences from the DVD", "h2"), *[label(n) for n in notes])
            self.lay.addWidget(c)
        main = [t for t in p.titles if t.kind != "extra"]
        extras = [t for t in p.titles if t.kind == "extra"]
        for head, titles in (("Titles", main), ("Bonus videos", extras)):
            if titles:
                self.lay.addWidget(label(head, "h2"))
                for t in titles:
                    self.lay.addWidget(self._title_card(p, t))
        if p.menus:
            self.lay.addWidget(label("Menus", "h2"))
            self.lay.addWidget(self._menu_card(p))
        self.lay.addStretch(1)
        self._load_thumbs(p)

    def _title_card(self, p, t):
        choice = p.build.titles[t.id]
        card = Card()
        top = Check(t.name, choice.include, f"Keep {t.name}", bold=True)
        self.title_checks[t.id] = top
        kind = {"feature": "Main film or programme", "extra": "Bonus video"}.get(t.kind, "Other video")
        v = t.video
        card.add(top, label(f"{kind}. {t.kind_reason}".strip(), "muted"),
                 label(f"{report.time_text(t.duration_ms)}  ·  {len(t.chapters)} chapter{'s' * (len(t.chapters) != 1)}  ·  "
                       f"{v.standard} {v.aspect}" + (f"  ·  {t.angles} camera angles (the first is used)"
                                                     if t.angles > 1 else "")))
        if len(t.chapters) > 1:
            b, more = expander("Chapters", "\n".join(f"{n}.  {report.time_text(c.start_ms)}  {c.name}".rstrip()
                                                     for n, c in enumerate(t.chapters, 1)), f"Chapter times of {t.name}")
            card.box.addLayout(row(b))
            card.add(more)
        body = QWidget()
        cols = QBoxLayout(self._direction(), body)
        self.columns.append(cols)
        cols.setContentsMargins(self.fontMetrics().height() * 2, 0, 0, 0)
        for head, attr, tracks in (("Audio", "audio", t.audio), ("Subtitles", "subs", t.subs)):
            col = QVBoxLayout()
            col.addWidget(label(head, "h2"))
            grid = QGridLayout()
            ncol = 2 if len(tracks) > 6 else 1
            for n, tr in enumerate(tracks):
                text = report.track_label(tr)
                if attr == "audio":
                    text += f"\n{report.CODECS.get(tr.codec, tr.codec)}, {report.channels_text(tr.channels)}"
                box = Check(f"{n + 1}. {text}", tr.index in getattr(choice, attr),
                            f"{t.name}, {head.lower()} track {n + 1}: {report.track_label(tr)}")
                box.toggled.connect(lambda on, tid=t.id, a=attr, i=tr.index: self._track(tid, a, i, on))
                self.track_checks[t.id, attr, tr.index] = box
                grid.addWidget(box, n // ncol, n % ncol, Qt.AlignmentFlag.AlignTop)
            col.addLayout(grid)
            if not tracks:
                col.addWidget(label("None", "muted"))
            col.addStretch(1)
            cols.addLayout(col, 1)
        body.setEnabled(choice.include)
        card.add(body)
        top.toggled.connect(lambda on, tid=t.id, b=body: self._include(tid, on, b))
        return card

    def _include(self, tid, on, body):
        self.win.project.build.titles[tid].include = on
        body.setEnabled(on)
        self.win.invalidate()

    def _track(self, tid, attr, index, on):
        c = self.win.project.build.titles[tid]
        have = set(getattr(c, attr)) - {index} | ({index} if on else set())
        order = [x.index for x in getattr(self.win.project.title(tid), attr)]
        setattr(c, attr, [i for i in order if i in have])
        self.win.invalidate()

    def _menu_card(self, p):
        card = Card()
        keep = Check("Keep the DVD menus", p.build.include_menus, "Keep the DVD menus")
        keep.toggled.connect(self._menus)
        self.menus_check = keep
        card.add(keep)
        grid = QGridLayout()
        em = self.fontMetrics().height()
        many = len(p.menus) > 6                       # small pictures, or the page becomes endless
        size, across = ((em * 9, em * 27 // 4), 4) if many else ((em * 16, em * 12), 2)
        for n, m in enumerate(p.menus):
            cell = QVBoxLayout()
            pic = set_name(label("No picture", "muted"), f"Picture of {m.name or m.id}")
            pic.setFixedSize(*size)
            pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.thumbs[m.id] = pic
            pic.setToolTip("\n".join(b.label for b in m.buttons if b.label))
            cell.addWidget(pic)
            cell.addWidget(label(f"{m.name or 'Menu'}\n{len(m.buttons)} button{'s' * (len(m.buttons) != 1)}"
                                 + (f", {report.lang_name(m.lang)}" if m.lang else "")))
            if any(b.label for b in m.buttons):
                b, more = expander("Buttons", "\n".join(f"{k}. {x.label}" for k, x in enumerate(m.buttons, 1)),
                                   f"Where the buttons of {m.name or m.id} lead")
                cell.addLayout(row(b))
                cell.addWidget(more)
            cell.addStretch(1)
            grid.addLayout(cell, n // across, n % across)
        card.box.addLayout(grid)
        return card

    def _menus(self, on):
        self.win.project.build.include_menus = on
        self.win.invalidate()

    def _load_thumbs(self, p):
        if self.thumb_task:
            self.thumb_task.cancel.set()
        jobs = [m for m in p.menus if m.cells]
        if not jobs:
            return
        backend, out, iso = self.win.backend, self.win.thumb_dir, p.source.path

        def work(task):
            for n, menu in enumerate(jobs):
                mid = menu.id
                if task.cancel.is_set():
                    break
                png = out / f"{p.project_id & 0xFFFFFFFF:08x}-{n}-{mid}.png"
                if backend.menu_thumbnail(iso, menu, png):
                    task.item.emit((p, mid, str(png)))

        self.thumb_task = Task(work, self)
        self.thumb_task.item.connect(self._thumb)
        self.win.start(self.thumb_task)

    def _thumb(self, data):
        project, mid, png = data
        pix = QPixmap(png)
        if project is self.shown and mid in self.thumbs and not pix.isNull():
            w = self.thumbs[mid]
            w.setPixmap(pix.scaled(w.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation))


class OutputPage(Page):
    title = "What kind of disc"
    intro = "Pick how you will play it and how to use the space."

    def __init__(self, win):
        super().__init__(win)
        self.loading = False
        self.choices: dict[str, Choice] = {}
        self.groups = []
        for head, options, field in (("Disc type", OUTPUTS, "output"), ("Picture and space", PROFILES, "profile")):
            self.lay.addWidget(label(head, "h2"))
            group = QButtonGroup(self)
            line = QHBoxLayout()
            for key, title, text in options:
                c = Choice(key, title, text)
                group.addButton(c.radio)
                self.choices[key] = c
                line.addWidget(c, 1)
                c.radio.toggled.connect(lambda on, f=field, k=key: on and self._set(f, k))
            self.groups.append(group)
            self.lay.addLayout(line)
        self.why = label("Working out what suits this DVD…", "muted")
        self.use = button("Use the recommendation", win.use_recommendation)
        self.lay.addWidget(self.why)
        self.lay.addLayout(row(self.use))
        self.use.hide()
        self.lay.addWidget(label("Output", "h2"))
        self.folder = set_name(QLineEdit(), "Output folder")
        self.folder.textEdited.connect(lambda s: self._set("output_dir", s.strip()))
        self.name = set_name(QLineEdit(), "Name of the disc files")
        self.name.textEdited.connect(lambda s: self._set("output_name", s.strip()))
        form = QFormLayout()
        h = row(self.folder, button("Browse…", self.browse, "Choose the output folder"), stretch=False)
        form.addRow("Folder", h)
        form.addRow("Name", self.name)
        self.lay.addLayout(form)
        self.toggle = set_name(QToolButton(), "Advanced settings")
        self.toggle.setText("Advanced settings")
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.toggled.connect(self._expand)
        self.lay.addWidget(self.toggle)
        self.advanced = Card()
        adv = QFormLayout()
        lim = win.backend.limits()
        self.spins = {}
        for field, title, step, suffix in (("video_kbps", "Video bit rate", 100, " kbit/s"),
                                           ("video_width", "Video width", 16, " pixels"),
                                           ("video_height", "Video height", 16, " pixels")):
            lo, hi = lim[field]
            s = set_name(QSpinBox(), title)
            s.setRange(0, hi)
            s.setSingleStep(step)
            s.setSuffix(suffix)
            s.setSpecialValueText("Automatic")
            s.setKeyboardTracking(False)
            s.valueChanged.connect(lambda v, f=field, lo=lo, st=step: self._spin(f, v, lo, st))
            self.spins[field] = s
            adv.addRow(title, s)
        self.combos = {}
        for field, title, items in (
                ("audio_rate", "Audio sample rate", [("Automatic", None)] + [(f"{r} Hz", r) for r in lim["audio_rate"]]),
                ("deinterlace", "Deinterlacing", [("Automatic", "auto"), ("Always", "on"), ("Never", "off")]),
                ("cdr_minutes", "CD-R length (CDI)", [("80 minutes", 80), ("74 minutes", 74)])):
            c = set_name(QComboBox(), title)
            for text, value in items:
                c.addItem(text, value)
            c.currentIndexChanged.connect(lambda i, f=field, c=c: self._set(f, c.itemData(i)))
            self.combos[field] = c
            adv.addRow(title, c)
        self.multi = Check("Use more than one disc if it does not fit", True)
        self.multi.toggled.connect(lambda on: self._set("allow_multi_disc", on))
        self.fill = Check("Fill the disc completely", True)
        self.fill.toggled.connect(lambda on: self._set("fill_disc", on))
        self.advanced.box.addLayout(adv)
        self.advanced.add(self.multi, self.fill, label("Uses the space left over, so every disc is written to its full "
                                                       "size. Turn it off for smaller CDI files; a GDI always has the full size.", "muted"))
        self.lay.addWidget(self.advanced)
        self.advanced.hide()
        self.lay.addStretch(1)

    def _expand(self, on):
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.advanced.setVisible(on)

    def enter(self, previous):
        o = self.win.project.build
        self.loading = True
        for key in (o.output, o.profile):
            if key in self.choices:
                self.choices[key].radio.setChecked(True)
        self.folder.setText(o.output_dir)
        self.name.setText(o.output_name)
        for field, s in self.spins.items():
            s.setValue(getattr(o, field) or 0)
        for field, c in self.combos.items():
            c.setCurrentIndex(max(0, c.findData(getattr(o, field))))
        self.multi.setChecked(o.allow_multi_disc)
        self.multi.setVisible(o.profile == "quality")
        self.fill.setChecked(getattr(o, "fill_disc", True))
        self.loading = False
        self.win.recommend()
        self.show_recommendation()

    def show_recommendation(self):
        rec, p = self.win.rec, self.win.project
        if not p:
            return
        o = p.build
        current = self.win.rec_key == recommendation.key(p)
        for profile, _, _ in PROFILES:
            row_ = rec and current and rec["options"].get((profile, o.output))
            if row_:
                warning = row_["warning"]
                if row_.get("needs_split"):
                    warning = f"WILL BE SPLIT OVER {row_['discs']} DISCS. You have to change the disc while watching."
                same = recommendation.same_as(rec, profile, o.output)
                info = recommendation.describe(row_)
                if same:
                    names = dict((k, t) for k, t, _ in PROFILES)
                    info += f"\nSame result as {' and '.join(names[x] for x in same)} for this DVD."
                self.choices[profile].advise((profile, o.output) == self.win.suggested(), info, warning)
            else:
                self.choices[profile].advise(False, "", "")
        for output, _, _ in OUTPUTS:
            self.choices[output].advise(bool(rec) and output == rec["output"], "", "")
        if not (rec and current):
            self.why.setText("Working out what suits this DVD…")
            self.use.hide()
            return
        advised = self.win.suggested()
        best = dict((k, t) for k, t, _ in PROFILES)[advised[0]]
        why = rec["why"] if advised == (rec["profile"], rec["output"]) else ""
        self.why.setText(f"Recommended for this DVD: {best}, {advised[1].upper()}. {why}" if why else
                         f"Recommended for a {advised[1].upper()}: {best}. For this DVD overall: {rec['output'].upper()}.")
        self.use.setVisible((o.profile, o.output) != advised)
        self.multi.setVisible(o.profile == "quality")          # only this preset ever splits
        for c in self.choices.values():
            c.radio.blockSignals(True)
        for k in (o.output, o.profile):
            if k in self.choices:
                self.choices[k].radio.setChecked(True)
        for c in self.choices.values():
            c.radio.blockSignals(False)
        for c in self.choices.values():
            c._mark(c.radio.isChecked())

    def _spin(self, field, value, lo, step):
        if value and (value < lo or (step == 16 and value % 16)):
            value = max(lo, value // step * step if step == 16 else value)
            self.spins[field].setValue(value)
            return
        self._set(field, value or None)

    def _set(self, field, value):
        if self.loading or not self.win.project:
            return
        setattr(self.win.project.build, field, value)
        if field in ("output", "profile"):
            chosen = self.win.project.extra.setdefault("chosen", [])
            if field not in chosen:
                chosen.append(field)
            if field == "output":
                self.win.settings["output_chosen"] = True
        if field in ("output", "profile", "cdr_minutes"):
            self.win.settings[field] = value
        if field == "output_dir":
            self.win.settings[field] = value
        self.win.invalidate()
        self.multi.setVisible(self.win.project.build.profile == "quality")
        self.show_recommendation()

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Choose the output folder", self.folder.text())
        if d:
            self.folder.setText(d)
            self._set("output_dir", d)

    def can_next(self):
        p = self.win.project
        return bool(p and p.build.output_dir and p.build.output_name)


class SummaryPage(Page):
    title = "Check before building"
    intro = "This is an estimate. Nothing has been converted yet."
    next_text = "Build disc"

    def __init__(self, win):
        super().__init__(win)
        self.estimate = None
        self.task = None
        self.accept: Check | None = None

    def can_next(self):
        e = self.estimate
        return bool(e and e.fits and (self.accept is None or self.accept.isChecked()))

    def enter(self, previous):
        clear(self.lay)
        self.estimate, self.accept, self.advice = None, None, None
        self.lay.addWidget(label("Working out sizes…", "muted"))
        snapshot = model.Project.from_json(self.win.project.to_json())     # the thread gets its own copy
        backend = self.win.backend
        def work(_):
            e = backend.estimate(snapshot)
            splits = getattr(backend, "splits", None)
            return e, splits(snapshot) if splits and e.fits and e.discs > 1 else []
        self.split_text: list[str] = []
        task = self.task = Task(work, self)
        task.succeeded.connect(lambda e, t=task: t is self.task and self._show(e))
        task.failed.connect(lambda m, d, c, t=task: t is self.task and self._failed(m, d))
        self.win.start(task)
        self.win.recommend()

    def show_recommendation(self):
        """A warning at the top when the current choice is a bad idea for this disc."""
        rec, p = self.win.rec, self.win.project
        if not (rec and self.estimate and self.win.rec_key == recommendation.key(p)) or self.advice is None:
            return
        clear(self.advice)
        mine = rec["options"].get((p.build.profile, p.build.output))
        if mine and mine["warning"]:
            self.advice.addWidget(label(mine["warning"], "warn"))
            advised = self.win.suggested()
            if (p.build.profile, p.build.output) != advised:
                best = dict((k, t) for k, t, _ in PROFILES)[advised[0]]
                self.advice.addWidget(label(f"Recommended instead: {best}, {advised[1].upper()}."))
                self.advice.addLayout(row(button("Use the recommendation", self.win.use_recommendation)))

    def _failed(self, message, details):
        clear(self.lay)
        self.lay.addWidget(label(message, "bad"))
        self.lay.addStretch(1)
        self.win.show_error("The size could not be worked out", message, details)

    def _show(self, result):
        e, points = result
        clear(self.lay)
        self.estimate = e
        p = self.win.project
        kind = "GDI" if e.output == "gdi" else "CD-R (CDI)"
        head = label(f"{e.discs} {kind} disc{'s' * (e.discs != 1)}, {report.size_text(e.total_bytes)} in total", "h2")
        self.lay.addWidget(head)
        if e.fits and e.discs > 1:
            self.split_text = bk.split_sentences(p, e.discs, points)
            notice = Card("banner")
            notice.add(label(self.split_text[0], "h2"), *[label(x, "warn") for x in self.split_text[1:]],
                       *[label(x) for x in bk.disc_contents(p, e.plans, e.discs)])
            self.lay.addWidget(notice)
        self.advice = QVBoxLayout()
        self.lay.addLayout(self.advice)
        if not e.fits:
            more = ", or allow more discs in the advanced settings" if p.build.profile == "quality" else \
                   ", or choose another preset"
            self.lay.addWidget(label(f"This does not fit, so it cannot be built. Go back and leave something out{more}.", "bad"))
        cap = e.capacity_bytes
        for i, n in enumerate(e.disc_bytes, 1):
            pct = 100 * n / cap if cap else 0
            text = f"Disc {i}: {report.size_text(n)} of video, sound and menus, {pct:.0f} % of {report.size_text(cap)}" \
                   + (" - too much" if pct > 100 else "")
            bar = set_name(QProgressBar(), text)
            bar.setRange(0, 1000)
            bar.setValue(min(1000, int(pct * 10)))
            bar.setTextVisible(False)
            self.lay.addWidget(label(text))
            self.lay.addWidget(bar)
        if getattr(p.build, "fill_disc", True) and e.fits:
            self.lay.addWidget(label("The rest of each disc is filled up, so its full size is used.", "muted"))
        if e.seconds_estimate:
            self.lay.addWidget(label(f"Building takes about {report.span_text(e.seconds_estimate)} on this computer."))
        removed = list(e.removed) or removed_by_choices(p)
        notes = bk.unreported_notes(p, e)
        please = list(e.warnings)
        old = bk.will_replace(p, e.discs) if e.fits else []
        if old:
            please.insert(0, "Files that are already there will be replaced: " + ", ".join(map(str, old)))
        planned = bk.plan_lines(p, e)
        for heading, items in (("What will be different from the DVD", e.compromises + notes),
                               ("Please note", please), ("Not on the disc", removed),
                               ("Planned picture and sound", planned)):
            if items:
                card = Card()
                card.add(label(heading, "h2"), *[label(f"•  {x}") for x in items])
                self.lay.addWidget(card)
        if not (e.compromises or removed or notes):
            self.lay.addWidget(label("No title, track or menu that was found is left out.", "good"))
        if removed:
            self.accept = Check("I understand that the things listed under “Not on the disc” will be missing", False)
            self.accept.toggled.connect(lambda _: self.win.refresh())
            self.lay.addWidget(self.accept)
        self.lay.addStretch(1)
        self.win.refresh()
        self.show_recommendation()


class BuildPage(Page):
    title = "Building"
    intro = ""

    def __init__(self, win):
        super().__init__(win)
        self.task: Task | None = None
        self.relay = None
        self.started = 0.0
        self.stage = ""
        self.status = label("", "h2")
        self.overall = set_name(QProgressBar(), "Overall progress")
        self.overall.setRange(0, 1000)
        self.step = label()
        self.step_bar = set_name(QProgressBar(), "Current step")
        self.eta = label("", "muted")
        self.log = set_name(QPlainTextEdit(), "Build log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.log.setTabChangesFocus(True)
        self.log.setMinimumHeight(self.fontMetrics().height() * 8)
        self.cancel_button = button("Cancel build", self.cancel)
        self.resume_button = button("Resume build", self.start, primary=True)
        for w in (self.status, label("Overall"), self.overall, self.step, self.step_bar, self.eta):
            self.lay.addWidget(w)
        self.lay.addWidget(label("Details"))
        self.lay.addWidget(self.log, 1)
        self.lay.addLayout(row(self.cancel_button, self.resume_button))
        self.timer = QTimer(self, interval=1000, timeout=self._tick)

    def can_next(self):
        return False

    def enter(self, previous):
        if not self.task and previous != 4:
            self.log.clear()
            self.start()

    def start(self):
        if self.task:
            return
        win = self.win
        project = model.Project.from_json(win.project.to_json())
        work = bk.work_dir(project)
        backend = win.backend

        def run(task):
            out = Path(project.build.output_dir)
            out.mkdir(parents=True, exist_ok=True)
            result = backend.build(project, work, progress=task.progress, cancel=task.cancel)
            bk.tidy(project, result, out)
            try:
                paths = backend.report(project, result, out)
            except Exception:          # the disc exists; a report problem must not hide it
                logging.getLogger("dvdreamcast").exception("The report could not be written")
                paths = None
            return project, result, paths

        win.settings["pending_build"] = {"project": str(win.project_path), "work_dir": str(work),
                                         "name": project.build.output_name}
        self.relay = LogRelay()
        self.relay.setLevel(logging.WARNING)      # the engine's info lines are for build.log
        self.relay.line.connect(self.log.appendPlainText)
        logging.getLogger("dvdreamcast").addHandler(self.relay)
        self.stage, self.seen, self.started = "", set(), time.monotonic()
        self.overall.setValue(0)
        self.step_bar.setRange(0, 0)
        self.step_bar.show()
        self.status.setText("Building your disc…")
        self.status.setObjectName("h2")
        self._restyle()
        self.step.setText("Starting…")
        self.eta.setText("Estimating the time left…")
        self.task = Task(run, self)
        self.task.progressed.connect(self._progress)
        self.task.succeeded.connect(self._done)
        self.task.failed.connect(self._failed)
        self.cancel_button.setVisible(True)
        self.cancel_button.setEnabled(True)
        self.resume_button.hide()
        self.timer.start()
        win.start(self.task)
        win.refresh()

    def _restyle(self):
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)

    def _progress(self, f, msg):
        f = max(0.0, min(1.0, f))
        self.overall.setValue(int(f * 1000))
        # a percentage in the message is the current step's own progress
        m = re.search(r"(\d+(?:\.\d+)?)\s*%", msg)
        name = re.sub(r"\s*[\(\[]?\d+(?:\.\d+)?\s*%[\)\]]?", "", msg).strip(" :-")
        if m:
            self.step_bar.setRange(0, 100)
            self.step_bar.setValue(min(100, int(float(m[1]))))
        else:
            self.step_bar.setRange(0, 0)          # busy indicator
        if name and name != self.stage:
            self.stage = name
            self.step.setText(breakable(name))
            if name not in self.seen:
                self.seen.add(name)
                self.log.appendPlainText(name)

    def _tick(self):
        f, t = self.overall.value() / 1000, time.monotonic() - self.started
        if f > 0.02 and t > 5:
            self.eta.setText(f"About {report.span_text(t * (1 - f) / f)} left")

    def cancel(self):
        if self.task and not self.task.cancel.is_set() and self.win.confirm(
                "Cancel the build?", "Work already done is kept, so you can resume later.", "Cancel build",
                "Keep building"):
            if self.task:           # it may have finished while the question was open
                self.task.cancel.set()
                self.cancel_button.setEnabled(False)
                self.status.setText("Cancelling…")

    def _stop(self):
        self.timer.stop()
        logging.getLogger("dvdreamcast").removeHandler(self.relay)
        self.task = None
        self.step_bar.setRange(0, 100)
        self.step_bar.setValue(0)
        self.eta.setText("")
        self.cancel_button.hide()
        self.step_bar.hide()

    def _done(self, data):
        self._stop()
        project, result, paths = data
        self.win.result, self.win.report_paths = (project, result), paths
        if result.ok:
            self.win.settings["pending_build"] = None
        self.overall.setValue(1000)
        self.step_bar.setValue(100)
        self.status.setText("Finished")
        self.step.setText("")
        if not self.win.closing:
            self.win.go(5)

    def _failed(self, message, details, cancelled):
        self._stop()
        self.status.setText("Build cancelled" if cancelled else "The build stopped")
        self.status.setObjectName("h2" if cancelled else "bad")
        self._restyle()
        self.step.setText("" if cancelled else breakable(message))
        if not cancelled:
            self.log.appendPlainText(details)
            logfile = bk.work_dir(self.win.project) / "build.log"
            if logfile.is_file():
                details = f"Build log: {logfile}\n\n{details}"
                self.log.appendPlainText(f"Build log: {logfile}")
        self.resume_button.show()
        self.win.refresh()
        if not cancelled and not self.win.closing:
            self.win.show_error("The build stopped", message, details)


class ResultPage(Page):
    title = "Result"

    def enter(self, previous):
        clear(self.lay)
        project, r = self.win.result
        bad = [c for c in r.checks if not c.ok and c.level == "error"]
        good = r.ok and not bad
        self.lay.addWidget(label("Your disc was built" if good else "The build has problems. Do not rely on this disc.",
                                 "good" if good else "bad"))
        discs = len(r.actual_bytes) or r.estimate.discs
        text = f"{discs} {r.estimate.output.upper()} disc{'s' * (discs != 1)}"
        if r.actual_bytes:
            text += f", {report.size_text(sum(r.actual_bytes))}"
        if r.seconds:
            text += f", built in {report.span_text(r.seconds)}"
        card = Card()
        card.add(label(text, "h2"), *[label(str(i)) for i in r.images])
        several = len(r.images) > 1
        if good and r.estimate.output == "gdi":
            card.add(label(f"To play it: copy {'each disc folder' if several else 'the folder that holds this file'} to "
                           "your drive emulator’s memory card, or open the .gdi file in an emulator. GDEMU needs a number as "
                           "the folder’s name (02, 03, …); keep the names of the files in it."))
        elif good:
            card.add(label(f"To play it: burn {'each .cdi file to its own CD-R' if several else 'the .cdi file to a CD-R'} "
                           "with a program that understands CDI images."))
        if several:
            card.add(label(f"Split over {len(r.images)} discs. You will be asked to change discs.", "h2"),
                     *[label(x) for x in bk.disc_contents(project, r.plans, len(r.images))])
        cap = r.estimate.capacity_bytes
        for i, n in enumerate(r.actual_bytes if cap else [], 1):
            card.add(label(f"Disc {i} content: {report.size_text(n)}, {100 * n / cap:.0f} % of the disc."))
        for head, items in (("Changed", r.modified), ("Left out", r.removed), ("Not supported", r.unsupported)):
            if items:
                card.add(label(f"{head}: " + "; ".join(items)))
        self.lay.addWidget(card)
        h = []
        self.open_report = button("Open report", self._report, primary=True)
        self.open_report.setEnabled(bool(self.win.report_paths))
        self.open_folder = button("Open folder", self._folder, "Open the output folder")
        self.lay.addLayout(row(self.open_report, self.open_folder, button("Make another disc", self._again)))
        if not self.win.report_paths:
            self.lay.addWidget(label("The report could not be written.", "bad"))
        checks = Card()
        passed = sum(c.ok for c in r.checks)
        checks.add(label("Checks", "h2"),
                   label(f"{passed} of {len(r.checks)} automatic checks passed." if r.checks else "No checks were reported."))
        rest = QWidget()                      # passed checks are detail: shown on request
        rest_lay = QVBoxLayout(rest)
        rest_lay.setContentsMargins(0, 0, 0, 0)
        for c in r.checks:
            word, style = ("Passed", "good") if c.ok else \
                {"error": ("Failed", "bad"), "warning": ("Warning", "warn")}.get(c.level, ("Note", "muted"))
            line = QHBoxLayout()
            tag = label(word, style, wrap=False)
            tag.setMinimumWidth(self.fontMetrics().horizontalAdvance("Warning") + 16)
            line.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
            line.addWidget(label(c.name + (f": {c.detail}" if c.detail else "")), 1)
            (rest_lay if c.ok else checks.box).addLayout(line)
        if passed:
            self.all_checks = set_name(QPushButton("Show all checks"), "Show all checks")
            self.all_checks.setCheckable(True)
            self.all_checks.toggled.connect(rest.setVisible)
            checks.box.addLayout(row(self.all_checks))
        checks.add(rest)
        rest.hide()
        self.lay.addWidget(checks)
        conf = Card("banner")
        conf.add(label("What has been checked, and what has not", "h2"),
                 *[label(f"{v['level']}. {v['text']}") for v in report.verification(r)])
        self.lay.addWidget(conf)
        self.lay.addStretch(1)

    def _open(self, path):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.win.show_error("Could not open", f"Open this yourself:\n{path}")

    def _report(self):
        self._open(self.win.report_paths[0])

    def _folder(self):
        self._open(self.win.result[0].build.output_dir)

    def _again(self):
        self.win.project, self.win.result, self.win.reached = None, None, 0
        self.win.go(0)
