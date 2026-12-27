"""Disc images: files -> bootable GDI (ODE, emulator) or self-booting CDI (CD-R, emulator), readers, validator.

    make_gdi(files, out_dir, name, title, progress=None, cancel=None, disc=None, fill=False) -> Path of <out_dir>/<name>/disc.gdi
    make_cdi(files, out_path, title, progress=None, cancel=None, disc=None, minutes=80, fill=False) -> Path
    capacity(kind, minutes=80) -> bytes for files (each rounded up to 2048)
    image_bytes(kind, content_bytes, minutes=80, fill=False) -> size of the finished image on the hard disk
    validate_image(path, cancel=None) -> list[results.Check];  list_files(path) -> [(name, size)];  read_file(path, name) -> bytes

files: ordered list of (disc name, source Path or bytes); "1ST_READ.BIN" is the unscrambled player program.
disc: (n, total) for multi-disc sets, at most MAX_DISCS. fill: the image has the full capacity of the disc, media files
(.DCV) at the outer edge; a GDI always has its full size. Errors are ImageError (user-readable); Cancelled is a subclass."""
from .common import ImageError, Cancelled, capacity, image_bytes, MAX_DISCS
from .gdi import make_gdi
from .cdi import make_cdi
from .read import validate_image, list_files, read_file, extract_file
from .scramble import scramble, descramble

__all__ = ["ImageError", "Cancelled", "capacity", "image_bytes", "MAX_DISCS", "make_gdi", "make_cdi", "validate_image", "list_files", "read_file",
           "extract_file", "scramble", "descramble"]
