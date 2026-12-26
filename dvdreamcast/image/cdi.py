"""CDI (DiscJuggler 4 format) writer for self-booting MIL-CD discs: an audio session, then a data session at
LBA 11702 (mode 2 form 1, stored as 2336 bytes). The file holds both tracks including their 150-sector pregaps,
followed by the session/track descriptor and the 8-byte trailer (version, descriptor length)."""
from __future__ import annotations
import os, struct
from pathlib import Path
from .common import (SEC, BOOT, CHUNK, CD_DATA_LBA, CD_PREGAP, CD_POSTGAP, ImageError, Progress, plan, capacity,
                     check_space, image_bytes)
from .ipbin import make_ip
from .iso import write_track
from .scramble import scramble
from .sector import encode_mode2

VERSION35 = 0x80000006
AUDIO_SECTORS = 302
MIN_TRACK = 302                 # a CD track is at least 4 seconds
TRACKS = 2                      # in as many sessions
MARK = bytes([0, 0, 1, 0, 0, 0, 255, 255, 255, 255])


def _header(filename: bytes) -> bytes:
    """The block in front of every track and of the disc information."""
    return b"".join([MARK, MARK, b"\xab\0\x10", bytes([TRACKS, len(filename)]), filename,
                     bytes(11), struct.pack("<IIIIHH", 2, 0, 0x80000000, 360000, 0, 0x98)])     # capacity, medium: CD


def _track(session: int, mode: int, lba: int, length: int) -> bytes:
    """The only track of a session. Sessions count from 0, tracks from 0 inside their session."""
    total = CD_PREGAP + length
    return b"".join([
        struct.pack("<HII", 2, CD_PREGAP, length),                      # indexes 0 and 1
        bytes(4), bytes(2), struct.pack("<I", mode), bytes(4),          # no CD-Text
        struct.pack("<IIII", session, 0, lba, total), bytes(16),
        struct.pack("<I", 1 if mode else 2),                            # stored sectors: 1 = 2336, 2 = 2352 bytes
        struct.pack("<IBII", 4 if mode else 0, 0, total, 0), bytes(16),  # control, length again, no ISRC
        b"\0" + b"\xff" * 8, struct.pack("<IIIII", 1, 0x80, 2, 0x10, 44100), bytes(42), b"\xff" * 4, bytes(12),
        struct.pack("<B5xBBI", mode, 0, 0, lba),                        # session type; last track of its session
    ])


def _descriptor(name: str, data_length: int, title: str) -> bytes:
    """Layout checked against cdirip, libMirage, cdi4dc and mkdcdisc. A session record is: tracks (u16), 0 (u32),
    tracks; one byte lies between the records. A session without tracks announces the disc information."""
    fn = name.encode("ascii", "replace")[-255:]
    vol = title.encode("ascii", "replace")[:32]
    d = [struct.pack("<B", TRACKS)]                                     # sessions
    for session, (mode, lba, length) in enumerate([(0, 0, AUDIO_SECTORS), (2, CD_DATA_LBA, data_length)]):
        d += [struct.pack("<BHI", 0, 1, 0), _header(fn), _track(session, mode, lba, length)]
    d += [struct.pack("<BHI", 0, 0, 0), _header(fn),
          struct.pack("<IB", CD_DATA_LBA + data_length + CD_PREGAP, len(vol)), vol,
          struct.pack("<BII", 0, 1, 1), bytes(13 + 4 + 4 + 8)]          # no catalogue number, no CD-Text
    body = b"".join(d)
    return body + struct.pack("<II", VERSION35, len(body) + 8)


def make_cdi(files, out_path, title, progress=None, cancel=None, *, disc=None, minutes=80, fill=False) -> Path:
    """Write a self-booting CDI. The player program is scrambled here. fill: use the whole CD-R of `minutes`."""
    def boot(name, src):
        if name != BOOT:
            return src
        return scramble(src if isinstance(src, bytes) else src.read_bytes())

    entries, used = plan(files, "cdi", minutes, boot, fill)
    ip = make_ip(title, False, disc)
    out_path = Path(out_path)
    part = out_path.with_name(out_path.name + ".part")
    sectors = max(used + CD_POSTGAP, MIN_TRACK)
    content = sum(e.size for e in entries)
    prog = Progress(capacity("cdi", minutes) if fill else content, progress, cancel)
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        check_space(out_path.parent, image_bytes("cdi", content, minutes, fill))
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
