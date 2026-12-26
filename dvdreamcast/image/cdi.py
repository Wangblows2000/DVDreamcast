"""CDI (DiscJuggler 4 format) writer for self-booting MIL-CD discs: an audio session, then a data session at
LBA 11702 (mode 2 form 1, stored as 2336 bytes). The file holds both tracks including their 150-sector pregaps,
followed by the session/track descriptor and the 8-byte trailer (version, descriptor length)."""
from __future__ import annotations
import os, struct
from pathlib import Path
from .common import (SEC, BOOT, CHUNK, CD_DATA_LBA, CD_PREGAP, CD_POSTGAP, ImageError, Progress, plan)
from .ipbin import make_ip
from .iso import write_track
from .scramble import scramble
from .sector import encode_mode2

VERSION35 = 0x80000006
AUDIO_SECTORS = 302
MIN_TRACK = 302                 # a CD track is at least 4 seconds
MARK = bytes([0, 0, 1, 0, 0, 0, 255, 255, 255, 255])


def _track(filename: bytes, session: int, number: int, mode: int, lba: int, length: int, code: int, end: int) -> bytes:
    total = CD_PREGAP + length
    return b"".join([
        struct.pack("<I", 0), MARK, MARK, bytes(4), bytes([len(filename)]), filename,
        bytes(19), struct.pack("<III", 0x80000000, 360000, 0x98),      # medium: CD-R
        struct.pack("<HII", 2, CD_PREGAP, length),                      # indexes 0 and 1
        bytes(6), struct.pack("<I", mode), bytes(4),
        struct.pack("<IIII", session, number, lba, total), bytes(16),
        struct.pack("<I", code),                                        # 1 = 2336, 2 = 2352 bytes per sector
        struct.pack("<IBII", 4 if mode else 0, 0, total, 0), bytes(16),  # control, length again, no ISRC
        bytes(5), b"\xff\xff\xff\xff", bytes(78),
    ])


def _descriptor(name: str, data_length: int, title: str) -> bytes:
    fn = name.encode("ascii", "replace")[-255:]
    end = CD_DATA_LBA + data_length
    d = [struct.pack("<H", 2)]                                          # sessions
    for session, (mode, lba, length, code, send) in enumerate(
            [(0, 0, AUDIO_SECTORS, 2, AUDIO_SECTORS), (2, CD_DATA_LBA, data_length, 1, end)]):
        d.append(struct.pack("<H", 1))                                  # tracks in this session
        d.append(_track(fn, session, session, mode, lba, length, code, send))
        d.append(struct.pack("<B5xBBI", mode, 0, 0, send))              # session trailer (13 bytes with the pad)
        d.append(b"\0")
    vol = title.encode("ascii", "replace")[:32]
    d.append(struct.pack("<IB", end, len(vol)) + vol + bytes(1 + 4 + 4 + 13 + 4))   # disc: size, label, catalogue
    body = b"".join(d)
    return body + struct.pack("<II", VERSION35, len(body) + 8)


def make_cdi(files, out_path, title, progress=None, cancel=None, *, disc=None, minutes=80) -> Path:
    """Write a self-booting CDI. The player program is scrambled here."""
    def boot(name, src):
        if name != BOOT:
            return src
        return scramble(src if isinstance(src, bytes) else src.read_bytes())

    entries, used = plan(files, "cdi", minutes, boot)
    ip = make_ip(title, False, disc)
    out_path = Path(out_path)
    part = out_path.with_name(out_path.name + ".part")
    sectors = max(used + CD_POSTGAP, MIN_TRACK)
    prog = Progress(sum(e.size for e in entries), progress, cancel)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        prog.step(0, "Writing disc image")
        with open(part, "w+b", buffering=CHUNK) as f:
            f.write(bytes(2352 * (CD_PREGAP + AUDIO_SECTORS)))
            f.write(encode_mode2(bytes(SEC * CD_PREGAP)))
            write_track(f, entries, CD_DATA_LBA, title, sectors, ip, encode_mode2, 2336, prog)
            f.write(_descriptor(out_path.name, sectors, title))
        os.replace(part, out_path)
    except OSError as e:
        raise ImageError(f"could not write the disc image: {e}") from e
    finally:
        try:
            part.unlink()
        except OSError:
            pass
    prog.step(0, "Disc image written")
    return out_path
