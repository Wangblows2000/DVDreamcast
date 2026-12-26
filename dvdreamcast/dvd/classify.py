"""Main feature, extra or other: decided from length, chapters, tracks, how the menus reach a title and shared cells."""
from __future__ import annotations

from .names import duration


def reachability(nav) -> dict[str, str]:
    """title id -> "button" (chosen in a menu) | "start" (plays before the first menu) | "after" (follows another title)."""
    out: dict[str, str] = {}

    def follow(i, why):
        """Titles played without any key press from node i on."""
        seen = set()
        while i is not None and i not in seen:
            seen.add(i)
            n = nav.nodes[i]
            if n.type == "play":
                if out.get(n.title) != "button" and (n.title not in out or why == "button"):
                    out[n.title] = why
                why = "after" if why == "button" else why
            elif n.type != "menu" or n.targets:
                return
            i = n.next
    for n in nav.nodes:
        for t in n.targets:
            follow(t, "button")
    if nav.nodes:
        follow(nav.first_play, "start")
    for n in nav.nodes:                            # titles behind a menu's time-out
        if n.type == "menu" and n.next is not None:
            follow(n.next, "after")
    return out


def _cells(t):
    return {(t.vts, c.first_sector, c.last_sector): c.duration_ms for c in t.cells}


def classify(titles, nav) -> None:
    """Sets kind and kind_reason of every title."""
    how, cells = reachability(nav), {t.id: _cells(t) for t in titles}
    has_buttons = any(n.targets for n in nav.nodes)
    dup: dict[str, str] = {}
    for t in titles:                               # the same material again
        mine = cells[t.id]
        for u in titles:
            if u is t or u.id in dup or not cells[u.id]:
                continue
            if cells[u.id] == mine and u.number and (u.number < t.number or not t.number):
                dup[t.id] = f"Same content as {u.name}"
                break
    playall = {}
    for t in titles:
        if t.id in dup:
            continue
        parts = [u for u in titles if u is not t and u.id not in dup and cells[u.id] and
                 cells[u.id].keys() < cells[t.id].keys() and u.duration_ms >= 60000]
        covered = set().union(*(cells[u.id].keys() for u in parts)) if parts else set()
        if len(parts) >= 2 and sum(cells[t.id][k] for k in covered) >= 0.8 * t.duration_ms:
            playall[t.id] = parts

    def score(t):
        f = 1 + 0.25 * (len(t.chapters) >= 4) + 0.1 * (len(t.audio) > 1) + 0.1 * bool(t.subs)
        if has_buttons and how.get(t.id) != "button":
            f *= 0.5 if t.id in how else 0.25      # nothing on the disc offers it: decoys, leftovers
        return t.duration_ms * f
    cand = [t for t in titles if t.id not in dup and t.id not in playall]
    best = max(cand, key=score, default=None)
    feats = [t for t in cand if best and (t is best or t.duration_ms >= 120000 and score(t) >= 0.6 * score(best)
                                          and t.duration_ms >= 0.55 * best.duration_ms)]
    for t in titles:
        facts = [duration(t.duration_ms) + " long"]
        if len(t.chapters) > 1:
            facts.append(f"{len(t.chapters)} chapters")
        if len(t.audio) > 1 or t.subs:
            facts.append(f"{len(t.audio)} audio and {len(t.subs)} subtitle tracks")
        r = how.get(t.id)
        facts.append("offered by a menu" if r == "button" else "plays before the menu" if r == "start" and has_buttons else
                     "plays when the disc starts" if r == "start" else "follows another title" if r else
                     "not reachable from the menus" if has_buttons else "not started by the disc itself")
        f = ", ".join(facts)
        if t.id in dup:
            t.kind, t.kind_reason = "other", f"{dup[t.id]} ({f})"
        elif t.id in playall:
            t.kind = "other"
            t.kind_reason = f"\"Play all\" version made of {', '.join(u.name for u in playall[t.id])} ({f})"
        elif t in feats:
            t.kind = "feature"
            alike = [u for u in feats if u is not t]
            shared = [u.name for u in alike if sum(d for k, d in cells[t.id].items() if k in cells[u.id]) >= 0.4 * t.duration_ms]
            if shared:
                why = f"Another cut of the same film as {', '.join(shared)}"
            elif len(alike) >= 2:
                why = f"One of {len(feats)} titles of similar length (episodes)"
            elif alike:
                why = f"One of two main titles of similar length, with {alike[0].name}"
            else:
                why = "Main film" if len(titles) > 1 else "The only title on the disc"
            t.kind_reason = f"{why}: {f}"
        elif t.duration_ms < 15000 or r == "start" and has_buttons and t.duration_ms < 180000:
            t.kind = "other"
            t.kind_reason = f"{'Very short clip' if t.duration_ms < 15000 else 'Trailer, logo or notice'}: {f}"
        elif has_buttons and r is None:
            t.kind, t.kind_reason = "other", f"No menu leads here: {f}"
        else:
            t.kind, t.kind_reason = "extra", f"Shorter or simpler than the main content: {f}"
