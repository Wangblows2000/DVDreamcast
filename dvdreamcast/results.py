"""Results passed from the build engine to the GUI, the CLI and the report."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class Check:
    name: str                     # "Manifest structure"
    ok: bool
    detail: str = ""
    level: str = "error"          # error | warning | info  (meaning of ok=False)


@dataclass
class MediaPlan:
    """How one title or menu is converted (estimate: planned; result: what was done)."""
    id: str                       # title / menu id
    name: str = ""
    width: int = 0
    height: int = 0
    fps_num: int = 0
    fps_den: int = 1
    video_kbps: int = 0
    audio_rate: int = 0
    audio_kbps: int = 0           # all kept tracks together
    deinterlace: str = "none"     # none | bwdif | ivtc
    letterboxed_on_4_3: bool = False
    duration_ms: int = 0
    bytes: int = 0
    discs: list[int] = field(default_factory=list)
    chapters: int | None = None   # result only: chapter points on the disc


@dataclass
class Estimate:
    output: str = "gdi"
    capacity_bytes: int = 0       # per disc, usable for files
    total_bytes: int = 0
    discs: int = 1
    disc_bytes: list[int] = field(default_factory=list)    # content per disc, without what only fills the image
    disc_fill: list[float] = field(default_factory=list)   # disc_bytes as a share of capacity_bytes, 0..1
    plans: list[MediaPlan] = field(default_factory=list)
    compromises: list[str] = field(default_factory=list)   # plain sentences: what changes and why
    removed: list[str] = field(default_factory=list)       # what the user's selection leaves out
    warnings: list[str] = field(default_factory=list)
    fits: bool = True
    seconds_estimate: float = 0


@dataclass
class TrackResult:
    title_id: str
    kind: str                     # audio | sub
    index: int
    lang: str
    name: str
    source: str                   # "AC3 5.1, 48000 Hz"
    output: str = ""              # "IMA ADPCM stereo, 44100 Hz" / "16-colour bitmaps"
    kept: bool = True
    notes: list[str] = field(default_factory=list)          # "downmixed 5.1 to stereo", "resampled 48000 to 44100 Hz"
    events: Optional[int] = None  # subtitles


@dataclass
class BuildResult:
    ok: bool = False
    images: list[str] = field(default_factory=list)         # .gdi / .cdi paths
    estimate: Estimate = field(default_factory=Estimate)
    plans: list[MediaPlan] = field(default_factory=list)
    tracks: list[TrackResult] = field(default_factory=list)
    menus_reconstructed: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    actual_bytes: list[int] = field(default_factory=list)   # per disc
    filler_bytes: list[int] = field(default_factory=list)   # per disc, empty space behind the content
    seconds: float = 0
    log_path: str = ""
