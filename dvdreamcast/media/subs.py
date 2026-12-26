"""Subtitles and menu highlights: DVD subpictures -> 16-colour bitmaps in picture space."""
from __future__ import annotations
import numpy as np
from ..build.dcv import SubEvent
from ..dvd import spu
from . import Cancelled, bitmap, source


def colours(palette, color, contrast) -> np.ndarray:
    """Premultiplied RGBA of the four subpicture codes. palette: 16 x 0x00YYCrCb."""
    lut = np.zeros((4, 4), np.float32)
    for k in range(4):
        a = (contrast[k] & 15) / 15
        lut[k] = [*(v * a for v in bitmap.ycrcb_to_rgb(palette[color[k] & 15] if palette else 0)), a]
    return lut


def picture_scale(video) -> tuple[float, float, int]:
    """(x factor, y factor, picture height) from source pixels to picture space. Subpictures always use the full-size
    DVD raster (720 x 480/576), also when the video is stored with fewer pixels."""
    H = 360 if video.aspect == "16:9" else 480
    h = 576 if video.height in (576, 288) else 480
    return 640 / 720, H / h, H


def readable(ev):
    """Some DVDs give every subtitle colour the same value (the text is a solid blob on real players too). Then: white
    text, black outline, grey between, decided by how much each code touches the transparent background.
    Returns {code: grey} or None when fewer than two codes are used."""
    px = ev.pixels
    used = [k for k in range(4) if ev.contrast[k] and (px == k).any()]
    if len(used) < 2:
        return None
    clear = np.isin(px, [k for k in range(4) if not ev.contrast[k]])
    near = np.zeros(px.shape, bool)
    near[1:] |= clear[:-1]; near[:-1] |= clear[1:]; near[:, 1:] |= clear[:, :-1]; near[:, :-1] |= clear[:, 1:]
    used.sort(key=lambda k: near[px == k].mean())                   # fill first, outline last
    return {k: 1 - i / (len(used) - 1) for i, k in enumerate(used)}


def render(ev, palette, video, greys=None):
    """SpuEvent -> (x, y, w, h, dci_bitmap) or None when nothing is visible. greys: replacement colours, see readable()."""
    sx, sy, H = picture_scale(video)
    lut = colours(palette, ev.color, ev.contrast)
    for k, g in (greys or {}).items():
        lut[k, :3] = g * lut[k, 3]
    vis = np.isin(ev.pixels, [k for k in range(4) if ev.contrast[k]])
    rows, cols = np.flatnonzero(vis.any(1)), np.flatnonzero(vis.any(0))
    if not len(rows):
        return None
    px = ev.pixels[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]      # often a full-screen bitmap with one line of text
    s = bitmap.scale(lut[px], ev.x + int(cols[0]), ev.y + int(rows[0]), sx, sy, 640, H)
    return s and bitmap.make(*s)


def title_tracks(iso, title, tl: source.Timeline, indices, progress=None, cancel=None):
    """All events of the kept subtitle tracks (SubTrack.index), exact title times.
    Returns (one list of SubEvent per track, set of the tracks whose colours had to be replaced)."""
    byidx = {s.index: s for s in title.subs}
    want = [byidx[i] for i in indices]
    ids = {s.stream_id for s in want}
    end, out, fixed, greys = tl.length / 90, {i: [] for i in ids}, set(), {}

    def take(sid, p, nxt):
        """Convert one packet's events; nxt: start of the next packet, which replaces this picture."""
        evs = out[sid]
        for e in p:
            s = tl.map_ms(e.start_ms)
            stop = min(e.end_ms if e.end_ms is not None else 1 << 40, nxt if nxt is not None else 1 << 40)
            t = tl.map_ms(stop) if stop < title.duration_ms else end
            a, b = max(0, round(s)), round(min(t, end))
            if b <= a:
                continue
            key = (sid, *e.color, *e.contrast)
            if key not in greys:
                vis = {title.palette[c] if title.palette else 0 for c, a_ in zip(e.color, e.contrast) if a_}
                greys[key] = readable(e) if len(vis) == 1 else None
                if greys[key]:
                    fixed.add(sid)
            img = render(e, title.palette, title.video, greys[key])
            if img is None:
                continue
            last = evs[-1] if evs else None
            if last and last.end_ms >= a - 1 and (last.x, last.y, last.w, last.h, last.data, last.forced) == (*img, e.forced):
                last.end_ms = max(last.end_ms, b)                               # the same picture, repeated by the DVD
                continue
            evs.append(SubEvent(a, b, *img, forced=e.forced))
    # one decoded packet per track is held (often a full frame, 400 KB): a film with many tracks has thousands of them
    held = {}
    if ids:
        for sid, ms, pkt in spu.iter_spu_multi(iso, title.cells, ids):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            p = spu.decode_packet(pkt, ms)
            if p:
                if sid in held:
                    take(sid, held[sid], p[0].start_ms)
                held[sid] = p
            if progress:
                progress(min(1, ms / max(1, title.duration_ms)))
    for sid, p in held.items():
        take(sid, p, None)
    for evs in out.values():
        for n, e in enumerate(evs):
            e.id = n + 1
    return [out[s.stream_id] for s in want], {s.index for s in want if s.stream_id in fixed}


def menu_images(menu, ev):
    """Overlay and button bitmaps of a menu from its subpicture event (or None).
    Returns (overlay, [(normal, select, action) per button])."""
    if ev is None:
        return None, [(None, None, None)] * len(menu.buttons)
    sx, sy, H = picture_scale(menu.video)
    # button rectangles are given in the raster of the menu video
    bx, by = 720 / menu.video.width, (576 if menu.video.height in (576, 288) else 480) / menu.video.height
    px, base = ev.pixels, colours(menu.palette, ev.color, ev.contrast)
    outside = np.ones(px.shape, bool)

    def put(rgba, x, y):
        s = bitmap.scale(rgba, x, y, sx, sy, 640, H)
        return s and bitmap.make(*s)
    buttons = []
    for b in menu.buttons:
        x0, x1 = max(round(b.x0 * bx) - ev.x, 0), min(round((b.x1 + 1) * bx) - ev.x, ev.w)
        y0, y1 = max(round(b.y0 * by) - ev.y, 0), min(round((b.y1 + 1) * by) - ev.y, ev.h)
        if x1 <= x0 or y1 <= y0:
            buttons.append((None, None, None))
            continue
        outside[y0:y1, x0:x1] = False
        part = px[y0:y1, x0:x1]
        buttons.append(tuple(put(lut[part], ev.x + x0, ev.y + y0) for lut in (
            base, colours(menu.palette, b.select_color, b.select_alpha), colours(menu.palette, b.action_color, b.action_alpha))))
    return put(base[px] * outside[..., None], ev.x, ev.y), buttons


def menu_event(iso, menu):
    """The subpicture that carries the buttons: the one shown when they become active, else the longest one."""
    if menu.sub_stream_id < 0:
        return None
    evs = list(spu.iter_events(iso, menu.cells, menu.sub_stream_id))
    at = [e for e in evs if e.start_ms <= menu.buttons_start_ms + 40 < e.end_ms + 40]
    return at[-1] if at else max(evs, key=lambda e: e.end_ms - e.start_ms, default=None)
