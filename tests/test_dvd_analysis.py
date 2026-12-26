"""Whole-disc analysis on synthetic images: structure, titles, navigation graph, damage."""
import json
import os
import random
import struct
import threading
import time

import numpy as np
import pytest

from test_dvd_builder import *
from dvdreamcast import dvd
from dvdreamcast.dvd import probe, reader, spu
from dvdreamcast.model import Project

REAL = Path(os.environ.get("DVDC_TEST_ISO", "~/nanacast.iso")).expanduser()


def check(p):
    """Invariants every project must satisfy."""
    n, ids = len(p.nav.nodes), {m.id for m in p.menus}
    assert 0 <= p.nav.first_play < n and (p.nav.root is None or 0 <= p.nav.root < n)
    for x in p.nav.nodes:
        assert all(0 <= t < n for t in x.targets + [e for e in (x.next, x.menu_node) if e is not None])
        if x.type == "menu":
            m = p.menu(x.menu)
            assert x.menu in ids and len(x.targets) == len(m.buttons)
            assert not m.buttons or 0 <= x.button < len(m.buttons)
            assert x.next is not None or m.still_ms is None or m.loops
        if x.type == "play":
            t = p.title(x.title)
            assert 0 <= x.chapter < len(t.chapters) and (x.end_chapter is None or x.chapter < x.end_chapter <= len(t.chapters))
    for i in range(n):                               # user control is always reached
        seen = set()
        while p.nav.nodes[i].type == "menu" and not p.nav.nodes[i].targets:
            assert i not in seen
            seen.add(i)
            i = p.nav.nodes[i].next
    for t in p.titles:
        assert t.chapters[0].start_ms == 0 and sum(c.duration_ms for c in t.cells) == t.duration_ms
    for m in p.menus:
        assert all(b.label for b in m.buttons)
    assert json.loads(Project.from_json(p.to_json()).to_json()) == json.loads(p.to_json())
    return p


def run(tmp, *a, **k):
    return check(dvd.analyze(disc(tmp, *a, **k)))


def follow(p, i, *buttons):
    for b in buttons:
        i = p.nav.nodes[i].targets[b]
        while p.nav.nodes[i].type == "menu" and not p.nav.nodes[i].targets:
            i = p.nav.nodes[i].next
    return p.nav.nodes[i]


FP = P(pre=[vmgm_menu()])
def still(*b, **k): return C(500, list(b), still=255, **k)


def test_episodes_play_all_and_extras(tmp_path):
    ep = [C(25 * 60000, fill=5) for _ in range(3)]
    extra, logo = C(120000), C(8000)
    v = V([P([logo], post=[vtsm(1)])] + [P([e], post=[call_vtsm()]) for e in ep] +
          [P(ep, post=[call_vtsm()]), P([extra], post=[call_vtsm()]), P([C(30 * 60000)])],
          [P([still(jump_vts_ptt(5, 1), jump_vts_ptt(2, 1), jump_vts_ptt(3, 1), jump_vts_ptt(4, 1), jump_vts_ptt(6, 1), jump_vts_ptt(5, 2))], entry=3)])
    p = run(tmp_path, [v], fp=P(pre=[jump_tt(1)]))
    k = {t.number: t for t in p.titles}
    assert [k[i].kind for i in range(1, 8)] == ["other", "feature", "feature", "feature", "other", "extra", "other"]
    assert "Play all" in k[5].kind_reason and "episodes" in k[2].kind_reason and "No menu" in k[7].kind_reason
    assert len(k[5].chapters) == 3 and k[5].chapters[2].start_ms == 50 * 60000
    first = p.nav.nodes[p.nav.first_play]
    assert first.type == "play" and first.title == k[1].id
    i = first.next
    assert follow(p, i, 0).title == k[5].id and follow(p, i, 5).chapter == 1 and follow(p, i, 2).title == k[3].id
    assert p.menus[0].buttons[0].label == "Play Title 5" and p.menus[0].buttons[5].label == "Play Title 5 from chapter 2"
    assert p.source.volume_id == "MY_TEST_DISC" and p.name == "My Test Disc"


