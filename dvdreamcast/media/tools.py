"""Finding and running ffmpeg (Linux and Windows, no shell)."""
from __future__ import annotations
import functools, logging, os, re, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path
from . import Cancelled, MediaError

log = logging.getLogger("dvdreamcast")
NEED = {"encoders": ("mpeg1video", "adpcm_ima_wav", "pcm_s16le"),
        "decoders": ("mpeg2video", "ac3", "dca", "mp2", "pcm_dvd", "mpeg1video"),
        "filters": ("bwdif", "repeatfields", "fieldmatch", "decimate", "aresample", "tpad", "scale", "fps", "pan")}
NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
EXE = ".exe" if sys.platform == "win32" else ""


STATUS = re.compile(rb"(frame|fps|stream_\w+|bitrate|total_size|out_time\w*|dup_frames|drop_frames|speed|progress)=")


def _candidates():
    env = os.environ.get("DVDC_FFMPEG")
    if env:                                     # a file or the folder it is in; an explicit wish is never overridden
        p = Path(env).expanduser()
        yield p / f"ffmpeg{EXE}" if p.is_dir() else p
        return
    app = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2]
    for d in (app / "ffmpeg", app / "ffmpeg" / "bin"):
        yield d / f"ffmpeg{EXE}"
    w = shutil.which("ffmpeg")
    if w:
        yield Path(w)
    yield Path.home() / ".cache" / "dvdreamcast" / "ffmpeg" / "bin" / f"ffmpeg{EXE}"


@functools.lru_cache(maxsize=8)
def _missing(path: str, mtime: float) -> tuple[str, ...]:
    """Names of needed parts this ffmpeg lacks."""
    out = []
    for kind, names in NEED.items():
        r = subprocess.run([path, "-hide_banner", "-" + kind], capture_output=True, text=True, errors="replace",
                           timeout=30, **NO_WINDOW)
        have = set(re.findall(r"^\s*[A-Z.|]+\s+(\S+)", r.stdout, re.M))
        out += [f"{kind[:-1]} {n}" for n in names if n not in have]
    return tuple(out)


def find_ffmpeg() -> Path:
    """Path of a usable ffmpeg. Raises MediaError with an explanation when there is none."""
    problems = []
    for p in _candidates():
        if not p.is_file():
            if os.environ.get("DVDC_FFMPEG"):
                problems.append(f"{p}: not found (set by DVDC_FFMPEG)")
            continue
        try:
            miss = _missing(str(p), p.stat().st_mtime)
        except (OSError, subprocess.SubprocessError) as e:
            problems.append(f"{p}: cannot be started ({e})")
            continue
        if not miss:
            return p
        problems.append(f"{p}: lacks {', '.join(miss)}")
    raise MediaError("No usable ffmpeg was found. Install ffmpeg (a full build, version 5 or newer), or put it into the "
                     "'ffmpeg' folder next to this program." + ("\n" + "\n".join(problems) if problems else ""))


def version() -> str:
    """Path and version line of the ffmpeg in use, for logs."""
    p = find_ffmpeg()
    r = subprocess.run([str(p), "-version"], capture_output=True, text=True, errors="replace", timeout=30, **NO_WINDOW)
    return f"{p}: {(r.stdout.splitlines() or ['?'])[0]}"


def run(args, *, feed=None, progress=None, cancel=None, frames: bool = False, stdout=None) -> str:
    """Run ffmpeg with args. feed: iterable of bytes written to its stdin. progress(seconds_or_frames_done).
    Raises MediaError with ffmpeg's last words, Cancelled when the event is set (ffmpeg is killed). Returns stderr."""
    cmd = [str(find_ffmpeg()), "-hide_banner", "-nostats", "-loglevel", "warning", "-y", "-progress", "pipe:2",
           *map(str, args)]
    log.debug("run: %s", subprocess.list2cmdline(cmd))
    pr = subprocess.Popen(cmd, stdin=subprocess.PIPE if feed is not None else subprocess.DEVNULL,
                          stdout=stdout or subprocess.DEVNULL, stderr=subprocess.PIPE, **NO_WINDOW)
    done, errs, feed_error = threading.Event(), [], []

    def watch():                                # kills ffmpeg promptly, also while the feeder is blocked in write()
        while not done.wait(0.1):
            if cancel is not None and cancel.is_set():
                pr.kill()
                return

    def pump():
        try:
            for b in feed:
                if pr.poll() is not None:
                    break
                pr.stdin.write(b)
        except (BrokenPipeError, ConnectionError):
            pass                                # ffmpeg stopped reading: it has all it wants, or its error is reported
        except OSError as e:
            if e.errno not in (22, 32):         # Windows reports a closed pipe as EINVAL
                feed_error.append(e)
        except Exception as e:                  # damaged source: must fail the job, not end it early as "finished"
            feed_error.append(e)
        finally:
            if feed_error:
                pr.kill()
            try:
                pr.stdin.close()
            except OSError:
                pass

    ts = [threading.Thread(target=watch, daemon=True)] + ([threading.Thread(target=pump, daemon=True)] if feed is not None else [])
    for t in ts:
        t.start()
    pat = re.compile(rb"frame=\s*(\d+)" if frames else rb"out_time_us=\s*(\d+)")
    try:
        for line in pr.stderr:
            m = pat.match(line)
            if m and progress:
                progress(int(m[1]) if frames else int(m[1]) / 1e6)
            elif not STATUS.match(line) and line.strip():
                errs.append(line.decode("utf-8", "replace").rstrip())
                del errs[:-200]
        rc = pr.wait()
    finally:
        done.set()
        if pr.poll() is None:
            pr.kill()
            pr.wait()
        for t in ts:
            t.join(5)
        pr.stderr.close()
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if feed_error:
        raise feed_error[0]
    text = "\n".join(errs)
    if rc:
        log.error("ffmpeg failed (%s): %s\n%s", rc, subprocess.list2cmdline(cmd), text)
        raise MediaError(f"ffmpeg stopped with an error (code {rc}): " + " / ".join(errs[-4:]))
    if text:
        log.debug("ffmpeg: %s", text)
    return text


def replace(src, dst) -> None:
    """os.replace, patient with Windows virus scanners that briefly hold a new file open."""
    for i in range(20):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.1)
