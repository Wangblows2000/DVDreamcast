"""Names of languages, tracks and title kinds."""
from __future__ import annotations

LANGS = dict(x.split("=") for x in (
    "en=English|de=German|fr=French|es=Spanish|it=Italian|pt=Portuguese|nl=Dutch|sv=Swedish|no=Norwegian|nb=Norwegian|da=Danish|"
    "fi=Finnish|is=Icelandic|pl=Polish|cs=Czech|sk=Slovak|hu=Hungarian|ro=Romanian|bg=Bulgarian|hr=Croatian|sr=Serbian|"
    "sl=Slovenian|mk=Macedonian|sq=Albanian|el=Greek|tr=Turkish|ru=Russian|uk=Ukrainian|be=Belarusian|et=Estonian|lv=Latvian|"
    "lt=Lithuanian|ja=Japanese|zh=Chinese|ko=Korean|th=Thai|vi=Vietnamese|id=Indonesian|in=Indonesian|ms=Malay|hi=Hindi|"
    "ta=Tamil|te=Telugu|bn=Bengali|ur=Urdu|fa=Persian|ar=Arabic|he=Hebrew|iw=Hebrew|ca=Catalan|eu=Basque|gl=Galician|"
    "cy=Welsh|ga=Irish|gd=Scottish Gaelic|la=Latin|eo=Esperanto|af=Afrikaans|sw=Swahili|tl=Tagalog|hy=Armenian|ka=Georgian").split("|"))
AUDIO_EXT = {2: "audio description", 3: "director's commentary", 4: "commentary 2"}
SUB_EXT = {2: "large", 3: "for children", 5: "captions", 6: "captions, large", 7: "captions for children",
           9: "forced only", 13: "director's commentary", 14: "commentary, large", 15: "commentary for children"}


def lang(code: str) -> str:
    return LANGS.get(code, code.upper() if code else "")


def _name(code, ext, table, n):
    base = lang(code) or f"Track {n}"
    return f"{base} ({table[ext]})" if ext in table else base


def audio_name(code, ext, n):
    return _name(code, ext, AUDIO_EXT, n)


def sub_name(code, ext, n):
    return _name(code, ext, SUB_EXT, n)


def channels(n: int) -> str:
    return {1: "mono", 2: "stereo", 6: "5.1", 7: "6.1", 8: "7.1"}.get(n, f"{n} channels")


def add_detail(name: str, detail: str) -> str:
    return f"{name[:-1]}, {detail})" if name.endswith(")") else f"{name} ({detail})"


def distinguish(tracks, detail):
    """Tracks of the same name get what tells them apart: detail(track), and the track number if that is equal too."""
    for fn in (detail, lambda t: f"track {t.index + 1}"):
        names = [t.name for t in tracks]
        for t in [t for t in tracks if names.count(t.name) > 1]:
            d = fn(t)
            if d:
                t.name = add_detail(t.name, d)


def duration(ms: int) -> str:
    s = round(ms / 1000)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"