def test_registers_select_the_path(tmp_path):
    """One title; a register set by the button decides where it ends and where it returns to."""
    cells = [C(20000), C(20000), C(20000)]
    title = P(cells, cmds=[if_goto(1, 3, 7, 3), link(13), NOP], post=[call_vtsm()])
    cells[0].cmd = 1                                 # after chapter 1: the list "goto 3 unless g1 == 7, else tail PGC"
    title.cmds = [cmd(0x20, 0xA1, 0, 1, 0, 7, 0, 13)]    # if (g1 == 7) LinkTailPGC
    menu = P([still(cmd(0x71, 1, 0, 1, 0, 7, 0, 13), cmd(0x71, 1, 0, 1, 0, 0, 0, 13))], entry=3, post=[jump_vts_ptt(1, 1)])
    p = run(tmp_path, [V([title], [menu])], fp=P(pre=[vtsm(1)]))
    a, b = follow(p, p.nav.first_play, 0), follow(p, p.nav.first_play, 1)
    assert (a.chapter, a.end_chapter, b.end_chapter) == (0, 1, None)
    assert p.nav.nodes[a.next].type == "menu"
    assert "chapter 1" in p.menus[0].buttons[0].label


def test_equivalent_states_are_merged_and_unused_registers_ignored(tmp_path):
    b = [cmd(0x71 if i else 0x73, 4, 0, i % 3 + 4, 0, i, 0, 1) for i in range(6)]      # set g4..g6, LinkPGCN 1 (never read)
    p = run(tmp_path, [V([P([C(60000)])])], vmgm=[P([still(*b, jump_tt(1))], entry=2)], fp=FP)
    assert len(p.menus) == 1 and len([n for n in p.nav.nodes if n.type == "menu"]) == 7      # only the highlight differs


def test_state_explosion_is_capped(tmp_path):
    """A counter that is read: 65536 states per menu. Must end quickly with a note and a sound graph."""
    b = [setg(1, 1, 3), setg(2, 1, 3), setg(3, 1, 3), if_link_pgc(1, 2, 999, 1), if_link_pgc(2, 1, 5, 1), if_link_pgc(3, 1, 7, 1), jump_tt(1)]
    t = time.time()
    p = run(tmp_path, [V([P([C(60000)], post=[vmgm_menu()])])], vmgm=[P([still(*b)], entry=2)], fp=FP)
    assert time.time() - t < 20 and any("combinations" in n for n in p.nav.notes)
    assert follow(p, p.nav.first_play, 6).type == "play"


def test_tracks_menu_and_resume(tmp_path):
    root = P([still(set_stn(1), set_stn(sub=0x40 | 1), set_stn(sub=0), link(16), jump_vts_ptt(1, 1))], entry=3)
    v = V([P([C(60000), C(60000)], audio=2, subs=2)], [root], audio=(("en", 1), ("de", 3)), subs=(("en", 1), ("fr", 9)))
    p = run(tmp_path, [v], fp=P(pre=[jump_tt(1)]))
    t = p.titles[0]
    assert [a.name for a in t.audio] == ["English", "German (director's commentary)"] and t.audio[1].commentary
    assert t.subs[1].forced_only and t.subs[1].stream_id == 0x21
    play = p.nav.nodes[p.nav.first_play]
    m = play.menu_node
    assert play.type == "play" and p.nav.nodes[m].type == "menu"
    assert follow(p, m, 0).set_audio == 1 and follow(p, m, 1).set_sub == 1 and follow(p, m, 2).set_sub == -1
    assert follow(p, m, 3).type == "resume" and follow(p, m, 0, 3).type == "resume"
    labels = [b.label for b in p.menus[0].buttons]
    assert labels[0].startswith("Audio: German") and labels[2] == "Subtitles off" and labels[3] == "Continue the film"


def test_intro_loop_timeout_timer_and_forced_buttons(tmp_path):
    intro, loop = C(3000), C(4000, [jump_tt(1), link_pgc(2), link_pgc(3), link_pgc(4)], cmd=1, vobus=4, hli_delay=1)
    menus = [P([intro, loop], cmds=[link(1)], entry=2, programs=[1]),
             P([C(2000, [jump_tt(1)], fosl=1)], post=[link_pgc(1)], still=5),                                  # times out
             P([still(jump_tt(1), link_pgc(1))], pre=[set_timer(9, 1), set_hl(2)]),                              # timer
             P([C(2000, [jump_tt(1), link_pgc(2)], foac=2)])]                                                  # presses button 2 itself
    p = run(tmp_path, [V([P([C(60000)])])], vmgm=menus, fp=FP)
    i = p.nav.first_play
    m = p.menu(p.nav.nodes[i].menu)
    assert (m.loops, m.loop_start_ms, m.buttons_start_ms, m.duration_ms) == (True, 3000, 4000, 7000)
    a, b, c = follow(p, i, 1), follow(p, i, 2), follow(p, i, 3)
    assert p.menu(a.menu).still_ms == 5000 and p.nav.nodes[a.next].menu == m.id
    assert b.button == 1 and p.menu(b.menu).still_ms + 500 == 9000 and p.nav.nodes[b.next].menu == m.id
    assert p.nav.nodes[c.next].menu == a.menu


