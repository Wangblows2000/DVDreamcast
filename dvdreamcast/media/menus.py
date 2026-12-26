"""DVD menus -> background stream (Mnnn.DCV) + bitmaps of the overlay and the button states."""
from __future__ import annotations
from fractions import Fraction
from pathlib import Path
from ..build import dcv, manifest
from . import adpcm, audio, encset, source, subs, tools, video


def _still(iso, tl, menu, png: Path, cancel):
    """The menu's picture (the one on screen when the buttons appear) as PNG, full source size."""
    at = min(tl.map_ms(menu.buttons_start_ms) / 1000, max(0.0, tl.seconds - 0.1)) if menu.duration_ms else 0
    base = source.BASE / 90000
    for sel in (f"select='gte(t,{base + at - 0.02:.3f})',", ""):        # second try: whatever picture there is
        png.unlink(missing_ok=True)
        tools.run(["-copyts", "-f", "mpeg", "-i", "pipe:0", "-map", "0:v:0", "-vf",
                   sel + "scale=in_color_matrix=bt601:flags=lanczos+accurate_rnd+full_chroma_int,format=rgb24",
                   "-fps_mode", "passthrough", "-frames:v", 1, "-update", 1, "-f", "image2", "-c:v", "png", png],
                  feed=source.packs(iso, tl, source.VIDEO), cancel=cancel)
        if png.is_file():
            return
    raise source.MediaError(f"No picture could be read from the menu \"{menu.name or menu.id}\".")


def convert(iso, menu, number: int, size, fps: Fraction, kbps: int, work: Path, out: Path, project_id: int, deint: str = "auto",
            progress=None, cancel=None):
    """Writes the background stream to `out`. Returns (manifest.MenuFacts, sentence for the report)."""
    tl = source.scan(iso, menu.cells, cancel)
    ev = subs.menu_event(iso, menu)
    overlay, buttons = subs.menu_images(menu, ev)
    tmp = lambda ext: work / (out.stem + ext)
    m1v, what = tmp(".m1v"), []
    has_audio = menu.has_audio and bool(menu.audio)
    W, H = size
    # the frame a loop goes back to (an intro plays once): the player can enter the stream there only if a chunk begins with it
    again = lambda: min(frames - 1, max(0, round(tl.map_ms(menu.loop_start_ms) / 1000 * fps))) if menu.loops and menu.loop_start_ms > 0 else 0
    if menu.still:
        png = tmp(".png")
        _still(iso, tl, menu, png, cancel)
        # with sound the picture must last as long as the sound; repeated pictures cost almost nothing
        fps = Fraction(5) if has_audio else encset.STILL_FPS
        frames = max(1, round(tl.seconds * 5)) if has_audio else 1
        loop = again()
        tools.run(["-loop", 1, "-framerate", fps.numerator, "-i", png, "-vf",
                   f"scale={W}:{H}:flags=lanczos+accurate_rnd+full_chroma_int:{encset.SCALE_COLOUR},{encset.TAIL}",
                   "-frames:v", frames, "-c:v", "mpeg1video", "-strict", -1, "-g", 5, "-bf", 0, "-flags", "+cgop", "-sc_threshold",
                   1000000000, *(["-force_key_frames", f"expr:eq(n,{loop})"] if loop else []), "-qscale:v", 2, "-mbd", "rd", "-trellis", 2, "-f", "mpeg1video", m1v], cancel=cancel)
        what.append("still picture")
    else:
        v = menu.video
        fl, fps, _, _ = video.field_filters(v.scan, v.film_fps, Fraction(v.fps_num, v.fps_den), source.picture_flags(iso, tl), deint)
        frames = max(1, round(tl.seconds * fps))
        loop = again()
        video.encode(iso, tl, video.VideoSpec(W, H, fps, frames, kbps, v.aspect, fl, [loop] if loop else []), v.standard, m1v, progress, cancel)
        what.append(f"moving background {W}x{H}")
    tracks = []
    if has_audio:
        a = menu.audio[0]
        w = tmp(".wav")
        ch = 1 if a.channels == 1 else 2
        need = dcv.blocks_needed(frames, fps.numerator, fps.denominator, 44100)
        audio.encode(iso, tl, a.stream_id, a.channels, 44100, [(0, need)], [w], cancel=cancel)
        tracks = [adpcm.blocks_of_wav(w, ch)]
        what.append("with sound" + (f" (first of {len(menu.audio)} tracks)" if len(menu.audio) > 1 else ""))
    dcv.write(out, m1v, width=W, height=H, fps_num=fps.numerator, fps_den=fps.denominator, aspect=int(menu.video.aspect == "16:9"),
              project_id=project_id, audio=tracks, audio_rate=44100 if tracks else 0,
              chapter_frames=(loop,) if loop else (), cancel=cancel)
    n = len(menu.buttons)
    shown = sum(any(x is not None for x in b) for b in buttons)
    what.append(f"{n} button{'' if n == 1 else 's'}" + ("" if shown == n else f", {n - shown} without visible highlight"))
    if menu.loops and (not menu.still or has_audio):
        what.append("loops" + (f" from {loop / fps:.1f} s, the part before plays once" if loop else ""))
    if menu.still_ms:
        what.append(f"waits {menu.still_ms / 1000:g} s")
    # a still without sound has one picture; for the timing it lasts as long as on the DVD
    dur = round(frames * 1000 / fps) if frames > 1 else round(tl.seconds * 1000)
    return manifest.MenuFacts(menu.id, number, dur, overlay, buttons, round(loop * 1000 / fps)), f"{menu.name or menu.id}: " + ", ".join(what)
