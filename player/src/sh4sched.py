"""A list scheduler for straight-line SH-4 code (dual issue, latencies from the SH-4 core manual, table 8.3/8.4).

sched(lines) takes clear, unordered-friendly code, one instruction per string, and returns it reordered. Data dependencies through
registers and T are found from the operands; memory accesses only depend on each other when they carry the same tag
("mov.l @r1,r0 ;tag", default tag "" = depends on every other untagged access), and at least one is a store.
"bf L ;out r3 r11" is a side exit: the code at L comes back to the next instruction and touches only the registers named."""
import os, re

GROUP = dict(
    MT='mov tst cmp/eq cmp/hi cmp/pl cmp/pz cmp/gt cmp/ge cmp/hs clrt nop',
    EX='add sub shll shlr shll2 shlr2 shll8 shlr8 shll16 shlr16 shld shad and or xor not neg extu.b extu.w exts.b exts.w swap.b swap.w xtrct dt movt shar shal subc rotl rotr addc negc',
    LS='mov.b mov.w mov.l fmov fldi0 fldi1 flds fsts pref lds mova fabs fneg fmov.s',
    FE='fadd fsub fmul fmac ftrv fipr float ftrc',
    BR='bf bt bf/s bt/s bra',
    CO='sts mul.l muls.w mulu.w movca.l fschg frchg')
G = {op: g for g, ops in GROUP.items() for op in ops.split()}
RMW = set('add sub and or xor shld shad xtrct shll shlr shll2 shlr2 shll8 shlr8 shll16 shlr16 dt fadd fsub fmul shar shal subc rotl rotr addc'.split())


def regs(o):
    m = re.fullmatch(r'(d|f|x|fv)r?(\d+)', o) or re.fullmatch(r'(r)(\d+)', o)
    if not m: return ['xf%d' % i for i in range(16)] if o == 'xmtrx' else [o] if o in ('fpul', 'macl', 'pr') else []
    k, n = m[1], int(m[2])
    if k == 'd': return ['f%d' % n, 'f%d' % (n + 1)]
    if k == 'x': return ['xf%d' % n, 'xf%d' % (n + 1)]
    if k == 'fv': return ['f%d' % (n + i) for i in range(4)]
    return [k + str(n)]


class Ins:
    def __init__(s, line, n):
        s.text, _, tag = line.partition(';'); s.text = s.text.strip(); s.n = n
        s.op, _, a = s.text.partition(' ')
        s.group = G[s.op]; s.r, s.w = {}, {}                       # written: register -> latency
        s.mem = None
        ops = [x.strip() for x in re.findall(r'@\([^)]*\)|[^,\s]+', a)]
        if s.op.startswith('b'):
            s.r['T'] = 1
            for x in tag.replace('out', '').split(): s.r[x] = 1; s.w[x] = 1
            return
        if s.op == 'muls.w': s.r = {o: 1 for o in ops}; s.w = {'macl': 4}; s.lock = 1; return
        lat = {'MT': 0, 'EX': 1, 'LS': 2, 'FE': 3, 'CO': 3}[s.group]
        if s.op == 'mov' and ops[0][0] == '#': s.group = 'EX'; lat = 1
        if s.op == 'mov' and ops[0][0] == '@': raise ValueError(line)
        for i, o in enumerate(ops):
            last = i == len(ops) - 1
            if o[0] == '#': continue
            if o[0] == '@':
                s.mem = ('w' if last and s.op != 'pref' else 'r', tag.strip())
                b = re.findall(r'r\d+', o)
                for x in b: s.r[x] = 1
                if '+' in o or '@-' in o: s.w[b[0]] = 1
            else:
                for x in regs(o):
                    if last and len(ops) > 1 or len(ops) == 1:
                        cmp_ = s.op in ('tst',) or s.op.startswith('cmp')
                        if s.op in RMW or cmp_ or s.op == 'ftrv': s.r[x] = 1
                        if not cmp_: s.w[x] = lat
                    else: s.r[x] = 1
        if s.op in ('fmov', 'mov') and not s.mem and ops[0][0] != '#': s.group = 'LS' if s.op == 'fmov' else 'MT'; [s.w.__setitem__(x, 0) for x in s.w]
        if s.op in ('fldi0', 'fldi1'): s.w = {x: 0 for x in s.w}
        if s.op == 'lds': s.w = {ops[-1]: 1}
        if s.op == 'ftrv':
            f = regs(ops[1]); s.w = {f[i]: 4 + i for i in range(4)}
        if s.op == 'tst' or s.op.startswith('cmp') or s.op in ('dt', 'shll', 'shlr', 'subc', 'shal', 'shar', 'addc', 'negc'): s.w['T'] = 1
        if s.op in ('subc', 'addc', 'movt', 'negc'): s.r['T'] = 1
        s.lock = 4 if s.op == 'ftrv' else 1


def sched(lines, show=None, tries=int(os.environ.get('SCHED_TRIES', 200))):
    ins = [Ins(l, i) for i, l in enumerate(lines) if l.strip()]
    N = len(ins); pred = [dict() for _ in ins]                       # pred index -> minimum cycle distance
    for j, b in enumerate(ins):
        for i in range(j):
            a = ins[i]; d = None
            for x, l in a.w.items():
                if x in b.r: d = max(d or 0, l + (1 if a.group == 'LS' and l == 2 and b.group == 'FE' else 0))
                if x in b.w: d = max(d or 0, 1 if x in b.w and l > 1 else max(d or 0, 0))
            for x in b.w:
                if x in a.r: d = max(d or 0, 0)                      # anti-dependence: same cycle is fine, order kept
            if a.mem and b.mem and 'w' in (a.mem[0], b.mem[0]) and a.mem[1] == b.mem[1]: d = max(d or 0, 1)
            if d is not None: pred[j][i] = d
    prio = [0] * N
    for j in range(N - 1, -1, -1):
        prio[j] += 1 if ins[j].op != 'pref' else 12                 # start line fills early
        for i, d in pred[j].items(): prio[i] = max(prio[i], prio[j] + d)
    best = None
    succ = [[] for _ in ins]
    for j in range(N):
        for i, d in pred[j].items(): succ[i].append((j, d))
    grp = [x.group for x in ins]
    for seed in range(tries):                                        # list scheduling with perturbed priorities, keep the shortest
        h = [prio[j] + (((j * 7919 + seed * 104729) * 2654435761 >> 7) % 997) / 997 * (seed % 9) * .7 for j in range(N)]
        left = [len(p) for p in pred]; at = [0] * N; ready = [j for j in range(N) if not left[j]]
        order, cyc, fe_free = [], 0, 0
        while len(order) < N:
            first = None
            while True:
                c = [j for j in ready if at[j] <= cyc and (grp[j] != 'FE' or cyc >= fe_free)
                     and (first is None or grp[first] != 'CO' and grp[j] != 'CO' and (grp[first] != grp[j] or grp[j] == 'MT'))]
                if not c: break
                j = max(c, key=h.__getitem__); order.append(j); ready.remove(j)
                for k, d in succ[j]:
                    left[k] -= 1; at[k] = max(at[k], cyc + d)
                    if not left[k]: ready.append(k)
                if grp[j] == 'FE': fe_free = cyc + ins[j].lock
                if first is not None: break
                first = j
            cyc += 1
            if best and cyc > best[0]: break
        else:
            if best is None or cyc < best[0]: best = (cyc, order)
    if show: print('%-24s %3d instructions, %3d cycles' % (show, N, best[0]))
    return [ins[j].text for j in best[1]]
