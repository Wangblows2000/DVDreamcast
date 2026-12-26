"""DVD-Video analysis: ISO -> model.Project. Own parsers, no libdvdread, no descrambling.

    analyze(iso_path, progress, cancel) -> Project      raises DvdError
    reader.open_cells(iso_path, cells)                  VOB sectors of the cells as a file object (for ffmpeg)
    spu.iter_events(iso_path, cells, stream_id)         decoded subpictures on the title's timeline
"""
from .errors import DvdCancelled, DvdEncrypted, DvdError
from .analysis import analyze
from . import reader, spu

__all__ = ["analyze", "DvdError", "DvdCancelled", "DvdEncrypted", "reader", "spu"]
