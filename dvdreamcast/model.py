"""The intermediate project format (PC side): dataclasses <-> project.json.

This module is the contract between the parts of the converter:
  dvd.analyze(iso) -> Project (source description, menus, navigation graph; nothing converted yet)
  gui / cli        edit Project.build (selections, profile, output)
  build.*          reads Project, converts the media, compiles PROJECT.DCM / MENUS.DCI / *.DCV
Times are milliseconds (int). Coordinates are SOURCE pixels here (e.g. 720x576); build.* maps them to the player's
picture space (player/include/dcfmt.h). Unknown JSON keys are kept in `extra` so newer projects survive a round trip.
"""
from __future__ import annotations
import dataclasses, json, os, time, types, typing
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from typing import Any, Optional

FORMAT = "dvdreamcast-project"
VERSION = (1, 0)          # major: incompatible, minor: additive


class ProjectError(Exception):
    """A project file is malformed or of an incompatible version."""


@dataclass
class VideoInfo:
    standard: str = "NTSC"            # "PAL" | "NTSC" | "other"
    width: int = 720
    height: int = 480
    fps_num: int = 30000              # coded frame rate of the source
    fps_den: int = 1001
    aspect: str = "4:3"               # display aspect "4:3" | "16:9"
    par_num: int = 8                  # pixel aspect ratio
    par_den: int = 9
    scan: str = "progressive"         # "progressive" | "interlaced" | "telecine" (soft or hard 3:2 film) | "mixed"
    film_fps: bool = False            # content is 24000/1001 film carried in 29.97
    letterboxed_source: bool = False  # 4:3 frame with a letterboxed picture inside (reported only)
    codec: str = "mpeg2video"


@dataclass
class AudioTrack:
    index: int = 0                    # order on the DVD (0-based)
    logical: int = 0                  # DVD logical stream number (SetSTN)
    stream_id: int = 0x80             # private-stream-1 substream (0x80.. AC3, 0x88 DTS, 0xA0 LPCM) or 0xC0.. MPEG audio
    codec: str = "ac3"                # ac3 | mp2 | lpcm | dts
    channels: int = 2
    sample_rate: int = 48000
    lang: str = ""                    # ISO 639-1 as stored, "" unknown
    name: str = ""                    # human readable
    commentary: bool = False


@dataclass
class SubTrack:
    index: int = 0
    logical: int = 0
    stream_id: int = 0x20             # substream actually used (the wide/letterbox/pan variants resolved)
    lang: str = ""
    name: str = ""
    forced_only: bool = False
    has_forced: bool = False
    commentary: bool = False


@dataclass
class Chapter:
    number: int = 1
    start_ms: int = 0
    name: str = ""


@dataclass
class Cell:
    """A contiguous sector range of a VOB set (absolute ISO sectors, inclusive)."""
    first_sector: int = 0
    last_sector: int = 0
    duration_ms: int = 0
    vob_id: int = 0
    cell_id: int = 0


@dataclass
class Title:
    id: str = "t001"                  # stable id, t%03d
    number: int = 1                   # DVD title number (TT_SRPT), 0 = PGC not in the table
    vts: int = 1
    pgcn: int = 1
    name: str = "Title 1"
    kind: str = "feature"             # feature | extra | other
    kind_reason: str = ""             # why this classification (shown to the user)
    duration_ms: int = 0
    angles: int = 1
    video: VideoInfo = field(default_factory=VideoInfo)
    chapters: list[Chapter] = field(default_factory=list)
    audio: list[AudioTrack] = field(default_factory=list)
    subs: list[SubTrack] = field(default_factory=list)
    cells: list[Cell] = field(default_factory=list)      # playback order, angle 1
    palette: list[int] = field(default_factory=list)     # 16 x 0x00YYCrCb, subpicture colour table
    bytes: int = 0


