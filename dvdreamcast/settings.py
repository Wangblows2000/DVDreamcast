"""Persistent user settings: one small JSON file in the user's configuration folder (no Qt needed)."""
from __future__ import annotations
import json, logging, os, sys
from pathlib import Path

log = logging.getLogger("dvdreamcast")
MAX_RECENT = 8
DEFAULTS = {"recent": [], "last_project": "", "output_dir": "", "output": "gdi", "output_chosen": False, "profile": "balanced",
            "cdr_minutes": 80, "pending_build": None, "geometry": ""}


def config_dir() -> Path:
    """DVDC_CONFIG_DIR overrides (tests); else the platform's usual per-user place."""
    env = os.environ.get("DVDC_CONFIG_DIR")
    if env:
        return Path(env)
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "dvdreamcast"


class Settings:
    def __init__(self, path=None):
        self.path = Path(path) if path else config_dir() / "settings.json"
        self.data = json.loads(json.dumps(DEFAULTS))
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            # ignore values of the wrong type (hand-edited or damaged file)
            self.data.update({k: v for k, v in d.items() if k in DEFAULTS
                              and (DEFAULTS[k] is None or isinstance(v, type(DEFAULTS[k])))})
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as e:
            log.warning("settings file ignored: %s", e)

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v
        self.save()

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as e:          # read-only home etc: the program still works
            log.warning("could not save settings: %s", e)

    def add_recent(self, path) -> None:
        p = str(Path(path).resolve())
        self["recent"] = [p] + [x for x in self["recent"] if x != p][:MAX_RECENT - 1]
