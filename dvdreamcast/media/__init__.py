"""Media conversion: DVD video/audio/subpictures -> MPEG-1, IMA ADPCM and 16-colour bitmaps (docs/ARCHITECTURE.md)."""


class MediaError(Exception):
    """A conversion step failed; the message is written for the user."""


class Cancelled(Exception):
    """The user cancelled."""
