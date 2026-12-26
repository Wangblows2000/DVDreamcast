"""IP.BIN (the 16 boot sectors), from the KallistiOS makeip template; only its part from 0x6000 is BSD-licensed, see LICENSE."""
from __future__ import annotations
import binascii, struct
from pathlib import Path
from .common import ImageError, GD_LBA, MAX_DISCS

TEMPLATE = Path(__file__).resolve().parent.parent / "data" / "ip.tmpl"
PRODUCT = "DVDC-00001"
VERSION = "V1.000"
DATE = "20000101"               # fixed for reproducible images


def make_ip(title: str, gd: bool, disc=None) -> bytes:
    n, total = disc or (1, 1)
    if total > MAX_DISCS:
        raise ImageError(f"a set of {total} discs is not possible, only up to {MAX_DISCS}; leave something out, choose a lower "
                         "quality or make GDI images, which hold more")
    if not 1 <= n <= total:
        raise ImageError(f"disc {n} of {total} is not possible")
    ip = bytearray(TEMPLATE.read_bytes())
    if len(ip) != 32768:
        raise ImageError("the boot sector template is damaged; reinstall DVDreamcast")

    def put(off, length, text):
        ip[off:off + length] = text.encode("ascii", "replace")[:length].ljust(length, b" ")
    put(0x00, 16, "SEGA SEGAKATANA")
    put(0x10, 16, "SEGA ENTERPRISES")
    put(0x40, 10, PRODUCT)
    put(0x4A, 6, VERSION)
    crc = binascii.crc_hqx(bytes(ip[0x40:0x50]), 0xFFFF)
    put(0x20, 16, f"{crc:04X} {'GD' if gd else 'CD'}-ROM{n}/{total}")
    put(0x30, 8, "JUE")                             # all regions
    put(0x38, 8, "E000F10")                         # controller; the 1 before the last digit: VGA box
    put(0x50, 16, DATE)
    put(0x60, 16, "1ST_READ.BIN")
    put(0x70, 16, "DVDREAMCAST")
    put(0x80, 128, "".join(c if " " <= c <= "~" else "?" for c in title).upper() or "DVDREAMCAST")
    if gd:                                          # track table of the high-density area: entry 0 is track 3
        ip[0x104:0x108] = struct.pack("<I", GD_LBA + 150)[:3] + b"\x41"
        ip[0x108:0x104 + 4 * 97] = b"\xff" * (4 * 96)
    return bytes(ip)
