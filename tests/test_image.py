"""Disc images: fields, round trips, limits, damaged images. Boot tests are in test_image_boot.py."""
import binascii, hashlib, random, shutil, struct, subprocess, threading
from pathlib import Path
import pytest
from dvdreamcast import image
from dvdreamcast.image import common, ipbin, read

KOS = Path("/opt/toolchains/kos/utils")
rnd = random.Random(7).randbytes
BOOT, BIG, SMALL = rnd(300001), rnd(3 * 1024 * 1024 + 5), b"project"
FILES = [("1ST_READ.BIN", BOOT), ("PROJECT.DCM", SMALL), ("T001_01.DCV", BIG), ("EMPTY", b"")]


def build(kind, d, files=FILES, **kw):
    if kind == "gdi":
        return image.make_gdi(files, d, "disc", "My Film", **kw)
    return image.make_cdi(files, d / "disc.cdi", "My Film", **kw)


def bad(path):
    return {c.name for c in image.validate_image(path) if not c.ok}


@pytest.fixture
def small_gd(monkeypatch):
    """A GD-ROM of 16 MB instead of 1 GB, for tests that copy and change whole images."""
    for m in (common, read):
        monkeypatch.setattr(m, "GD_END", 45000 + 8000)


@pytest.fixture(scope="module", params=["gdi", "cdi"])
def made(request, tmp_path_factory):
    return request.param, build(request.param, tmp_path_factory.mktemp(request.param))


def test_valid_and_extracts(made, tmp_path):
    kind, p = made
    assert bad(p) == set()
    assert sorted(n for n, _ in image.list_files(p)) == sorted(n for n, _ in FILES)
    boot = image.read_file(p, "1ST_READ.BIN")
    assert (image.descramble(boot) if kind == "cdi" else boot) == BOOT
    assert boot != BOOT or kind == "gdi"
    assert image.read_file(p, "PROJECT.DCM") == SMALL and image.read_file(p, "EMPTY") == b""
    image.extract_file(p, "T001_01.DCV", tmp_path / "x")
    assert (tmp_path / "x").read_bytes() == BIG
    with pytest.raises(image.ImageError, match="not on this disc"):
        image.read_file(p, "NOPE.BIN")


def test_iso_and_boot_sector_fields(made):
    kind, p = made
    img = read.Image(p)
    base = 45000 if kind == "gdi" else 11702
    assert img.data.lba == base
    ip, pvd = img.read(base, 16), img.read(base + 16)
    assert ip[:0x20] == b"SEGA SEGAKATANA SEGA ENTERPRISES"
    assert ip[0x25:0x30] == (b"GD" if kind == "gdi" else b"CD") + b"-ROM1/1  "
    assert ip[0x20:0x24] == b"%04X" % binascii.crc_hqx(ip[0x40:0x50], 0xFFFF)
    assert ip[0x30:0x40] == b"JUE     E000F10 " and ip[0x60:0x70] == b"1ST_READ.BIN    "
    assert ip[0x80:0x100] == b"My Film".ljust(128)
    toc = ip[0x104:0x108]
    assert toc == (struct.pack("<I", 45150)[:3] + b"\x41" if kind == "gdi" else bytes(4))
    assert pvd[:8] == b"\x01CD001\x01\x00" and pvd[40:47] == b"MY_FILM"
    assert pvd[128:132] == b"\x00\x08\x08\x00" and pvd[158:162] == struct.pack("<I", base + 20)
    assert pvd[162:166] == struct.pack(">I", base + 20)
    root = img.read(base + 20)
    assert b"T001_01.DCV;1" in root and b"EMPTY.;1" in root
    assert img.files()["1ST_READ.BIN"][0] == (549000 - common.nsec(len(BOOT)) if kind == "gdi" else base + 64)


def test_multi_disc(tmp_path):
    for kind, tag in (("gdi", b"GD-ROM2/3"), ("cdi", b"CD-ROM2/3")):
        p = build(kind, tmp_path / kind, disc=(2, 3))
        img = read.Image(p)
        assert img.read(img.data.lba)[0x25:0x2E] == tag
    with pytest.raises(image.ImageError):
        build("gdi", tmp_path, disc=(3, 2))


def test_gdi_tracks(tmp_path):
    p = build("gdi", tmp_path)
    assert p == tmp_path / "disc" / "disc.gdi"
    assert p.read_text().split("\n")[:4] == ["3", "1 0 4 2048 track01.bin 0", "2 450 0 2352 track02.raw 0",
                                             "3 45000 4 2048 track03.bin 0"]
    assert (p.parent / "track01.bin").stat().st_size == 300 * 2048
    assert (p.parent / "track02.raw").stat().st_size == 302 * 2352
    assert (p.parent / "track03.bin").stat().st_size == (549150 - 45000) * 2048
    assert not list(p.parent.glob("*.part"))


