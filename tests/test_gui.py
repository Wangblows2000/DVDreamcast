"""Drive the whole wizard offscreen against the fake backend. Set DVDC_SHOTS=folder to save screenshots."""
import os, time
from pathlib import Path
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from dvdreamcast.gui import theme
from dvdreamcast.gui.window import BUILD, IMPORT, OUTPUT, RESULT, REVIEW, SUMMARY, MainWindow
from dvdreamcast.settings import Settings
from fakebackend import BuildError, DvdError, FakeBackend


@pytest.fixture(scope="session")
def app():
    a = QApplication.instance() or QApplication([])
    theme.apply(a, dark=False)
    return a


class Win(MainWindow):
    """Dialogs are recorded instead of shown."""
    errors: list
    answer = True

    def show_error(self, title, message, details=""):
        self.errors.append((title, message, details))

    def confirm(self, *a):
        return self.answer

    split = "split"

    def ask_split(self, discs):
        return self.split


def wait(app, cond, timeout=20):
    end = time.monotonic() + timeout
    while not cond():
        app.processEvents()
        time.sleep(0.005)
        assert time.monotonic() < end, "timed out"
    app.processEvents()


def idle(app, win):
    wait(app, lambda: not win.tasks)


def make(app, tmp_path, **kw):
    iso = tmp_path / "film.iso"
    iso.write_bytes(b"\0" * 100_000)
    win = Win(FakeBackend(**kw), Settings(tmp_path / "cfg" / "settings.json"))
    win.errors = []
    win.show()
    return win, iso


def to_review(app, win, iso):
    win.open_path(iso)
    wait(app, lambda: win.step == REVIEW)
    idle(app, win)


def to_summary(app, win, tmp_path):
    win.next.click()
    assert win.step == OUTPUT
    page = win.pages[OUTPUT]
    page.folder.setText(str(tmp_path / "out"))
    page._set("output_dir", str(tmp_path / "out"))
    win.next.click()
    assert win.step == SUMMARY
    idle(app, win)


def confirm_removals(win):
    s = win.pages[SUMMARY]
    if s.accept:
        s.accept.setChecked(True)


def test_full_wizard(app, tmp_path):
    win, iso = make(app, tmp_path)
    assert not win.next.isEnabled()
    to_review(app, win, iso)
    review = win.pages[REVIEW]
    p = win.project
    assert all(c.include and c.audio and c.subs == [s.index for s in p.title(t).subs]
               for t, c in p.build.titles.items())          # nothing unticked by default
    assert all(box.isChecked() for box in review.track_checks.values())
    review.track_checks["t001", "audio", 1].setChecked(False)
    assert p.build.titles["t001"].audio == [0]
    to_summary(app, win, tmp_path)
    summary = win.pages[SUMMARY]
    assert summary.accept and not win.next.isEnabled()      # removal must be confirmed
    confirm_removals(win)
    assert win.next.isEnabled()
    win.next.click()
    wait(app, lambda: win.step == RESULT)
    idle(app, win)
    project, result = win.result
    assert result.ok and Path(result.images[0]).is_file()
    assert all(Path(x).is_file() for x in win.report_paths)
    assert not list((tmp_path / "out").glob("dvdreamcast-work-*"))
    assert win.settings["pending_build"] is None
    assert win.settings["recent"] and Path(win.settings["last_project"]).is_file()
    assert not win.errors

    # the autosaved project reopens with the user's choices
    again = Win(FakeBackend(), Settings(tmp_path / "cfg" / "settings.json"))
    again.errors = []
    again.open_path(win.settings["recent"][0])
    assert again.step == REVIEW and again.project.build.titles["t001"].audio == [0]
    idle(app, again)


def test_analyze_error_and_cancel(app, tmp_path):
    win, iso = make(app, tmp_path)
    win.backend.fail["analyze"] = DvdError("This disc is copy protected.")
    win.open_path(iso)
    idle(app, win)
    assert win.step == IMPORT and win.errors[-1][1] == "This disc is copy protected." and "Traceback" in win.errors[-1][2]
    win.backend.fail = {"analyze": KeyError("x")}
    win.open_path(iso)
    idle(app, win)
    assert "Something went wrong" in win.errors[-1][1]
    win.errors.clear()
    win.backend.fail, win.backend.delay = {}, 0.05
    win.open_path(iso)
    app.processEvents()
    win.pages[IMPORT].cancel()
    idle(app, win)
    assert win.project is None and not win.errors