@dataclass
class Button:
    x0: int = 0                       # source pixels, inclusive
    y0: int = 0
    x1: int = 0
    y1: int = 0
    up: int = 0                       # 0-based
    down: int = 0
    left: int = 0
    right: int = 0
    auto_action: bool = False
    # colour/contrast for the 4 subpicture codes: 4 palette indices, 4 contrasts (0..15); [code0, code1, code2, code3]
    select_color: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    select_alpha: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    action_color: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    action_alpha: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    label: str = ""                   # derived description ("Play title 1, chapter 1"), for the review screen


@dataclass
class Menu:
    id: str = "m001"
    domain: str = "VMGM"              # VMGM | VTSM | VTS (a picture with buttons inside the title area, e.g. a gallery)
    vts: int = 0
    lang: str = ""
    pgcn: int = 1
    name: str = ""                    # "Title menu", "Root menu", "Audio menu", ...
    video: VideoInfo = field(default_factory=VideoInfo)
    cells: list[Cell] = field(default_factory=list)
    palette: list[int] = field(default_factory=list)
    duration_ms: int = 0
    still: bool = True                # one picture, or no motion
    has_audio: bool = False
    audio: list[AudioTrack] = field(default_factory=list)
    still_ms: Optional[int] = 0       # PGC/cell still time after the end; None = infinite, 0 = none
    loops: bool = False               # its post commands jump back to itself
    buttons: list[Button] = field(default_factory=list)
    buttons_start_ms: int = 0
    default_button: int = 0           # 0-based (forced selection), used when the node does not say
    sub_stream_id: int = -1           # subpicture substream carrying the button overlay, -1 none
    loop_start_ms: int = 0            # loops: where it starts again (an intro before that plays once)


@dataclass
class NavNode:
    """One place the disc can take the viewer; the DVD VM has already been evaluated. Same meaning as dcm_node."""
    type: str = "stop"                # stop | menu | play | resume
    menu: str = ""                    # menu id
    title: str = ""                   # title id
    button: int = 0                   # menu: first selected button, 0-based, -1 keep last
    chapter: int = 0                  # play: 0-based
    end_chapter: Optional[int] = None # exclusive
    set_audio: Optional[int] = None   # DVD logical stream, None keep
    set_sub: Optional[int] = None     # logical stream, -1 off, None keep
    next: Optional[int] = None        # node index after end / timeout
    menu_node: Optional[int] = None   # node index for the Menu button
    targets: list[int] = field(default_factory=list)     # one node index per button


@dataclass
class Navigation:
    first_play: int = 0
    root: Optional[int] = None
    nodes: list[NavNode] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)       # approximations made; go into the report verbatim


@dataclass
class Source:
    path: str = ""
    size: int = 0
    volume_id: str = ""
    sha1_head: str = ""               # sha1 of the first 1 MiB + size: detects a swapped ISO
    encrypted: bool = False           # CSS flags found: analysis stops with a clear message
    notes: list[str] = field(default_factory=list)


@dataclass
class TitleChoice:
    include: bool = True
    audio: list[int] = field(default_factory=list)       # AudioTrack.index kept, in order
    subs: list[int] = field(default_factory=list)        # SubTrack.index kept


@dataclass
class BuildOptions:
    output: str = "gdi"               # gdi | cdi
    profile: str = "balanced"         # quality | balanced | content
    titles: dict[str, TitleChoice] = field(default_factory=dict)
    include_menus: bool = True
    cdr_minutes: int = 80             # 74 | 80
    allow_multi_disc: bool = True
    fill_disc: bool = True            # use the whole disc: best bitrate that fits, image at full capacity
    # advanced overrides, None = from the profile; clamped to media.limits
    video_kbps: Optional[int] = None
    video_width: Optional[int] = None
    video_height: Optional[int] = None
    audio_rate: Optional[int] = None
    deinterlace: str = "auto"         # auto | on | off
    output_dir: str = ""
    output_name: str = ""


