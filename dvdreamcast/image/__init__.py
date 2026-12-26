"""Disc images: files -> bootable GDI (ODE, emulator) or self-booting CDI (CD-R, emulator), readers, validator.

    make_gdi(files, out_dir, name, title, progress=None, cancel=None, disc=None) -> Path of <out_dir>/<name>/<name>.gdi
    make_cdi(files, out_path, title, progress=None, cancel=None, disc=None, minutes=80) -> Path
    capacity(kind, minutes=80) -> bytes for files (each rounded up to 2048)
    validate_image(path) -> list[results.Check];  list_files(path) -> [(name, size)];  read_file(path, name) -> bytes

files: ordered list of (disc name, source Path or bytes); "1ST_READ.BIN" is the unscrambled player program.
disc: (n, total) for multi-disc sets. Errors are ImageError (user-readable); Cancelled is a subclass."""
from .common import ImageError, Cancelled, capacity
from .gdi import make_gdi
from .cdi import make_cdi
from .read import validate_image, list_files, read_file, extract_file
from .scramble import scramble, descramble

__all__ = ["ImageError", "Cancelled", "capacity", "make_gdi", "make_cdi", "validate_image", "list_files", "read_file",
           "extract_file", "scramble", "descramble"]