def test_motion_menu_that_loops_by_post_command(tmp_path):
    p = run(tmp_path, [V([P([C(60000)])])], vmgm=[P([C(5000, [jump_tt(1)])], pre=[setg(9, 1)], post=[link(9)], entry=2)], fp=FP)
    assert p.menus[0].loops and p.nav.nodes[0].next is None and p.menus[0].loop_start_ms == 0


def test_dummies_are_skipped_clips_are_kept(tmp_path):
    menus = [P([still(link_pgc(2), link_pgc(4))], entry=2), P([C(100)], post=[link_pgc(3)]), P([], pre=[jump_tt(1)]), P([C(2000)], next=1)]
    p = run(tmp_path, [V([P([C(60000)])])], vmgm=menus, fp=FP)
    n = p.nav.nodes[p.nav.first_play]
    assert p.nav.nodes[n.targets[0]].type == "play"                       # 0.1 s and an empty chain: straight to the title
    clip = p.nav.nodes[n.targets[1]]
    assert clip.type == "menu" and not clip.targets and p.nav.nodes[clip.next].menu == n.menu


def test_black_transition_is_skipped(tmp_path):
    if not probe.ffmpeg():
        pytest.skip("no ffmpeg")
    import subprocess
    es = {c: subprocess.run([probe.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", f"color={c}:s=720x480:r=30000/1001:d=1", "-c:v", "mpeg2video",
                             "-b:v", "1M", "-f", "mpeg2video", "-"], capture_output=True).stdout for c in ("black", "red")}
    menus = [P([still(link_pgc(2), link_pgc(3))], entry=2), P([C(1000, es=es["black"])], next=1, audio=0), P([C(1000, es=es["red"])], next=1, audio=0)]
    p = run(tmp_path, [V([P([C(60000)])])], vmgm=menus, fp=FP)
    a, b = (p.nav.nodes[t] for t in p.nav.nodes[p.nav.first_play].targets)
    assert a.targets and not b.targets and p.menu(b.menu).still


def test_no_way_out_gets_an_exit(tmp_path):
    """Buttonless pictures that hold or loop forever, jumps into nowhere, endless command loops."""
    menus = [P([still(link_pgc(2), link_pgc(3), link_pgc(5), link_pgc(99), jump_tt(77))], entry=2), P([C(2000, still=255)]),
             P([C(2000)], next=4), P([C(2000)], next=3), P([], pre=[goto(1)])]
    p = run(tmp_path, [V([P([C(60000)])])], vmgm=menus, fp=FP)
    assert len(p.nav.notes) >= 3
    p = run(tmp_path, [V([P([C(60000)])])], fp=P(pre=[cmd(0x30, 6)]))      # First Play jumps to itself
    assert p.titles


@pytest.mark.parametrize("linked", [True, False])
def test_multi_angle_uses_only_angle_one(tmp_path, linked):
    a = Angles([C(6000), C(6000), C(6000)], 4, linked)
    iso = disc(tmp_path, [V([P([C(5000), a, C(5000)], programs=[1, 2, 5])], ptt=[[(1, 1), (1, 2), (1, 3)]])], tt=[(1, 1, 3)])
    t = check(dvd.analyze(iso)).titles[0]
    assert t.angles == 3 and t.duration_ms == 16000 and [c.start_ms for c in t.chapters] == [0, 5000, 11000] and len(t.cells) == 6
    with reader.open_cells(iso, t.cells) as f:
        d = f.read()
    marks = [d[i + 23] for i in range(0, len(d), SEC) if d[i + 17] == 0xE0]
    assert marks == [1, 0xA0, 0xA0, 0xA0, 0xA0, 3] and len(d) == f.length