def test_bad_project_file(app, tmp_path):
    win, _ = make(app, tmp_path)
    bad = tmp_path / "x.json"
    bad.write_text("{nope")
    win.open_path(bad)
    assert win.errors and win.step == IMPORT


def test_estimate_error_and_no_fit(app, tmp_path):
    win, iso = make(app, tmp_path)
    to_review(app, win, iso)
    win.backend.fits = False
    to_summary(app, win, tmp_path)
    assert not win.next.isEnabled()
    win.back.click()
    win.backend.fail["estimate"] = BuildError("No ffmpeg.")
    win.next.click()
    idle(app, win)
    assert win.errors[-1][1] == "No ffmpeg." and not win.next.isEnabled()


def test_build_error_cancel_resume(app, tmp_path):
    win, iso = make(app, tmp_path)
    to_review(app, win, iso)
    to_summary(app, win, tmp_path)
    confirm_removals(win)
    win.backend.fail["build"] = BuildError("The disk is full.")
    win.next.click()
    idle(app, win)
    page = win.pages[BUILD]
    assert win.step == BUILD and page.resume_button.isVisible() and win.errors[-1][1] == "The disk is full."
    assert win.settings["pending_build"]

    win.backend.fail, win.backend.delay = {}, 0.05
    page.resume_button.click()
    assert win.building and not win.back.isEnabled() and not win.steps.button(REVIEW).isEnabled()
    win.answer = False
    page.cancel_button.click()
    assert not page.task.cancel.is_set()             # "keep building"
    win.close()                                      # closing asks; answered "keep building"
    assert win.isVisible() and win.building
    win.answer = True
    page.cancel_button.click()
    idle(app, win)
    assert page.status.text() == "Build cancelled" and win.settings["pending_build"]

    # a new window offers to resume it
    w2 = Win(FakeBackend(), Settings(tmp_path / "cfg" / "settings.json"))
    w2.errors = []
    w2.show()
    w2.offer_resume()
    assert w2.pages[IMPORT].resume.isVisible()
    w2.pages[IMPORT].resume_build()
    idle(app, w2)
    assert w2.step == SUMMARY
    confirm_removals(w2)
    w2.next.click()
    wait(app, lambda: w2.step == RESULT)
    idle(app, w2)
    assert w2.settings["pending_build"] is None
    w2.close()


def test_quit_during_build(app, tmp_path):
    win, iso = make(app, tmp_path, delay=0.0)
    to_review(app, win, iso)
    to_summary(app, win, tmp_path)
    confirm_removals(win)
    win.backend.delay = 0.05
    win.next.click()
    win.close()
    assert not win.isVisible()
    wait(app, lambda: not win.tasks)
    assert win.settings["pending_build"]


def test_report_failure_still_shows_result(app, tmp_path):
    win, iso = make(app, tmp_path)
    to_review(app, win, iso)
    to_summary(app, win, tmp_path)
    confirm_removals(win)
    win.backend.fail["report"] = OSError("nope")
    win.next.click()
    wait(app, lambda: win.step == RESULT)
    idle(app, win)
    assert not win.pages[RESULT].open_report.isEnabled()


def test_keyboard_and_names(app, tmp_path):
    from PySide6.QtWidgets import (QAbstractButton, QComboBox, QLineEdit, QListWidget, QPlainTextEdit, QProgressBar,
                                   QRadioButton, QSpinBox)
    win, iso = make(app, tmp_path)
    to_review(app, win, iso)
    to_summary(app, win, tmp_path)
    for page in win.pages[:4]:
        kinds = (QAbstractButton, QLineEdit, QSpinBox, QComboBox, QListWidget, QProgressBar, QPlainTextEdit)
        for w in [w for k in kinds for w in page.findChildren(k)]:
            assert w.accessibleName() or getattr(w, "text", lambda: "")(), (type(page).__name__, w)
            # Qt gives Tab focus to the checked radio button only; arrows move within the group
            if not isinstance(w, QProgressBar) and not (isinstance(w, QRadioButton) and not w.isChecked()):
                assert w.focusPolicy() & Qt.FocusPolicy.TabFocus, w
    win.go(OUTPUT)
    win.activateWindow()
    gdi = win.pages[OUTPUT].choices["gdi"].radio
    gdi.setFocus()
    QTest.keyClick(gdi, Qt.Key.Key_Right)
    assert win.project.build.output == "cdi"


