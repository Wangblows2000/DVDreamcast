"""Audio: DVD tracks -> stereo or mono IMA ADPCM, exactly in step with the video."""
from __future__ import annotations
import re
from pathlib import Path
import numpy as np
from . import MediaError, adpcm, source, tools

GAP = 1.0                              # seconds without sound data that are worth a remark
ITU_GAIN = 1 + 2 * 0.7071              # undoes the decoder's own scaling, so the coefficients are 1 / 0.707 / 0.707


def chain(rate: int, channels: int, mono: bool) -> str:
    """Decoded audio -> gapless output stream that begins exactly at title time 0."""
    f = [f"asetpts=PTS-{source.BASE / 90000:.0f}/TB", "aformat=sample_fmts=fltp",
         # gaps > 8 ms are filled with silence, overlaps cut; the start is padded or cut to the first picture
         f"aresample={rate}:ochl={'mono' if channels == 1 else 'stereo'}:rematrix_maxval=1.0:filter_size=64:phase_shift=10:cutoff=0.97:"
         "async=1:min_hard_comp=0.008:first_pts=0"]
    if channels > 2:
        f.append(f"volume={ITU_GAIN:.4f},alimiter=limit=0.97:attack=5:release=80:level=0:latency=1")
    if mono and channels != 1:
        f.append("pan=mono|c0=0.5*c0+0.5*c1")
    return ",".join(f)


class _Mixed(Exception):
    """An AC3 track has stereo and surround parts."""


def _watch_gaps(packs, tl: source.Timeline, found: dict):
    """Passes packs on and adds up stretches of more than GAP seconds without any sound data: found["missing"], seconds."""
    last, found["missing"] = 0.0, 0.0
    for d in packs:
        b = np.frombuffer(d, np.uint8).reshape(-1, source.SECTOR)
        b = b[b[:, 21] & 0x80 != 0, 23:28].astype(np.int64)
        if len(b):
            t = (((b[:, 0] >> 1 & 7) << 30 | b[:, 1] << 22 | (b[:, 2] >> 1) << 15 | b[:, 3] << 7 | b[:, 4] >> 1) - source.BASE) / 90000
            step = np.diff(np.maximum.accumulate(np.concatenate([[last], t])))
            found["missing"] += float(step[step > GAP].sum())
            last = max(last, float(t.max()))
        yield d
    if tl.seconds - last > GAP + 0.5:
        found["missing"] += tl.seconds - last


def _damaged(text: str, tl: source.Timeline) -> int:
    """Packets the decoder complained about. A few are normal: a cell may begin or end inside a sound frame."""
    n = sum(bool(re.search(r"\[dec:.*(corrupt decoded frame|Error submitting packet)", x)) for x in text.splitlines())
    return n if n > 2 + len(tl.cells) else 0


def _same_kind(packs):
    """Passes AC3 packs on; raises _Mixed when both mono/stereo and surround frames have been seen. The decoder's downmix makes
    surround quieter but not stereo, and hides the change, so chain() would play the stereo parts 7.7 dB too loud."""
    small = large = False
    for d in packs:
        a = np.frombuffer(d, np.uint8).reshape(-1, source.SECTOR)
        r = np.arange(len(a))
        h = 23 + a[:, 22].astype(int)                                       # substream header: id, frames, pointer (2)
        o = np.minimum(h + 3 + (a[r, np.minimum(h + 2, 2047)].astype(int) << 8 | a[r, np.minimum(h + 3, 2047)]), source.SECTOR - 7)
        ok = (a[r, o] == 0x0B) & (a[r, o + 1] == 0x77)
        mode = a[r, o + 6][ok] >> 5                                         # acmod: 0 dual mono, 1 mono, 2 stereo, 3.. more
        small, large = small or bool((mode <= 2).any()), large or bool((mode > 2).any())
        if small and large:
            raise _Mixed()
        yield d


