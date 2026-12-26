"""Report and command line against the fake backend."""
import json
from pathlib import Path
import pytest
from dvdreamcast import cli, model, report
from dvdreamcast.settings import Settings
from dvdreamcast.results import BuildResult, Check
from fakebackend import BuildError, Cancelled, DvdError, FakeBackend, project


@pytest.fixture
def iso(tmp_path):
    p = tmp_path / "film.iso"
    p.write_bytes(b"\0" * 5000)
    return p


def built(tmp_path, iso, **choose):
    p = project(iso)
    p.default_choices()
    p.build.output_dir = str(tmp_path)
    p.build.output_name = "x"
    for k, v in choose.items():
        setattr(p.build.titles["t001"], k, v)
    return p, FakeBackend().build(p, tmp_path / "w")


def test_report_content_and_escaping(tmp_path, iso):
    p, r = built(tmp_path, iso, audio=[0])
    h, j = report.write(p, r, tmp_path / "rep")
    text = h.read_text(encoding="utf-8")
    assert "<script" not in text and "Nanacast <b>" not in text and "Nanacast &lt;b&gt;" in text
    assert "http://" not in text and "https://" not in text            # self-contained
    for word in ("converted", "reconstructed", "modified", "unsupported", "removed", "<details>",
                 "Not tested on hardware", "2 of 3 automatic checks passed", "1 gave a warning"):
        assert word in text, word
    d = json.loads(j.read_text(encoding="utf-8"))
    rows = [x for s in d["sections"] for x in s["rows"]]
    german = [x for x in rows if "German" in x["item"] and "Title 1" in x["item"] and "commentary" in x["item"]]
    assert german[0]["label"] == "removed"
    assert [x["label"] for x in rows if x["item"] == "Menu: Bonus menu"] == ["unsupported"]   # not reported by build
    assert d["project"]["source"]["volume_id"] == "NANACAST" and d["result"]["ok"]


def test_report_never_overclaims(tmp_path, iso):
    p, _ = built(tmp_path, iso)
    empty = BuildResult(ok=False)
    text = report.write(p, empty, tmp_path)[0].read_text(encoding="utf-8")
    assert "Your disc was built" not in text and "did not finish successfully" in text
    d = json.loads(next(tmp_path.glob("*_report.json")).read_text(encoding="utf-8"))
    assert not [x for s in d["sections"] for x in s["rows"] if x["label"] == "converted"]
    empty.ok, empty.checks = True, [Check("Boot file", False, "missing")]
    text = report.write(p, empty, tmp_path)[0].read_text(encoding="utf-8")
    assert "The build has problems" in text


def test_formatting():
    assert report.time_text(1418000) == "23:38" and report.time_text(3_723_000) == "1:02:03"
    assert report.size_text(1_100_000_000) == "1.10 GB" and report.lang_name("") == "Unknown language"
    assert report.safe_name("../..\\a b:c") == "a_b_c"


def test_settings_survive_damage(tmp_path):
    f = tmp_path / "s.json"
    f.write_text('{"recent": 5, "output": "cdi"')
    assert Settings(f)["recent"] == []
    f.write_text('{"recent": 5, "output": "cdi"}')
    s = Settings(f)
    assert s["recent"] == [] and s["output"] == "cdi"
    for i in range(12):
        s.add_recent(tmp_path / f"{i}.json")
    assert len(Settings(f)["recent"]) == 8 and Settings(f)["recent"][0].endswith("11.json")


def test_cli(tmp_path, iso, capsys):
    b = FakeBackend()
    pj = tmp_path / "project.json"
    assert cli.main(["analyze", str(iso), "-o", str(pj)], b) == 0
    assert "subtitle 1: German" in capsys.readouterr().out
    assert cli.main(["estimate", str(pj), "--output", "cdi", "--audio", "t001:0", "--subs", "none"], b) == 0
    assert cli.main(["estimate", str(pj), "--json"], b) == 0
    assert cli.main(["build", str(pj), "--output", "cdi", "--profile", "content", "--titles", "1", "--audio", "0",
                     "--out", str(tmp_path / "out")], b) == 0
    out = capsys.readouterr().out
    assert "Not tested on a real console" in out
    p = b.built[-1]
    assert p.build.output == "cdi" and p.build.profile == "content"
    assert p.build.titles["t001"].audio == [0] and not p.build.titles["t002"].include
    image = next((tmp_path / "out").glob("*.cdi"))
    assert cli.main(["validate", str(image)], b) == 0
    image.write_text("broken")
    assert cli.main(["validate", str(image)], b) == 3


def test_cli_errors(tmp_path, iso, capsys):
    b = FakeBackend()
    assert cli.main(["estimate", str(tmp_path / "no.iso")], b) == 2
    assert cli.main(["estimate", str(iso), "--audio", "9"], b) == 2
    assert cli.main(["estimate", str(iso), "--titles", "t009"], b) == 2
    assert cli.main(["build", str(iso)], b) == 2
    assert cli.main(["bogus"], b) == 2
    b.fits = False
    assert cli.main(["build", str(iso), "--out", str(tmp_path)], b) == 3
    b.fits = True
    for exc, code, word in ((DvdError("Copy protected."), 1, "Copy protected."), (Cancelled(), 130, "Cancelled"),
                            (ValueError("boom"), 1, "something went wrong")):
        b.fail = {"analyze": exc}
        assert cli.main(["analyze", str(iso)], b) == code
        assert word in capsys.readouterr().err
    b.fail = {"build": BuildError("No space.")}
    assert cli.main(["build", str(iso), "--out", str(tmp_path)], b) == 1