@dataclass
class Project:
    format: str = FORMAT
    version: list[int] = field(default_factory=lambda: list(VERSION))
    name: str = ""
    project_id: int = 0               # 32-bit, from the source alone; the set number on the discs also covers their contents (manifest.py)
    source: Source = field(default_factory=Source)
    titles: list[Title] = field(default_factory=list)
    menus: list[Menu] = field(default_factory=list)
    nav: Navigation = field(default_factory=Navigation)
    build: BuildOptions = field(default_factory=BuildOptions)
    extra: dict[str, Any] = field(default_factory=dict)

    def disc_title(self) -> str:
        """The title of the finished disc and of its files: the name of the ISO file and "DVDreamcast"."""
        p = PureWindowsPath(self.source.path)                   # handles / and \\ on any system
        if p.name.upper() == "VIDEO_TS" or p.suffix.lower() == ".ifo":
            p = p.parent if p.parent.name.upper() != "VIDEO_TS" else p.parent.parent
        name = (p.stem if p.suffix.lower() in (".iso", ".img", ".mdf", ".bin", ".udf") else p.name) or self.name
        return f"{name} DVDreamcast".strip()

    def title(self, tid: str) -> Title:
        return next(t for t in self.titles if t.id == tid)

    def menu(self, mid: str) -> Menu:
        return next(m for m in self.menus if m.id == mid)

    def default_choices(self) -> None:
        """Everything on the disc is kept unless the user removes it."""
        for t in self.titles:
            self.build.titles.setdefault(t.id, TitleChoice(True, [a.index for a in t.audio], [s.index for s in t.subs]))

    def to_json(self) -> str:
        return json.dumps(dataclasses.asdict(self), indent=1, ensure_ascii=False)

    def save(self, path) -> None:
        """The file is replaced only when the new one is complete (it is saved after every choice)."""
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8", errors="surrogateescape") as f:      # Linux file names may not be UTF-8
            f.write(self.to_json())
        for i in range(20):                       # Windows virus scanners briefly hold new files
            try:
                return os.replace(tmp, path)
            except PermissionError:
                if i == 19:
                    raise
                time.sleep(0.05)

    @staticmethod
    def from_json(text: str) -> "Project":
        try:
            d = json.loads(text)
        except ValueError as e:
            raise ProjectError(f"not a project file: {e}") from e
        if not isinstance(d, dict) or d.get("format") != FORMAT:
            raise ProjectError("not a DVDreamcast project file")
        v = d.get("version")
        if not (isinstance(v, list) and len(v) == 2) or v[0] != VERSION[0]:
            raise ProjectError(f"project version {v} is not supported (this program reads {VERSION[0]}.x)")
        return _load(Project, d)

    @staticmethod
    def load(path) -> "Project":
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            return Project.from_json(f.read())


def _conv(tp, v):
    org, args = typing.get_origin(tp), typing.get_args(tp)
    if v is None:
        return None
    if org in (typing.Union, types.UnionType):
        return _conv(next(a for a in args if a is not type(None)), v)
    if org is list:
        return [_conv(args[0], x) for x in v]
    if org is dict:
        return {k: _conv(args[1], x) for k, x in v.items()}
    if dataclasses.is_dataclass(tp):
        return _load(tp, v)
    return v


def _load(cls, d):
    if not isinstance(d, dict):
        raise ProjectError(f"{cls.__name__}: object expected")
    hints = typing.get_type_hints(cls)
    known = {f.name for f in dataclasses.fields(cls)}
    try:
        kw = {k: _conv(hints[k], v) for k, v in d.items() if k in known}
    except (TypeError, AttributeError, StopIteration) as e:
        raise ProjectError(f"{cls.__name__}: {e}") from e
    for k, v in kw.items():
        if v is None and dataclasses.is_dataclass(hints[k]):
            raise ProjectError(f"{cls.__name__}: {k} is empty")
    rest = {k: v for k, v in d.items() if k not in known}
    obj = cls(**kw)
    if rest and "extra" in known:
        obj.extra.update(rest)
    return obj