def encode(iso, tl: source.Timeline, stream: int, channels: int, rate: int, parts, outs, mono: bool = False, progress=None,
           cancel=None, found: dict | None = None) -> int:
    """Encode one track. parts: (first sample, blocks) per output file; outs: WAV paths. Returns the number of source packs
    (0: the DVD announces the track but has no data; the output is silence).
    found: gets "damaged" (packets with errors, at least) and "missing" (seconds without data in a track that has some)."""
    found = {} if found is None else found
    found.update(damaged=0, missing=0.0)
    ch = 1 if mono or channels == 1 else 2
    count = [0]
    labels = [f"[p{i}]" for i in range(len(parts))]
    end = lambda i: (f"atrim=start_sample={parts[i][0]}:end_sample={parts[i][0] + parts[i][1] * adpcm.SAMPLES},"
                     f"asetpts=N/SR/TB,apad=whole_len={parts[i][1] * adpcm.SAMPLES}[o{i}]")
    split = f"asplit={len(parts)}" + "".join(labels) + ";" + ";".join(labels[i] + end(i) for i in range(len(parts))) if len(parts) > 1 else end(0)
    maps = [x for i, o in enumerate(outs) for x in ("-map", f"[o{i}]", *adpcm.codec_args(ch), o)]
    rep = (lambda s: progress(min(1, s / max(tl.seconds, 0.1)))) if progress else None
    # is there any data at all? (cheap: stops at the first pack)
    if next(source.packs(iso, tl, stream, cancel=cancel), None) is None:
        g = f"anullsrc=r={rate}:cl={'mono' if ch == 1 else 'stereo'}:d=1," + split
        tools.run(["-filter_complex", g, *maps], progress=rep, cancel=cancel)
        return 0
    down = ["-downmix", "stereo"] if channels > 2 and stream < 0x90 else []        # AC3 and DTS mix with their own coefficients
    feed = lambda: _watch_gaps(source.packs(iso, tl, stream, count), tl, found)
    graph = f"[0:a:0]{chain(rate, channels, mono)}," + split
    try:
        # -reinit_filter 0: a change of the channel layout must not silently restart the filters (and with them the clock)
        said = tools.run(["-copyts", *down, "-reinit_filter", 0, "-f", "mpeg", "-i", "pipe:0", "-filter_complex", graph, *maps],
                  feed=_same_kind(feed()) if down and stream < 0x88 else feed(), progress=rep, cancel=cancel)
        found["damaged"] = _damaged(said, tl)
        return count[0]
    except (_Mixed, MediaError) as e:
        if isinstance(e, MediaError) and "Changing audio frame properties" not in str(e):
            raise
    # rare: mono and stereo/5.1 parts in one track. Bring everything to 48 kHz stereo first, keeping the time stamps.
    count[0], tmp = 0, Path(str(outs[0]) + ".part.nut")
    try:
        # mixed here with the full ITU coefficients, not by the decoder: that one scales 5.1 parts down but not stereo ones, and
        # chain() would then raise both. The common factor leaves headroom in 16 bits and is what chain() takes back.
        full = channels > 1
        gain = f"rematrix_maxval=100,volume={1 / ITU_GAIN:.6f}" if full else "rematrix_maxval=1.0"
        graph = f"[0:a:0]{chain(rate, max(channels, 3) if full else 1, mono)}," + split
        said = tools.run(["-copyts", "-f", "mpeg", "-i", "pipe:0", "-map", "0:a:0", "-af",
                   "aformat=sample_fmts=fltp,aresample=48000:ochl=stereo:" + gain,
                   "-c:a", "pcm_s16le", "-f", "nut", tmp], feed=feed(), cancel=cancel)
        found["damaged"] = _damaged(said, tl)
        tools.run(["-copyts", "-i", tmp, "-filter_complex", graph, *maps], progress=rep, cancel=cancel)
    finally:
        tmp.unlink(missing_ok=True)
    return count[0]


def is_dual_mono(paths, tolerance: float = 0.004) -> bool:
    """True when left and right are the same signal (difference below -48 dB of the sum, everywhere)."""
    heard = False
    for p in paths:
        b = adpcm.blocks_of_wav(p, 2)
        for i in range(0, len(b), 4096):
            x = adpcm.decode(b[i:i + 4096], 2).astype(np.float32)
            side, mid = x[:, 0] - x[:, 1], x[:, 0] + x[:, 1]
            # judged per second, so a short stereo passage counts
            n = len(x) // 22050 * 22050 or len(x)
            s = np.sqrt((side[:n].reshape(-1, min(n, 22050)) ** 2).mean(1))
            m = np.sqrt((mid[:n].reshape(-1, min(n, 22050)) ** 2).mean(1))
            if (s > tolerance * m + 12).any():
                return False
            heard = heard or bool((m > 60).any())
    return heard
