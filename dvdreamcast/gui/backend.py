"""The only door to the converter's public API (docs/ARCHITECTURE.md). Imports are lazy so that the window opens even
when a part is broken, and tests can pass a fake object with the same methods. No Qt here: cli.py uses it too."""
from __future__ import annotations
import subprocess, sys, tempfile
from pathlib import Path

SECTOR = 2048
# Used only if media.limits cannot be read: (low, high) of the advanced overrides.
FALLBACK_LIMITS = {"video_kbps": (300, 6000), "video_width": (160, 640), "video_height": (128, 480),
                   "audio_rate": (22050, 32000, 44100)}


class Backend:
    def analyze(self, iso, progress=None, cancel=None):
        from dvdreamcast import dvd
        return dvd.analyze(iso, progress=progress, cancel=cancel)

    def estimate(self, project):
        from dvdreamcast import build
        return build.estimate(project)

    def build(self, project, work_dir, progress=None, cancel=None):
        from dvdreamcast import build
        return build.build(project, work_dir, progress=progress, cancel=cancel)

    def validate(self, image):
        from dvdreamcast import image as img
        return img.validate_image(image)

    def report(self, project, result, out_dir):
        from dvdreamcast import report
        return report.write(project, result, out_dir)

    def limits(self) -> dict:
        return dict(FALLBACK_LIMITS)

    def ffmpeg(self) -> str | None:
        try:
            from dvdreamcast.media import tools
            f = tools.find_ffmpeg()
            return str(f[0] if isinstance(f, (tuple, list)) else f) if f else None
        except Exception:
            return None

    def thumbnail(self, iso, sector: int, out_png, width: int = 192) -> bool:
        """One frame of the video starting at an ISO sector, as PNG. False when it cannot be made (never raises)."""
        ff = self.ffmpeg()
        if not ff:
            return False
        try:
            with tempfile.TemporaryDirectory(prefix="dvdc-thumb-") as d:
                vob = Path(d) / "clip.vob"
                with open(iso, "rb") as f:
                    f.seek(sector * SECTOR)
                    vob.write_bytes(f.read(3 * 1024 * 1024))
                subprocess.run([ff, "-v", "error", "-y", "-i", str(vob), "-frames:v", "1", "-vf",
                                f"scale={width}:{width * 3 // 4}", str(out_png)], capture_output=True, timeout=30,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
            return Path(out_png).is_file()
        except (OSError, subprocess.SubprocessError):
            return False


def work_dir(project) -> Path:
    """Intermediate files of a build live next to the output, stable per project, so an interrupted build resumes."""
    return Path(project.build.output_dir or ".").resolve() / f"dvdreamcast-work-{project.project_id & 0xFFFFFFFF:08x}"


def user_error(e: BaseException) -> str | None:
    """The message of errors that are written for users; None for program faults."""
    if type(e).__name__ in ("DvdError", "BuildError", "ProjectError", "ImageError", "MediaError", "ToolError"):
        return str(e)
    if isinstance(e, OSError):
        if e.errno == 28:
            return "The disk is full. Free some space in the output folder, then try again."
        name = f": {e.filename}" if e.filename else ""
        return f"A file could not be read or written{name} ({e.strerror or e})."
    return None