def test_title_of_several_chains_and_unlisted_title(tmp_path):
    v = V([P([C(10000), C(10000)], next=2), P([C(10000)], next=3), P([C(30000)])], ptt=[[(1, 1), (1, 2), (2, 1)]])
    p = run(tmp_path, [v], fp=P(pre=[jump_tt(1)]))
    assert [(t.number, t.duration_ms, len(t.chapters)) for t in p.titles] == [(1, 30000, 3), (0, 30000, 1)]
    n = p.nav.nodes[p.nav.first_play]
    assert n.end_chapter is None and p.nav.nodes[n.next].title == p.titles[1].id


def test_gallery_in_the_title_domain(tmp_path):
    pics = P([still(link(6), jump_vts_ptt(1, 1)), still(link(7), jump_vts_ptt(1, 1))])
    p = run(tmp_path, [V([P([C(60000)], post=[jump_vts_ptt(2, 1)]), pics])], fp=P(pre=[jump_tt(1)]))
    assert len(p.titles) == 1 and len(p.menus) == 2 and p.menus[0].domain == "VTS"
    i = p.nav.nodes[p.nav.first_play].next
    assert follow(p, i, 0).menu != p.nav.nodes[i].menu and follow(p, i, 0, 0).menu == p.nav.nodes[i].menu


def test_wide_menu_takes_the_wide_button_group(tmp_path):
    lb = {"rect": (5, 5, 6, 6)}
    c = still((jump_tt(1), lb), (jump_tt(1), lb), (jump_tt(1), {"rect": (10, 20, 300, 40)}), jump_tt(1))
    c.groups = 2                                     # group 1 letterbox, group 2 wide
    p = run(tmp_path, [V([P([C(60000)])], [P([c], entry=3)], wide=True)], fp=P(pre=[vtsm(1)]))
    assert p.menus[0].video.aspect == "16:9" and len(p.menus[0].buttons) == 2
    b = p.menus[0].buttons[0]
    assert (b.x0, b.y0, b.x1, b.y1) == (10, 20, 300, 40) and b.select_color == [0, 1, 2, 3] and b.select_alpha == [0, 15, 15, 15]


def test_language_choice(tmp_path):
    p = run(tmp_path, [V([P([C(60000)])])], vmgm=[P([still(jump_tt(1))], entry=2)], fp=FP, langs=("de", "en"))
    assert p.menus[0].lang == "en"
    p = run(tmp_path, [V([P([C(60000)])])], vmgm=[P([still(jump_tt(1))], entry=2)], fp=FP, langs=("de", "fr"))
    assert p.menus[0].lang == "de"


# ---- damage ----
SIMPLE = dict(vmgm=[P([still(jump_tt(1))], entry=2)], fp=FP)


@pytest.mark.parametrize("name", ["VIDEO_TS.IFO", "VTS_01_0.IFO"])
def test_damaged_ifo_uses_backup(tmp_path, name):
    def patch(f):
        f[name] = bytes(random.Random(2).randbytes(len(f[name])))
    p = run(tmp_path, [V([P([C(60000)])])], patch=patch, **SIMPLE)
    assert len(p.titles) == 1 and any("backup" in n for n in p.source.notes)


def test_main_ifo_lost_completely(tmp_path):
    def patch(f):
        f["VIDEO_TS.IFO"] = f["VIDEO_TS.BUP"] = bytes(4096)
    p = run(tmp_path, [V([P([C(60000)]), P([C(9000)])])], patch=patch, **SIMPLE)
    assert len(p.titles) == 2 and any("damaged" in n for n in p.source.notes)


def test_all_lost(tmp_path):
    def patch(f):
        for n in f:
            if not n.endswith("VOB"):
                f[n] = bytes(len(f[n]))
    with pytest.raises(dvd.DvdError, match="damaged"):
        run(tmp_path, [V([P([C(60000)])])], patch=patch, **SIMPLE)


def test_udf_only(tmp_path):
    p = run(tmp_path, [V([P([C(60000)])])], udf=True, **SIMPLE)
    assert len(p.titles) == 1 and p.source.volume_id == "DISC"


def test_scrambled_disc_is_refused(tmp_path):
    with pytest.raises(dvd.DvdError, match="does not remove copy protection") as e:
        run(tmp_path, [V([P([C(60000, scramble=True, fill=30)])])], **SIMPLE)
    assert e.value.source.encrypted