SHOTS = os.environ.get("DVDC_SHOTS")


@pytest.mark.skipif(not SHOTS, reason="set DVDC_SHOTS to save screenshots")
@pytest.mark.parametrize("dark,many,size", [(False, False, None), (True, False, None), (False, True, (1000, 700)),
                                             (True, True, (1000, 700))])
def test_screenshots(app, tmp_path, dark, many, size):
    theme.apply(app, dark)
    out = Path(SHOTS)
    out.mkdir(parents=True, exist_ok=True)
    tag = f"{'dark' if dark else 'light'}{'-many' if many else ''}"
    win, iso = make(app, tmp_path, many=many)
    win.resize(*(size or (1000, 760)))

    def shot(name):
        for _ in range(5):
            app.processEvents()
        win.grab().save(str(out / f"{tag}-{name}.png"))

    shot("1-import")
    to_review(app, win, iso)
    shot("2-review")
    bar = win.stack.currentWidget().verticalScrollBar()
    bar.setValue(bar.maximum())
    shot("2-review-end")
    win.next.click()
    win.pages[OUTPUT].toggle.setChecked(False)
    shot("3-output")
    win.pages[OUTPUT].toggle.setChecked(True)
    shot("3-output-adv")
    bar = win.stack.currentWidget().verticalScrollBar()
    bar.setValue(bar.maximum())
    shot("3-output-adv-end")
    win.back.click()
    win.pages[REVIEW].track_checks["t001", "audio", 1].setChecked(False)
    to_summary(app, win, tmp_path)
    shot("4-summary")
    confirm_removals(win)
    win.backend.delay = 0.1
    win.next.click()
    wait(app, lambda: win.pages[BUILD].overall.value() > 300)
    shot("5-build")
    win.backend.fail["build"] = BuildError("There is not enough free space in the output folder.")
    win.backend.delay = 0
    wait(app, lambda: not win.tasks)
    shot("5-build-failed")
    win.backend.fail = {}
    win.pages[BUILD].resume_button.click()
    wait(app, lambda: win.step == RESULT)
    idle(app, win)
    shot("6-result")
    w2 = Win(FakeBackend(), win.settings)
    w2.errors = []
    w2.settings["pending_build"] = {"project": str(win.project_path), "name": "Holiday film", "work_dir": ""}
    w2.resize(*(size or (1000, 760)))
    w2.show()
    w2.offer_resume()
    for _ in range(5):
        app.processEvents()
    w2.grab().save(str(out / f"{tag}-1-import-recent.png"))
    theme.apply(app, False)


def test_split_must_be_confirmed_and_replacing_is_announced(app, tmp_path):
    win, iso = make(app, tmp_path)
    to_review(app, win, iso)
    real = win.backend.estimate

    def two(p):
        e = real(p)
        e.discs, e.disc_bytes = 2, [e.total_bytes // 2] * 2
        return e
    win.backend.estimate = two
    win.project.build.profile = "quality"
    name = win.project.disc_title() + " (disc 1 of 2)"
    old = tmp_path / "out" / name / f"{name}.gdi"
    old.parent.mkdir(parents=True)
    old.write_text("x")
    to_summary(app, win, tmp_path)
    idle(app, win)
    summary = win.pages[SUMMARY]
    assert "split over 2 discs" in summary.split_text[0]
    from PySide6.QtWidgets import QLabel
    assert any("will be replaced" in w.text().replace("\u200b", "") for w in summary.findChildren(QLabel))
    confirm_removals(win)
    win.split = ""
    win.next.click()
    assert win.step == SUMMARY and not win.building
    win.split = "one"
    win.next.click()
    idle(app, win)
    assert win.step == SUMMARY and win.project.build.profile == "balanced"
