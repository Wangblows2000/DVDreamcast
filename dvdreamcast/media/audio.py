"""Audio: DVD tracks -> stereo or mono IMA ADPCM, exactly in step with the video."""
from __future__ import annotations
from pathlib import Path
import numpy as np
from . import MediaError, adpcm, source, tools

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


def encode(iso, tl: source.Timeline, stream: int, channels: int, rate: int, parts, outs, mono: bool = False, progress=None,
           cancel=None) -> int:
    """Encode one track. parts: (first sample, blocks) per output file; outs: WAV paths. Returns the number of source packs
    (0: the DVD announces the track but has no data; the output is silence)."""
    ch = 1 if mono or channels == 1 else 2
    count = [0]
    labels = [f"[p{i}]" for i in range(len(parts))]
    end = lambda i: (f"atrim=start_sample={parts[i][0]}:end_sample={parts[i][0] + parts[i][1] * adpcm.SAMPLES},"
                     f"asetpts=N/SR/TB,apad=whole_len={parts[i][1] * adpcm.SAMPLES}[o{i}]")
    split = f"asplit={len(parts)}" + "".join(labels) + ";" + ";".join(labels[i] + end(i) for i in range(len(parts))) if len(parts) > 1 else end(0)
    maps = [x for i, o in enumerate(outs) for x in ("-map", f"[o{i}]", *adpcm.codec_args(ch), o)]
    rep = (lambda s: progress(min(1, s / max(tl.seconds, 0.1)))) if progress else None
    # is there any data at all? (cheap: stops at the first pack)
    if next(source.packs(iso, tl, stream), None) is None:
        g = f"anullsrc=r={rate}:cl={'mono' if ch == 1 else 'stereo'}:d=1," + split
        tools.run(["-filter_complex", g, *maps], progress=rep, cancel=cancel)
        return 0
    down = ["-downmix", "stereo"] if channels > 2 and stream < 0x90 else []        # AC3 and DTS mix with their own coefficients
    feed = lambda: source.packs(iso, tl, stream, count)
    graph = f"[0:a:0]{chain(rate, channels, mono)}," + split
    try:
        # -reinit_filter 0: a change of the channel layout must not silently restart the filters (and with them the clock)
        tools.run(["-copyts", *down, "-reinit_filter", 0, "-f", "mpeg", "-i", "pipe:0", "-filter_complex", graph, *maps],
                  feed=feed(), progress=rep, cancel=cancel)
        return count[0]
    except MediaError as e:
        if "Changing audio frame properties" not in str(e):
            raise
    # rare: mono and stereo/5.1 parts in one track. Bring everything to 48 kHz stereo first, keeping the time stamps.
    count[0], tmp = 0, Path(str(outs[0]) + ".part.nut")
    try:
        tools.run(["-copyts", *down, "-f", "mpeg", "-i", "pipe:0", "-map", "0:a:0", "-af", "aresample=48000:ochl=stereo:rematrix_maxval=1.0",
                   "-c:a", "pcm_s16le", "-f", "nut", tmp], feed=feed(), cancel=cancel)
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