def test_deterministic(tmp_path):
    for kind in ("gdi", "cdi"):
        a, b = build(kind, tmp_path / "a"), build(kind, tmp_path / "b")
        pairs = [(a, b)] if kind == "cdi" else [(x, b.parent / x.name) for x in a.parent.iterdir()]
        for x, y in pairs:
            assert hashlib.sha1(x.read_bytes()).digest() == hashlib.sha1(y.read_bytes()).digest()


def test_sources_from_paths_progress_and_names(tmp_path):
    (tmp_path / "boot").write_bytes(BOOT)
    seen = []
    p = image.make_gdi([("1ST_READ.BIN", tmp_path / "boot"), ("A.BIN", str(tmp_path / "boot"))], tmp_path, "CON: a?",
                       "t", progress=lambda f, m: seen.append(f))
    assert image.read_file(p, "A.BIN") == BOOT and seen == sorted(seen) and seen[-1] == 1.0
    assert p.name == "disc.gdi" and not set('<>:"?*') & set(p.parent.name)


@pytest.mark.parametrize("files, message", [
    ([("1ST_READ.BIN", b"x"), ("A.BIN", Path("/nonexistent/a"))], "missing"),
    ([("A.BIN", b"x")], "player program"),
    ([("1ST_READ.BIN", b"x"), ("lower.bin", b"")], "8.3"),
    ([("1ST_READ.BIN", b"x"), ("TOOLONGNAME.BIN", b"")], "8.3"),
    ([("1ST_READ.BIN", b"x"), ("A.BIN", b""), ("A.BIN", b"")], "twice"),
])
def test_input_errors(tmp_path, files, message):
    for kind in ("gdi", "cdi"):
        with pytest.raises(image.ImageError, match=message):
            build(kind, tmp_path, files)


def test_cancel_leaves_nothing(tmp_path):
    ev = threading.Event()
    ev.set()
    for kind in ("gdi", "cdi"):
        with pytest.raises(image.Cancelled):
            build(kind, tmp_path, cancel=ev)
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


@pytest.mark.parametrize("kind, minutes, expect", [
    ("gdi", 80, (549150 - 150 - 45000 - 64) * 2048),
    ("cdi", 80, (80 * 4500 - 225 - 11702 - 64 - 150) * 2048),
    ("cdi", 74, (74 * 4500 - 225 - 11702 - 64 - 150) * 2048),
])
def test_capacity_is_exact(tmp_path, kind, minutes, expect):
    cap = image.capacity(kind, minutes)
    assert cap == expect
    big = tmp_path / "big"
    with open(big, "wb") as f:                      # sparse: plan() only looks at sizes
        f.truncate(cap - 2048)
    files = [("1ST_READ.BIN", b"x"), ("BIG.DCV", big)]
    _, used = common.plan(files, kind, minutes)
    end = (45000 + used) if kind == "gdi" else (11702 + used + 150)
    assert end == (549150 if kind == "gdi" else minutes * 4500 - 225)
    with open(big, "r+b") as f:
        f.truncate(cap - 2047)
    with pytest.raises(image.ImageError, match="does not fit"):
        common.plan(files, kind, minutes)


def flip(path, offset):
    with open(path, "r+b") as f:
        f.seek(offset)
        b = f.read(1)
        f.seek(offset)
        f.write(bytes([b[0] ^ 0x40]))


def test_damaged_gdi(tmp_path, small_gd):
    good = build("gdi", tmp_path / "good").parent

    def copy(name):
        shutil.copytree(good, tmp_path / name)
        return tmp_path / name / "disc.gdi"
    lba = read.Image(good / "disc.gdi").files()["T001_01.DCV"][0] - 45000
    p = copy("data")
    flip(p.parent / "track03.bin", lba * 2048 + 1000)
    assert bad(p) == {"File contents"}
    p = copy("cut")
    with open(p.parent / "track03.bin", "r+b") as f:
        f.truncate((lba + 10) * 2048)
    assert "File system" in bad(p)
    p = copy("odd")
    with open(p.parent / "track03.bin", "r+b") as f:
        f.truncate(12345)
    assert bad(p) == {"Image tracks"}
    p = copy("ip")
    flip(p.parent / "track03.bin", 0x41)
    assert bad(p) == {"Boot sector (IP.BIN)"}
    p = copy("pvd")
    flip(p.parent / "track03.bin", 16 * 2048 + 80)
    assert "File system" in bad(p)
    p = copy("low")
    flip(p.parent / "track01.bin", 20 * 2048 + 68 + 2)
    assert bad(p) == {"Player file access (/cd)"}
    p = copy("gone")
    (p.parent / "track02.raw").unlink()
    assert bad(p) == {"Image tracks"}
    p.write_text("rubbish")
    assert bad(p) == {"Image tracks"}
    assert bad(tmp_path / "none.gdi") == {"Image tracks"}


