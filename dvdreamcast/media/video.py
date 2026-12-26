"""Video: DVD MPEG-2 -> MPEG-1 elementary stream for the player's decoder."""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from . import encset, source, tools

FILM = Fraction(24000, 1001)
BEST = ["-mbd", "rd", "-trellis", 2, "-cmp", "satd", "-subcmp", "satd"]        # second pass only: same result, 40 % less time


@dataclass
class VideoSpec:
    width: int
    height: int
    fps: Fraction
    frames: int
    kbps: int
    aspect: str
    filters: list[str]                                  # deinterlacing / inverse telecine, before the frame rate
    keyframes: list[int] = field(default_factory=list)


def field_filters(scan: str, film: bool, src_fps: Fraction, flags: dict, mode: str = "auto"):
    """How to get full pictures out of the source: (filters, output rate, name for the plan, sentence or None).
    flags: source.picture_flags()."""
    ntsc = abs(float(src_fps) - 29.97) < 0.1
    if mode != "off" and ntsc and (film or scan == "telecine"):
        if flags["repeat"] > 0.4 and flags["progressive"] > 0.95:
            # film pictures with repeat flags (soft telecine): simply every coded picture once, nothing to rebuild
            return [], FILM, "ivtc", "Film material: the 3:2 pulldown is removed, the original 24 pictures per second are kept."
        return (["repeatfields", "fieldmatch=order=auto:combmatch=full", "bwdif=mode=send_frame:deint=interlaced", "decimate"],
                FILM, "ivtc", "Film material: the 3:2 pulldown is removed, the original 24 pictures per second are kept.")
    if mode == "on":
        return ["bwdif=mode=send_frame:deint=all"], src_fps, "bwdif", "Deinterlacing was switched on by the user."
    if mode == "auto" and scan in ("interlaced", "mixed"):
        return (["bwdif=mode=send_frame:deint=" + ("all" if scan == "interlaced" else "interlaced")], src_fps, "bwdif",
                "Interlaced video: deinterlaced, one full picture per original picture.")
    return [], src_fps, "none", None


def filter_chain(spec: VideoSpec, std: str) -> str:
    """std: PAL / NTSC / other, tells which BT.601 colour variant the source has."""
    fps = f"{spec.fps.numerator}/{spec.fps.denominator}"
    return ",".join([f"setpts=PTS-{source.BASE / 90000:.0f}/TB", *spec.filters,
                     # constant rate from exactly 0: only real gaps in the source are filled; up to 1 s of missing end is held
                     f"fps={fps}:start_time=0:round=near",
                     f"scale={spec.width}:{spec.height}:flags=lanczos+accurate_rnd+full_chroma_int:{encset.SCALE_COLOUR}",
                     encset.TAIL, "tpad=stop_mode=clone:stop_duration=1"])


def codec_args(kbps: int, fps: Fraction, aspect: str, keyframes=()) -> list:
    bf = encset.best(fps, aspect, "quality")[4]
    peak, vbv = encset.rate_control(kbps, fps, aspect)
    a = ["-c:v", "mpeg1video", "-g", encset.gop(fps, bf), "-bf", bf, "-flags", "+cgop", "-sc_threshold", 1000000000,
         "-b:v", f"{kbps}k", "-maxrate", f"{peak}k", "-bufsize", f"{vbv}k",
         "-qmin", 2]
    kf = [k for k in keyframes if k > 0]
    if kf:
        a += ["-force_key_frames", "expr:" + "+".join(f"eq(n,{k})" for k in kf)]
    return a


def encode(iso, tl: source.Timeline, spec: VideoSpec, std: str, out: Path, progress=None, cancel=None, start_pass: int = 1) -> None:
    """Two-pass encode. The rate statistics stay beside the output for a later correction run (start_pass=2)."""
    log = out.with_suffix(".pass")
    vf = filter_chain(spec, std)
    for n in range(start_pass, 3):
        rep = (lambda f, n=n: progress((f / spec.frames + (n - start_pass)) / (3 - start_pass), n)) if progress else None
        target = ["-f", "null", "-"] if n == 1 else ["-f", "mpeg1video", out]
        tools.run(["-copyts", "-f", "mpeg", "-i", "pipe:0", "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", vf,
                   "-frames:v", spec.frames, *codec_args(spec.kbps, spec.fps, spec.aspect, spec.keyframes), *(BEST if n == 2 else []), "-pass", n, "-passlogfile", log,
                   *target], feed=source.packs(iso, tl, source.VIDEO), progress=rep, cancel=cancel, frames=True)


def decode_check(chunks, cancel=None) -> tuple[int, str]:
    """Decode an MPEG-1 stream with ffmpeg: (pictures, messages). Any message means damage."""
    import tempfile
    with tempfile.TemporaryFile() as f:
        err = tools.run(["-xerror", "-err_detect", "explode", "-f", "mpegvideo", "-i", "pipe:0", "-map", "0:v:0", "-fps_mode", "passthrough",
                         "-f", "framehash", "-hash", "adler32", "-"], feed=chunks, cancel=cancel, stdout=f)
        f.seek(0)
        n = sum(1 for line in f if line[:1] not in (b"#", b"\n"))
    return n, "\n".join(l for l in err.splitlines() if re.search(r"error|invalid|corrupt|damag|missing|conceal", l, re.I))