def test_not_a_dvd(tmp_path):
    f = tmp_path / "x.iso"
    for data in (b"", b"hello", bytes(1 << 20), random.Random(3).randbytes(1 << 20), b"\0" + b"\xff" * 10 + b"\0" + bytes(99999)):
        f.write_bytes(data)
        with pytest.raises(dvd.DvdError) as e:
            dvd.analyze(f)
        assert len(str(e.value)) > 20
    with pytest.raises(dvd.DvdError):
        dvd.analyze(tmp_path / "missing.iso")
    with pytest.raises(dvd.DvdError):
        dvd.analyze(tmp_path)


def test_fuzzed_structures(tmp_path):
    """Random damage in IFO, BUP and navigation data: a project that keeps the invariants, or DvdError; always quickly."""
    files = make_files([V([P([C(20000), C(20000)], post=[call_vtsm()]), P([C(30000)], next=1)],
                          [P([still(jump_vts_ptt(1, 2), link_pgc(2), link(16))], entry=3), P([C(900)], post=[link_pgc(1)])])],
                       [P([still(jump_tt(1), vtsm(1))], entry=2)], P(pre=[vmgm_menu()]))
    ok = bad = 0
    probe_ff, probe._ffmpeg = probe._ffmpeg, ""       # the structure is under test, not ffmpeg
    try:
        for seed in range(120):
            rnd = random.Random(seed)
            g = {n: bytearray(b) for n, b in files.items()}
            for n in g:
                for _ in range(rnd.choice((1, 3, 10, 60))):
                    q = rnd.randrange(len(g[n]))
                    used = [i for i in range(q, min(q + 400, len(g[n]))) if g[n][i]] or [q]
                    g[n][rnd.choice(used)] = rnd.choice((0, 1, 255, rnd.randrange(256)))
            if seed % 5 == 0:
                g["VTS_01_1.VOB"] = g["VTS_01_1.VOB"][:rnd.randrange(8000) // SEC * SEC]
            iso = make_iso(tmp_path / "f.iso", {n: bytes(b) for n, b in g.items()})
            t = time.time()
            try:
                check(dvd.analyze(iso))
                ok += 1
            except dvd.DvdError:
                bad += 1
            assert time.time() - t < 10, seed
    finally:
        probe._ffmpeg = probe_ff
    assert ok > 25


def test_cancel(tmp_path):
    ev = threading.Event()
    ev.set()
    with pytest.raises(dvd.DvdError, match="cancel"):
        dvd.analyze(disc(tmp_path, [V([P([C(60000)])])], **SIMPLE), cancel=ev)


# ---- subpictures ----
def rle(rows):
    out = b""
    for row in rows:
        nib, x = [], 0
        while x < len(row):
            n = 1
            while x + n < len(row) and row[x + n] == row[x] and n < 255:
                n += 1
            v = (0 if x + n == len(row) and n > 63 else n) << 2 | int(row[x])
            nib += [v >> s & 15 for s in ((0,) if 0 < v >> 2 < 4 else (4, 0) if 0 < v >> 2 < 16 else (8, 4, 0) if 0 < v >> 2 < 64 else (12, 8, 4, 0))]
            x += n
        nib += [0] * (len(nib) & 1)
        out += bytes(a << 4 | b for a, b in zip(nib[::2], nib[1::2]))
    return out


def spu_packet(img, x, y, seqs):
    """seqs: [(date, commands)]; the first one gets area and data addresses."""
    a, b = rle(img[0::2]), rle(img[1::2])
    h, w = img.shape
    x1, y1 = x + w - 1, y + h - 1
    head = bytes([5, x >> 4, (x & 15) << 4 | x1 >> 8, x1 & 255, y >> 4, (y & 15) << 4 | y1 >> 8, y1 & 255, 6]) + struct.pack(">HH", 4, 4 + len(a))
    ctrl, o = b"", 4 + len(a) + len(b)
    for i, (t, c) in enumerate(seqs):
        body = (head if not i else b"") + c + b"\xff"
        nxt = o + len(ctrl) + (4 + len(body) if i < len(seqs) - 1 else 0)
        ctrl += struct.pack(">HH", t, nxt) + body
    return struct.pack(">HH", 4 + len(a) + len(b) + len(ctrl), 4 + len(a) + len(b)) + a + b + ctrl


def picture(w, h, seed=0):
    img = np.zeros((h, w), np.uint8)
    img[2:-2, 3:-90] = np.random.default_rng(seed).integers(0, 4, (h - 4, w - 93)).repeat(1, 0)
    img[4] = 1
    img[1, 1] = 3
    return img


def test_spu_decoder():
    img = picture(300, 21)
    fade = (b"\x03\x32\x10\x04\xff\xf0\x00", b"\x04\x77\x70", b"\x07\x00\x06\x00\x00\x00\x00\x02")
    pkt = spu_packet(img, 100, 50, [(0, fade[0]), (88, fade[1]), (176, fade[2])])
    a, b = spu.decode_packet(pkt, 5000)
    assert np.array_equal(a.pixels, img) and (a.x, a.y, a.w, a.h) == (100, 50, 300, 21)
    assert (a.start_ms, a.end_ms, b.start_ms, b.end_ms) == (5000, 6001, 6001, 7002)
    assert a.color == [0, 1, 2, 3] and a.contrast == [0, 15, 15, 15] and b.contrast == [0, 7, 7, 7] and a.forced and spu.is_forced(pkt)
    assert not spu.is_forced(spu_packet(img, 0, 0, [(0, b"\x01")]))
    c = spu.crop(a)
    assert (c.x, c.y) == (100, 51) and c.pixels[0, 1] == 3
    rnd = random.Random(5)
    for n in range(300):
        d = bytearray(pkt)
        for _ in range(4):
            d[rnd.randrange(len(d))] = rnd.randrange(256)
        spu.decode_packet(bytes(d[:rnd.randrange(len(d))]) if n & 1 else bytes(d))


def test_spu_timeline_over_cells_with_clock_restart(tmp_path):
    pk = [spu_packet(picture(200, 40, s), 10, 10, [(0, b"\x01")]) for s in range(4)]
    big = spu_packet(np.random.default_rng(1).integers(0, 4, (100, 600), dtype=np.uint8), 0, 0, [(0, b"\x01")])
    a, b = C(10000, spu=[(1000, pk[0]), (9000, big)], vobus=5), C(8000, spu=[(500, pk[1]), (4000, pk[2])], vobus=4, s_ptm=999)
    iso = disc(tmp_path, [V([P([a, b], subs=1)], subs=(("en", 1),))])
    t = check(dvd.analyze(iso)).titles[0]
    ev = list(spu.iter_events(iso, t.cells, 0x20))
    assert len(big) > 2 * SEC and [(e.start_ms, e.end_ms) for e in ev] == [(1000, 9000), (9000, 10500), (10500, 14000), (14000, 18000)]
    assert np.array_equal(ev[2].pixels, picture(200, 40, 1))


# ---- the real test disc ----
@pytest.mark.skipif(not REAL.is_file(), reason="test DVD not present")
def test_real_disc():
    t0 = time.time()
    p = check(dvd.analyze(REAL))
    assert time.time() - t0 < 20
    t, = p.titles
    assert t.kind == "feature" and t.duration_ms == 1418480 and len(t.chapters) == 5 and t.video.standard == "PAL"
    assert len(t.audio) == 2 and [s.stream_id for s in t.subs] == [0x20, 0x21] and t.video.scan == "progressive"
    n = p.nav.nodes
    main, page = p.nav.first_play, follow(p, p.nav.first_play, 1)
    assert p.nav.root == main and p.menu(n[main].menu).still and n[main].menu != page.menu
    play = follow(p, main, 0)                        # "Play all" returns to the main menu
    assert play.type == "play" and n[play.next].menu == n[main].menu and n[play.menu_node].menu == n[main].menu
    thumb = n[page.targets[0]]                       # the thumbnail plays the title and returns to its own page
    assert thumb.type == "play" and n[thumb.next].menu == page.menu
    assert n[page.targets[1]].menu == n[main].menu   # "Back"


# ---- scan type ----
@pytest.mark.parametrize("name,vf,flags,pal,want", [
    ("25p", "", [], True, ("progressive", False)),
    ("50i", "fps=50,tinterlace=interleave_top", ["-flags", "+ildct+ilme", "-top", "1"], True, ("interlaced", False)),
    ("hard telecine", "fps=24000/1001,telecine=pattern=23", ["-flags", "+ildct+ilme"], False, ("telecine", True))])
def test_scan_type_from_content(name, vf, flags, pal, want):
    if not probe.ffmpeg():
        pytest.skip("no ffmpeg")
    import subprocess
    size, rate = ("720x576", "50") if pal else ("720x480", "24000/1001")
    vf = ",".join(x for x in ("" if vf else "fps=25", vf, "format=yuv420p") if x)
    src = f"mandelbrot=s={size}:r={rate}:end_scale=0.05:end_pts=400"
    flags = [f for f in flags if f not in ("-top", "1")]
    r = subprocess.run([probe.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", src, "-t", "2.6", "-vf", vf, "-c:v", "mpeg2video", "-q:v", "3", *flags,
                        "-f", "dvd", "-"], capture_output=True)
    assert r.stdout, r.stderr
    s = probe.inspect(r.stdout, probe.Sample())
    i = probe.idet([r.stdout])
    assert s.pictures > 60 and (s.width, s.height) == (720, 576 if pal else 480)
    assert probe.scan_type(s, i, pal) == want, i


def test_scan_type_from_flags():
    soft = probe.Sample(pictures=100, progressive=100, rff=50, width=720)
    assert probe.scan_type(soft, None, False) == ("telecine", True)
    assert probe.scan_type(soft, probe.Idet(prog=90, tff=3), False) == ("telecine", True)
    assert probe.scan_type(soft, probe.Idet(prog=50, tff=40), False) == ("mixed", False)
    assert probe.scan_type(probe.Sample(pictures=100, width=720), None, True) == ("interlaced", False)


def test_resume_without_a_film_is_silent_and_call_from_the_title_end_plays_again(tmp_path):
    root = P([still(link(16), link_pgc(9))], entry=3)
    p = run(tmp_path, [V([P([C(60000), C(60000)], post=[call_vtsm(3, 2)])], [root])], fp=P(pre=[vtsm(1)]))
    assert follow(p, p.nav.first_play, 0).menu == p.menus[0].id
    assert len([n for n in p.nav.notes if "leads nowhere" in n]) == 1       # only the second button is worth a note
    root = P([still(link(16), jump_vts_ptt(1, 1))], entry=3)
    p = run(tmp_path, [V([P([C(60000), C(60000)], post=[call_vtsm(3, 2)])], [root])], fp=P(pre=[vtsm(1)]))
    end = p.nav.nodes[follow(p, p.nav.first_play, 1).next]
    again = p.nav.nodes[end.targets[0]]
    assert (again.type, again.chapter) == ("play", 1)


@pytest.mark.parametrize("prohibited,region", [(0, 1), (0xFE, 1), (0xFD, 2)])
def test_region_check_sees_one_allowed_region(tmp_path, prohibited, region):
    def patch(files):
        for n in ("VIDEO_TS.IFO", "VIDEO_TS.BUP"):
            b = bytearray(files[n])
            b[0x23] = prohibited
            files[n] = bytes(b)
    fp = P(pre=[setgr(0, 0x80 | 20), if_goto(0, 2, 1 << region - 1, 4), jump_tt(2), jump_tt(1)])
    p = run(tmp_path, [V([P([C(60000)]), P([C(5000)])])], fp=fp, patch=patch)
    assert p.nav.nodes[p.nav.first_play].title == "t001"


def test_resume_can_set_the_button(tmp_path):
    from dvdreamcast.dvd.disc import Disc
    from dvdreamcast.dvd.explore import Explorer
    from dvdreamcast.dvd.iso import Image
    with Image(disc(tmp_path, [V([P([C(60000)])], [P([still(link(16))], entry=3)])])) as im:
        ex = Explorer(Disc(im))
        loc, menu = ("VTS", 1, 1), ("VTSM", 1, 1)
        for b, want in ((0, 2), (3, 3)):
            r = dvd.vm.Regs()
            r.s[8], r.rsm = 5 << 10, (loc, 0, (1, 1, 1, 1, 2 << 10))
            assert ex.resolve(menu, 0, ("RSM", b), r) == ("cell", loc, 0) and r.s[8] >> 10 == want and r.rsm is None


def test_long_cell_uses_the_exact_time(tmp_path):
    """29.97 pictures per second counted as 30: the IFO is 1.2 s off after 20 minutes. A real contradiction is not trusted."""
    p = run(tmp_path, [V([P([C(1200000, ifo_ms=1198800)]), P([C(1200000, ifo_ms=900000)])])], fp=P(pre=[jump_tt(1)]))
    assert [t.duration_ms for t in p.titles] == [1200000, 900000]


def test_choice_of_a_duplicate_subtitle_stream(tmp_path):
    root = P([still(set_stn(sub=0x40 | 2), set_stn(sub=0x40 | 1), jump_tt(1))], entry=3)
    from dvdreamcast.dvd import analysis
    ctl = [0x80000000, 0x81010101, 0x80000000]       # logical 2 shows the data of logical 0
    assert analysis.sub_aliases([None] * 3, ctl, False) == {2: 0}

    def patch(files):
        for n in ("VTS_01_0.IFO", "VTS_01_0.BUP"):
            files[n] = files[n].replace(struct.pack(">III", 0x80000000, 0x81010101, 0x82020202), struct.pack(">III", *ctl))
    p = run(tmp_path, [V([P([C(60000)], subs=3)], [root], subs=(("en", 1), ("fr", 1), ("en", 1)))], fp=P(pre=[vtsm(1)]), patch=patch)
    assert [s.logical for s in p.titles[0].subs] == [0, 1]
    assert [follow(p, p.nav.first_play, b).set_sub for b in (0, 1)] == [0, 1]


def test_slide_show_is_held_as_menus(tmp_path):
    show = P([C(500, still=4), C(500, still=255), C(500, still=7)], post=[jump_vts_ptt(1, 1)])
    p = run(tmp_path, [V([P([C(60000)]), show])], fp=P(pre=[jump_tt(2)]))
    assert len(p.titles) == 1 and any("slide show" in n for n in p.nav.notes)
    i, waits = p.nav.first_play, []
    while (n := p.nav.nodes[i]).type == "menu":
        waits.append(p.menu(n.menu).still_ms)
        i = n.next
    assert waits == [4000, 10000, 7000] and n.title == "t001"
    p = run(tmp_path, [V([show])], fp=P(pre=[jump_tt(1)]))      # nothing but slides: stays a title, and the report says so
    assert len(p.titles) == 1 and any("3 still pictures" in n for n in p.nav.notes)


def test_picture_without_buttons_goes_where_the_menu_button_leads(tmp_path):
    menus = [P([still(link_pgc(2))], entry=3), P([C(6000)], post=[link_cell(1)])]
    p = run(tmp_path, [V([P([C(60000)])], menus)], vmgm=[P([still(vtsm(1), jump_tt(1))], entry=2)], fp=FP)
    root = p.nav.nodes[p.nav.first_play].targets[0]
    clip = p.nav.nodes[p.nav.nodes[root].targets[0]]
    assert clip.next == clip.menu_node == root and not p.menu(clip.menu).loops
    assert any("Clip without buttons 2" in n for n in p.nav.notes)


def test_every_title_gets_its_own_content_check(tmp_path, monkeypatch):
    """A trailer in the title set of a film may be interlaced although the film is not."""
    seen = []

    def idet(pieces):
        ms = sum(len(p) for p in pieces)
        seen.append(ms)
        return probe.Idet(prog=100) if ms > 5 * SEC else probe.Idet(tff=100)
    monkeypatch.setattr(probe, "idet", idet)
    p = run(tmp_path, [V([P([C(200000, fill=9)]), P([C(30000)]), P([C(300000, fill=8)])])], fp=P(pre=[jump_tt(1)]))
    assert len(seen) == 3 and [t.video.scan for t in p.titles] == ["progressive", "interlaced", "progressive"]


def test_notes_about_other_menu_languages_and_computer_files():
    from types import SimpleNamespace as N
    from dvdreamcast.dvd.disc import Disc
    from dvdreamcast.dvd.ifo import Ifo, Pgc
    from dvdreamcast.dvd.iso import _others
    d = Disc.__new__(Disc)
    d.lang, d.notes, d.vts = "en", [], {}
    d.im = N(others=_others(["VIDEO_TS", "AUDIO_TS", ".DS_STORE", "SETUP.EXE", "PDF"]))
    d.vmg = Ifo("VMG", menus={"de": [Pgc(still=1)], "en": [Pgc()], "fr": [Pgc()]})        # fr: the English one again
    d._left_out()
    assert len(d.notes) == 2 and "menus in German; only the English" in d.notes[0] and "PDF, SETUP.EXE" in d.notes[1]