def test_damaged_cdi(tmp_path):
    good = build("cdi", tmp_path)
    data = read.Image(good).data
    p = tmp_path / "x.cdi"
    for off, expected in ((1000 * 2336 + 500, {"File contents", "Sector error codes"}),
                          (100 * 2336 + 2200, {"Sector error codes"}),      # parity byte only
                          (100 * 2336 + 2, {"Sector error codes"})):        # sub-header
        shutil.copy(good, p)
        flip(p, data.offset + off)
        assert bad(p) == expected, off
    for size in (0, 7, 5000, good.stat().st_size // 2, good.stat().st_size - 1):
        shutil.copy(good, p)
        with open(p, "r+b") as f:
            f.truncate(size)
        assert bad(p) == {"Image tracks"}
    raw = good.read_bytes()                         # cut the middle out but keep the trailer
    p.write_bytes(raw[:3_000_000] + raw[-2000:])
    assert bad(p) == {"Image tracks"}


def test_cdi_descriptor_fields(tmp_path):
    """Every record at its place, up to the disc information that only some programs read."""
    p = build("cdi", tmp_path, [("1ST_READ.BIN", b"x" * 100)])
    raw = p.read_bytes()
    size = struct.unpack("<I", raw[-4:])[0]
    d, pos = raw[-size:], 0

    def take(fmt):
        nonlocal pos
        pos += struct.calcsize("<" + fmt)
        return struct.unpack_from("<" + fmt, d, pos - struct.calcsize("<" + fmt))

    def header():
        assert take("20s")[0] == bytes([0, 0, 1, 0, 0, 0, 255, 255, 255, 255]) * 2
        assert take("BBBB") == (0xAB, 0, 0x10, 2)                  # last: tracks on the disc
        assert take(f"{take('B')[0]}s") == (b"disc.cdi",)
        assert take("11xIII") == (2, 0, 0x80000000) and take("IHH") == (360000, 0, 0x98)     # medium type: CD
    n = 302                                                        # smallest data track
    assert take("B") == (2,)
    for session, mode, lba, length, code, ctl in ((0, 0, 0, 302, 2, 0), (1, 2, 11702, n, 1, 4)):
        assert take("BHI") == (0, 1, 0)
        header()
        assert take("HIII2x") == (2, 150, length, 0)               # indexes, no CD-Text
        assert take("I4xIIII16x") == (mode, session, 0, lba, 150 + length)
        assert take("IIxI4x12xI") == (code, ctl, 150 + length, 0)
        assert take("x8sIIIII42x4s12x") == (b"\xff" * 8, 1, 0x80, 2, 0x10, 44100, b"\xff" * 4)
        assert take("B5xBxI") == (mode, 0, lba)
    assert take("BHI") == (0, 0, 0)                                # a session without tracks ends the list
    header()
    assert take("I") == (11702 + n + 150,)
    assert take(f"{take('B')[0]}s") == (b"My Film",)
    assert take("BII") == (0, 1, 1) and not any(take("29s")[0])
    assert take("II") == (0x80000006, size) and pos == size


def test_validator_never_raises(tmp_path, small_gd):
    r = random.Random(3)
    cdi = build("cdi", tmp_path, [("1ST_READ.BIN", b"x" * 100)])
    gdi = build("gdi", tmp_path, [("1ST_READ.BIN", b"x" * 100)])
    raw, t3 = cdi.read_bytes(), (gdi.parent / "track03.bin").read_bytes()
    trailer = struct.unpack("<I", raw[-4:])[0]
    for _ in range(60):
        b = bytearray(raw)
        for _ in range(4):
            b[len(b) - r.randrange(1, trailer)] = r.randrange(256)
        cdi.write_bytes(b)
        assert image.validate_image(cdi)
        b = bytearray(t3)
        for _ in range(6):
            b[r.choice((16, 18, 20)) * 2048 + r.randrange(220)] = r.randrange(256)
        (gdi.parent / "track03.bin").write_bytes(b)
        assert image.validate_image(gdi)


@pytest.mark.skipif(not (KOS / "scramble/scramble").exists(), reason="KOS scramble tool not installed")
def test_scramble_matches_kos(tmp_path):
    for size in (0, 31, 32, 5000, 1 << 20, (2 << 20) + 12345):
        data = rnd(size)
        (tmp_path / "a").write_bytes(data)
        if size:
            subprocess.run([KOS / "scramble/scramble", tmp_path / "a", tmp_path / "b"], check=True)
            assert image.scramble(data) == (tmp_path / "b").read_bytes(), size
        assert image.descramble(image.scramble(data)) == data


@pytest.mark.skipif(not (KOS / "makeip/makeip").exists(), reason="KOS makeip not installed")
def test_ip_matches_makeip(tmp_path):
    subprocess.run([KOS / "makeip/makeip", "-f", "-d", ipbin.DATE, "-i", "CD-ROM1/1", "-n", ipbin.PRODUCT, "-c",
                    "DVDREAMCAST", "-g", "My Film", tmp_path / "IP.BIN"], check=True, capture_output=True)
    assert ipbin.make_ip("My Film", False) == (tmp_path / "IP.BIN").read_bytes()


@pytest.mark.parametrize("kind", ["gdi", "cdi"])
def test_filled_disc_has_full_size_and_media_at_the_edge(tmp_path, kind):
    kw = {"minutes": 4} if kind == "cdi" else {}               # a very short CD-R keeps the test fast
    files = [("1ST_READ.BIN", BOOT), ("T001_01.DCV", BIG), ("PROJECT.DCM", SMALL), ("M001.DCV", b"m" * 5000)]
    p = build(kind, tmp_path, files, fill=True, **kw)
    assert not bad(p)
    img = read.Image(p)
    end = 549150 if kind == "gdi" else 4 * 4500 - 225
    assert img.data.lba + img.data.sectors == end
    at = {n: v[0] for n, v in img.files().items()}
    last = end - 150 - (common.nsec(len(BOOT)) if kind == "gdi" else 0)
    assert at["M001.DCV"] == last - 3 and at["T001_01.DCV"] == last - 3 - common.nsec(len(BIG))
    assert at["1ST_READ.BIN"] == (last if kind == "gdi" else img.data.lba + 64) and at["PROJECT.DCM"] < img.data.lba + 300
    assert image.read_file(p, "T001_01.DCV") == BIG and not any(img.read(img.data.lba + 1000, 100))
    size = sum(f.stat().st_size for f in p.parent.iterdir()) if kind == "gdi" else p.stat().st_size
    need = image.image_bytes(kind, 0, kw.get("minutes", 80), True)
    assert 0 <= need - size < 8192
    ev = threading.Event()
    ev.set()
    assert "cancelled" in {c.detail for c in image.validate_image(p, ev)}


def test_fill_without_media_and_without_room(tmp_path, monkeypatch):
    p = build("cdi", tmp_path, [("1ST_READ.BIN", b"x")], fill=True, minutes=4)
    assert not bad(p) and read.Image(p).data.sectors == 4 * 4500 - 225 - 11702
    monkeypatch.setattr(common.shutil, "disk_usage", lambda q: type("U", (), {"free": 1000})())
    for kind in ("gdi", "cdi"):
        with pytest.raises(image.ImageError, match="free disk space"):
            build(kind, tmp_path, fill=True)


def test_long_names_and_large_sets(tmp_path):
    from dvdreamcast.image.gdi import safe_stem
    for n in (10, 47, 57, 75, 200):
        stems = [safe_stem("N" * n + f" (disc {d} of 9)") for d in range(1, 10)]
        assert len(set(stems)) == 9 and all(len(s) <= 64 and s.endswith("of 9)") for s in stems)
    assert safe_stem("CON") == "_CON" and safe_stem("...") == "disc" and safe_stem("x" * 99) == "x" * 64
    with pytest.raises(image.ImageError, match="up to 9"):
        build("cdi", tmp_path, disc=(1, image.MAX_DISCS + 1))


def test_gdi_starts_on_a_console(tmp_path):
    """What real hardware asks for beyond the emulators: the program at the end of the GD-ROM, the file name disc.gdi."""
    for fill in (False, True):
        p = image.make_gdi([("1ST_READ.BIN", BOOT), ("A.DAT", SMALL), ("M001.DCV", BIG)], tmp_path, f"A long name {fill}", "t", fill=fill)
        lba, size = read.Image(p).files()["1ST_READ.BIN"][:2]
        assert p.name == "disc.gdi" and lba + common.nsec(size) == 549000 and not bad(p)
        assert image.read_file(p, "1ST_READ.BIN") == BOOT
    old = p.with_name("film.gdi")
    p.rename(old)
    assert bad(old) == {"Track layout"}
    old = tmp_path / "Film" / "Film.gdi"                          # made by version 1.0.0
    old.parent.mkdir()
    old.write_text("x")
    p = image.make_gdi([("1ST_READ.BIN", BOOT)], tmp_path, "Film", "t")
    assert p.exists() and not old.exists()
