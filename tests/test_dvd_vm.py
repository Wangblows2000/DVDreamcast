"""DVD virtual machine: hand-assembled commands (byte patterns as on real discs)."""
import pytest

from test_dvd_builder import *
from dvdreamcast.dvd import vm
from dvdreamcast.dvd.vm import Regs, run


def g(cmds, **init):
    r = Regs()
    for k, v in init.items():
        r.g[int(k[1:])] = v
    link = run(cmds, r)
    return r, link


@pytest.mark.parametrize("op,a,b,want", [(1, 5, 7, 7), (3, 0xFFF0, 0x20, 0xFFFF), (4, 5, 7, 0), (5, 300, 300, 0xFFFF), (6, 17, 5, 3),
                                         (6, 17, 0, 0xFFFF), (7, 17, 5, 2), (9, 12, 10, 8), (10, 12, 10, 14), (11, 12, 10, 6)])
def test_set_operators(op, a, b, want):
    assert g([setg(3, b, op)], g3=a)[0].g[3] == want
    assert g([setgr(3, 4, op)], g3=a, g4=b)[0].g[3] == want


def test_swap_and_random():
    r, _ = g([setgr(1, 2, 2)], g1=11, g2=22)
    assert (r.g[1], r.g[2]) == (22, 11)
    r, _ = g([setg(1, 6, 8)])
    assert 1 <= r.g[1] <= 6 and r.notes


@pytest.mark.parametrize("op,imm,taken", [(1, 4, True), (1, 8, False), (2, 6, True), (3, 6, False), (4, 6, True), (5, 6, False),
                                          (6, 6, True), (7, 6, False), (7, 7, True)])
def test_compare_and_goto(op, imm, taken):
    r, link = g([if_goto(0, op, imm, 4), setg(1, 1), EXIT, setg(1, 2)], g0=6)
    assert (r.g[1], link) == ((2, None) if taken else (1, ("Exit",)))


def test_jumps_and_links():
    for c, want in ((jump_tt(5), ("JumpTT", 5)), (jump_vts_ptt(2, 300), ("JumpVTS_PTT", 2, 300)), (vmgm_menu(), ("JumpVMGM_MENU", 2)),
                    (vmgm_pgc(260), ("JumpVMGM_PGC", 260)), (vtsm(4, 3, 7), ("JumpVTSM", 4, 7, 3)),
                    (call_vtsm(5, 2), ("CallVTSM", 5, 2)), (call_vmgm_pgc(3, 1), ("CallVMGM_PGC", 3, 1)),
                    (link_pgc(300), ("LinkPGCN", 300)), (link_pg(3, 2), ("LinkPGN", 3, 2)), (link_cell(4, 1), ("LinkCN", 4, 1)),
                    (link_ptt(9, 0), ("LinkPTTN", 9, 0)), (link(16), ("RSM", 0)), (link(13, 3), ("LinkTailPGC", 3)),
                    (link(0, 2), ("LinkNoLink", 2)), (cmd(0x30, 6), ("JumpFP",)), (NOP, None)):
        assert g([c])[1] == want, c.hex()
        assert vm.text(c)


def test_conditional_link_and_system_sets():
    assert g([if_link_pgc(2, 2, 9, 7)], g2=9)[1] == ("LinkPGCN", 7)
    assert g([if_link_pgc(2, 2, 9, 7)], g2=8)[1] is None
    r, _ = g([set_stn(1, 0x40 | 3), set_hl(4)])
    assert (r.s[1], r.s[2], r.set_a, r.set_s, r.s[8] >> 10) == (1, 0x43, 1, 3, 4)
    r, _ = g([set_stn(sub=3)])                       # display bit off
    assert r.set_s == -1 and r.set_a is None
    r, _ = g([cmd(0x41, 0, 0, 0x80 | 5)], g5=2)      # SetSTN audio from a register
    assert r.set_a == 2
    r, _ = g([set_timer(30, 4)])
    assert (r.s[9], r.s[10]) == (30, 4)
    r, _ = g([cmd(0x53, 0, 0, 7, 0, 0x80 | 2)])      # SetGPRMMD g2 = 7, counter
    r.elapse(5000)
    assert r.g[2] == 12
    assert g([cmd(0x61, 0, 0, 1, 0, 0x80 | 8)])[0].g[1] == 1 << 10      # g1 = s8


def test_compound_commands():
    # type 4: g1 = 5, then if (g1 == 5) LinkNextPGC;  type 5: if (g1 == 5) { g2 = 9; LinkTopPGC };  type 6: always links
    t4 = cmd(0x91, 0x80 | 2 << 4 | 1, 0, 5, 0, 5, 0, 10)
    assert g([t4])[1] == ("LinkNextPGC", 0)
    t5 = cmd(0xA1, 2 << 4 | 2, 0, 1, 0, 3, 0, 9)     # g2 = g1 when g1 == g3 (register forms)
    r, l = g([t5], g1=5, g3=5)
    assert (r.g[2], l) == (5, ("LinkTopPGC", 0))
    assert g([t5], g1=5, g3=4)[1] is None
    t6 = cmd(0xC1, 2 << 4 | 2, 0, 1, 0, 3, 0, 9)
    assert g([t6], g1=5, g3=4)[1] == ("LinkTopPGC", 0)


def test_endless_goto_is_detected():
    with pytest.raises(vm.VmLoop):
        g([goto(1)])


def test_garbage_never_crashes():
    import random
    rnd = random.Random(1)
    for _ in range(5000):
        c = [rnd.randbytes(8) for _ in range(4)]
        try:
            run(c, Regs())
        except vm.VmLoop:
            pass
        for x in c:
            vm.text(x)
            vm.register_flow(x)


def test_liveness():
    live = vm.live_registers([setg(1, 5), setgr(2, 1), if_goto(2, 2, 1, 1), setg(3, 1, 3), setgr(4, 0x81)])
    assert live == {1, 2}


def test_line_zero_and_empty_links_go_on():
    assert g([goto(0), setg(1, 7), EXIT])[0].g[1] == 7
    assert g([cmd(0, 3), setg(1, 7), EXIT])[0].g[1] == 7          # SetTmpPML without a line
    t6 = cmd(0xD1, 2, 0, 7)                                       # g2 = 7, link code 0
    r, link_ = g([t6, setg(1, 7), EXIT])
    assert (r.g[1], r.g[2], link_) == (7, 7, ("Exit",))
    assert vm.compile_flow(t6)[5] is None and vm.compile_flow(goto(0))[4] == 0


def test_player_settings():
    assert (Regs().s[14], Regs(wide=True).s[14]) == (0x0200, 0x0C00)          # 4:3 letterbox, 16:9
    assert [Regs(region=n).s[20] for n in (1, 2, 6)] == [1, 2, 32]
