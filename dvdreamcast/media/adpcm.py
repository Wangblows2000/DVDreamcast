"""IMA ADPCM in the block layout of dcfmt.h: 512 bytes per channel and block, 1017 samples, state in every block.
This is exactly ffmpeg's adpcm_ima_wav (Microsoft layout) with block_size 512 * channels."""
from __future__ import annotations
import struct
from pathlib import Path
import numpy as np

SAMPLES = 1017
BLOCK = 512
STEPS = np.array([7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97,
    107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963,
    1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484,
    7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767], np.int32)
ADJ = np.array([-1, -1, -1, -1, 2, 4, 6, 8] * 2, np.int32)


def codec_args(channels: int) -> list[str]:
    return ["-c:a", "adpcm_ima_wav", "-block_size", str(BLOCK * channels), "-trellis", "3", "-f", "wav", "-bitexact"]


def wav_data(path) -> tuple[int, int]:
    """(offset, size) of the data chunk of a WAV file."""
    size = Path(path).stat().st_size
    with open(path, "rb") as f:
        if f.read(12)[8:] != b"WAVE":
            raise ValueError(f"{path}: not a WAV file")
        while True:
            h = f.read(8)
            if len(h) < 8:
                raise ValueError(f"{path}: no audio data")
            n = struct.unpack("<I", h[4:])[0]
            if h[:4] == b"data":
                return f.tell(), min(n, size - f.tell())
            f.seek(n + (n & 1), 1)


def blocks_of_wav(path, channels: int):
    """Read-only memory map (blocks, bytes per block) of an ADPCM WAV made with codec_args()."""
    off, n = wav_data(path)
    bs = BLOCK * channels
    if n == 0 or n % bs:
        raise ValueError(f"{path}: {n} bytes of audio is not a whole number of blocks")
    return np.memmap(path, np.uint8, "r", off, (n // bs, bs))


def encode(pcm: np.ndarray, rate: int = 44100, work=None) -> np.ndarray:
    """int16 (n,) or (n, channels) -> uint8 (blocks, 512 * channels); the last block is padded with silence."""
    import tempfile
    from . import tools
    pcm = np.asarray(pcm, "<i2")
    if pcm.ndim == 1:
        pcm = pcm[:, None]
    ch = pcm.shape[1]
    pad = -len(pcm) % SAMPLES or (0 if len(pcm) else SAMPLES)
    pcm = np.concatenate([pcm, np.zeros((pad, ch), "<i2")])
    with tempfile.TemporaryDirectory(dir=work) as d:
        w = Path(d) / "a.wav"
        raw = Path(d) / "a.raw"
        raw.write_bytes(pcm.tobytes())
        tools.run(["-f", "s16le", "-ar", rate, "-ac", ch, "-i", raw, *codec_args(ch), w])
        b = blocks_of_wav(w, ch)
        out = np.array(b[:len(pcm) // SAMPLES])
        del b                                   # Windows cannot delete a mapped file
    return out


def decode(blocks: np.ndarray, channels: int) -> np.ndarray:
    """uint8 (blocks, 512 * channels) -> int16 (blocks * 1017, channels). All blocks advance in parallel."""
    b = np.asarray(blocks, np.uint8).reshape(-1, BLOCK * channels)
    n = len(b)
    head = b[:, :4 * channels].reshape(n, channels, 4)
    pred = (head[..., 0].astype(np.int32) | head[..., 1].astype(np.int32) << 8)
    pred = np.where(pred > 32767, pred - 65536, pred)
    idx = head[..., 2].astype(np.int32)
    if (idx > 88).any() or head[..., 3].any():
        raise ValueError("damaged ADPCM block header")
    data = b[:, 4 * channels:].reshape(n, -1, channels, 4)               # groups of 4 bytes per channel
    nib = np.stack([data & 15, data >> 4], -1).transpose(0, 1, 3, 4, 2).reshape(n, SAMPLES - 1, channels).astype(np.int32)
    out = np.empty((n, SAMPLES, channels), np.int16)
    out[:, 0] = pred
    for i in range(SAMPLES - 1):
        c = nib[:, i]
        st = STEPS[idx]
        d = (st >> 3) + np.where(c & 4, st, 0) + np.where(c & 2, st >> 1, 0) + np.where(c & 1, st >> 2, 0)
        pred = np.clip(np.where(c & 8, pred - d, pred + d), -32768, 32767)
        idx = np.clip(idx + ADJ[c], 0, 88)
        out[:, i + 1] = pred
    return out.reshape(-1, channels)
