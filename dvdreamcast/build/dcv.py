""".DCV files (player/include/dcfmt.h): muxer, reader, verifier. MPEG-1 video, ADPCM tracks and subtitle bitmaps are
interleaved in self-contained chunks of about half a second."""
from __future__ import annotations
import mmap, os, re, struct
from dataclasses import dataclass, field
from pathlib import Path
import numpy as np
from ..media import Cancelled, adpcm, bitmap, tools
from ..results import Check
from . import BuildError

SECTOR = 2048
MAGIC, CHUNK_MAGIC = 0x31564344, 0x4B484344
VER = (1, 0)
MAX_AUDIO, MAX_SUBS, MAX_CHUNK, MAX_FRAMES = 8, 32, 1 << 20, 64
HEADER = struct.Struct("<IHHIHH9I4BI8B")
CHUNK = struct.Struct("<4I84I")           # magic, sectors, first_frame, frames, then 42 ranges
INDEX = struct.Struct("<II")
PICTURE = struct.Struct("<IHH")
AUDIO = struct.Struct("<8I")
SUBS = struct.Struct("<4I")
SUB_EVENT = struct.Struct("<3I4h3I")
SUB_FORCED = 1
TARGET_S, MIN_S, MAX_S = 0.45, 0.25, 1.2


@dataclass
class SubEvent:
    """One subtitle bitmap; times are title time, position is picture space, data a dci_bitmap."""
    start_ms: int
    end_ms: int
    x: int
    y: int
    w: int
    h: int
    data: bytes
    forced: bool = False
    id: int = 0


@dataclass
class Gop:
    offset: int                            # of its first header in the .m1v file
    end: int
    first_frame: int
    closed: bool
    pics: list = field(default_factory=list)   # (offset, type 1..3, temporal reference), decode order


def index_m1v(path) -> list[Gop]:
    """The GOPs of an MPEG-1 video elementary stream."""
    gops: list[Gop] = []
    pend = None                            # start of headers that belong to the next picture
    frame = 0
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        size = len(m)
        closed = None
        for r in re.finditer(rb"\x00\x00\x01[\x00\xb3\xb7\xb8]", m):
            o, c = r.start(), m[r.start() + 3]
            if c == 0xB7:
                size = o if o + 4 >= len(m) - 8 else size       # sequence end code: not wanted in the middle of parts
                continue
            if c == 0xB3:
                pend = o if pend is None else pend
            elif c == 0xB8:
                pend = o if pend is None else pend
                closed = bool(m[o + 7] & 0x40)
            else:
                tref, typ = m[o + 4] << 2 | m[o + 5] >> 6, m[o + 5] >> 3 & 7
                start = o if pend is None else pend
                if closed is not None or not gops:
                    if gops:
                        gops[-1].end = start
                    gops.append(Gop(start, size, frame, bool(closed)))
                gops[-1].pics.append((start, typ, tref))
                frame += 1
                pend = closed = None
        if not gops:
            raise BuildError(f"{path}: contains no video")
        gops[-1].end = size
    return gops


def quantiser(path, gops: list[Gop], samples: int = 2000) -> float:
    """Average quantiser (1 finest .. 31 coarsest) at the start of evenly spread I and P pictures. Close to the encoder's lower
    limit (2) the pictures cannot use more data; B pictures are always a little coarser."""
    pics = [p[0] for g in gops for p in g.pics if p[1] != 3]
    out = []
    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        for o in pics[::max(1, len(pics) // samples)]:
            k = m.find(b"\0\0\1\x01", o, o + 4096)            # first slice; its header begins with the quantiser
            if k >= 0:
                out.append(m[k + 4] >> 3)
    return sum(out) / len(out) if out else 31.0


def plan_chunks(gops: list[Gop], fps: float, cuts=()) -> list[list[Gop]]:
    """Group whole GOPs into chunks; a chunk also starts at every frame number in cuts (chapters)."""
    cuts, out = set(cuts), []
    for g in gops:
        if out:
            cur = out[-1]
            n, k = sum(len(x.pics) for x in cur), len(g.pics)
            if g.first_frame not in cuts and n < TARGET_S * fps and n + k <= min(MAX_FRAMES, MAX_S * fps):
                cur.append(g)
                continue
        out.append([g])
    # a very short chunk (before a chapter, at the end) joins the one before when the limits allow it
    for i in range(len(out) - 1, 0, -1):
        a, b = (sum(len(x.pics) for x in c) for c in out[i - 1:i + 1])
        if b < MIN_S * fps and a + b <= min(MAX_FRAMES, MAX_S * fps) and out[i][0].first_frame not in cuts:
            out[i - 1:i + 1] = [out[i - 1] + out[i]]
    return out


def _align(b: bytearray, n: int) -> None:
    b.extend(bytes(-len(b) % n))


def first_block(frame: int, fps_num: int, fps_den: int, rate: int) -> int:
    """Number of the first ADPCM block whose first sample is presented at or after a frame."""
    n = frame * rate * fps_den             # sample position * fps_num
    return -(-n // (fps_num * adpcm.SAMPLES))


def blocks_needed(frames: int, fps_num: int, fps_den: int, rate: int) -> int:
    """Blocks that cover a stream of this many frames completely."""
    return max(1, first_block(frames, fps_num, fps_den, rate))


def write(path, m1v, *, width: int, height: int, fps_num: int, fps_den: int, aspect: int = 0, project_id: int = 0,
          start_ms: int = 0, audio=(), audio_rate: int = 0, subs=(), chapter_frames=(), frames=None, gops=None,
          cancel=None) -> dict:
    """Mux one .DCV file.
    m1v            MPEG-1 elementary stream file (closed GOPs)
    audio          per track: uint8 array (blocks, 512 * channels) of ADPCM, or int16 PCM (n,) / (n, channels)
    subs           per track: list of SubEvent (title time)
    chapter_frames frame numbers (of the .m1v) that must begin a chunk
    frames         (first, end) of the .m1v to use (a part of a title), both at GOP starts; None = all
    Returns {frames, chunks, bytes, max_chunk}. The file appears under its name only when complete."""
    if width % 16 or height % 16 or not (0 < width <= 640 and 0 < height <= 480):
        raise BuildError(f"Video size {width}x{height} is not possible on the Dreamcast player.")
    if len(audio) > MAX_AUDIO or len(subs) > MAX_SUBS:
        raise BuildError(f"At most {MAX_AUDIO} audio and {MAX_SUBS} subtitle tracks fit into one title.")
    gops = gops or index_m1v(m1v)
    total = gops[-1].first_frame + len(gops[-1].pics)
    f0, f1 = frames or (0, total)
    starts = {g.first_frame for g in gops} | {total}
    if f0 not in starts or f1 not in starts or f0 >= f1:
        raise BuildError("A title part does not begin at a key frame.")
    for c in chapter_frames:
        if f0 <= c < f1 and c not in starts:
            raise BuildError(f"The chapter at frame {c} does not begin at a key frame.")
    sel = [g for g in gops if f0 <= g.first_frame < f1]
    fps, count = fps_num / fps_den, f1 - f0
    chunks = plan_chunks(sel, fps, chapter_frames)
    tracks = []
    for a in audio:
        a = np.asarray(a) if not isinstance(a, np.memmap) else a
        tracks.append(a if a.dtype == np.uint8 else adpcm.encode(a, audio_rate, Path(path).parent))
    need = blocks_needed(count, fps_num, fps_den, audio_rate) if tracks else 0
    for i, a in enumerate(tracks):
        if len(a) < need:
            raise BuildError(f"Audio track {i + 1} is shorter than the video ({len(a)} of {need} blocks).")
    evs = []
    for t in subs:
        t = sorted(t, key=lambda e: (e.start_ms, e.end_ms))
        evs.append([(e.id or k + 1, e) for k, e in enumerate(t)])
    ahead, live = [0] * len(evs), [[] for _ in evs]        # per track: next event, events that may still be visible
    index, max_sec = [], 0
    data_sector = 1 + -(-(len(chunks) + 1) * INDEX.size // SECTOR)
    tmp = Path(str(path) + ".part")
    with open(m1v, "rb") as src, open(tmp, "wb") as out:
        out.write(bytes(data_sector * SECTOR))
        sec = data_sector
        for ci, ch in enumerate(chunks):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            first = ch[0].first_frame - f0
            n = sum(len(g.pics) for g in ch)
            b = bytearray(CHUNK.size)
            rng = [(0, 0)] * (2 + MAX_AUDIO + MAX_SUBS)

            def add(slot, data):
                _align(b, 32)
                rng[slot] = (len(b), len(data))
                b.extend(data)
            # pictures: display position within the chunk = position of the GOP + temporal reference
            base, pics, disp = ch[0].offset, bytearray(), 0
            for g in ch:
                if g.pics[0][1] != 1 or sorted(p[2] for p in g.pics) != list(range(len(g.pics))):
                    raise BuildError("The video encoder produced a damaged picture group.")
                for o, typ, tref in g.pics:
                    pics += PICTURE.pack(o - base | typ << 28, disp + tref, 0)
                disp += len(g.pics)
            add(1, pics)
            for i, a in enumerate(tracks):
                k0 = first_block(first, fps_num, fps_den, audio_rate)
                k1 = need if ci == len(chunks) - 1 else first_block(first + n, fps_num, fps_den, audio_rate)
                if k1 > k0:
                    add(2 + i, AUDIO.pack(k0 * adpcm.SAMPLES, k1 - k0, *[0] * 6) + a[k0:k1].tobytes())
            t0 = start_ms + first * 1000 * fps_den // fps_num
            t1 = start_ms + -(-(first + n) * 1000 * fps_den // fps_num)
            for i, t in enumerate(evs):
                while ahead[i] < len(t) and t[ahead[i]][1].start_ms < t1:
                    live[i].append(t[ahead[i]])
                    ahead[i] += 1
                vis = live[i] = [x for x in live[i] if x[1].end_ms > t0]
                if not vis:
                    continue
                _align(b, 32)
                o0 = len(b)
                table = SUBS.pack(len(vis), 0, 0, 0)
                body, pos = bytearray(), o0 + SUBS.size + SUB_EVENT.size * len(vis)
                for k, e in vis:
                    body.extend(bytes(-(pos + len(body)) % 4))
                    table += SUB_EVENT.pack(k, e.start_ms, e.end_ms, e.x, e.y, e.w, e.h, SUB_FORCED * bool(e.forced),
                                            pos + len(body), len(e.data))
                    body += e.data
                add(2 + MAX_AUDIO + i, table + body)
            src.seek(base)
            add(0, src.read(ch[-1].end - base))
            b.extend(bytes(32))                      # the decoder may read 32 bytes past the end
            _align(b, SECTOR)
            if len(b) > MAX_CHUNK:
                raise BuildError(f"The video around {first / fps:.0f} s needs too much data ({len(b) // 1024} KB in one block, "
                                 f"limit {MAX_CHUNK // 1024}). Choose a lower video bitrate.")
            CHUNK.pack_into(b, 0, CHUNK_MAGIC, len(b) // SECTOR, first, n, *[v for r in rng for v in r])
            out.write(b)
            index.append((sec, first))
            sec += len(b) // SECTOR
            max_sec = max(max_sec, len(b) // SECTOR)
        index.append((sec, count))
        chans = [a.shape[1] // adpcm.BLOCK for a in tracks]
        out.seek(0)
        out.write(HEADER.pack(MAGIC, *VER, project_id & 0xFFFFFFFF, width, height, fps_num, fps_den, count, len(chunks), 1,
                              data_sector, sec, start_ms, max_sec, aspect, len(tracks), len(evs), 0,
                              audio_rate if tracks else 0, *(chans + [0] * (8 - len(chans)))))
        out.seek(SECTOR)
        out.write(b"".join(INDEX.pack(*r) for r in index))
        out.flush()
        os.fsync(out.fileno())
    tools.replace(tmp, path)
    return {"frames": count, "chunks": len(chunks), "bytes": sec * SECTOR, "max_chunk": max_sec * SECTOR}


class Reader:
    """Parsed .DCV file. Raises ValueError when the header or index is unusable."""
    FIELDS = ("magic ver_major ver_minor project_id width height fps_num fps_den frame_count chunk_count index_sector "
              "data_sector total_sectors start_ms max_chunk_sectors aspect audio_count sub_count flags audio_rate").split()

    def __init__(self, path):
        self.path = Path(path)
        self.f = open(path, "rb")
        try:
            h = self.f.read(HEADER.size)
            if len(h) < HEADER.size:
                raise ValueError("file too short")
            v = HEADER.unpack(h)
            for k, x in zip(self.FIELDS, v):
                setattr(self, k, x)
            self.audio_channels = v[len(self.FIELDS):]
            if self.magic != MAGIC or self.ver_major != VER[0]:
                raise ValueError("not a DCV file of version 1")
            if not self.fps_num or not self.fps_den or self.chunk_count > 1 << 20:
                raise ValueError("damaged header")
            self.f.seek(self.index_sector * SECTOR)
            raw = self.f.read((self.chunk_count + 1) * INDEX.size)
            if len(raw) != (self.chunk_count + 1) * INDEX.size:
                raise ValueError("index is cut off")
            self.index = list(INDEX.iter_unpack(raw))
        except Exception:
            self.f.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.f.close()

    def chunk(self, i: int) -> dict:
        a, b = self.index[i][0], self.index[i + 1][0]
        self.f.seek(a * SECTOR)
        d = self.f.read((b - a) * SECTOR)
        if len(d) != (b - a) * SECTOR or len(d) < CHUNK.size:
            raise ValueError(f"chunk {i} is cut off")
        magic, sectors, first, n, *r = CHUNK.unpack_from(d)
        rng = list(zip(r[::2], r[1::2]))
        if magic != CHUNK_MAGIC or sectors != b - a or first != self.index[i][1]:
            raise ValueError(f"chunk {i} has a damaged header")
        for o, s in rng:
            if s and (o % 32 or o < CHUNK.size or o + s > len(d)):
                raise ValueError(f"chunk {i} points outside itself")
        part = lambda k: d[rng[k][0]:rng[k][0] + rng[k][1]] if rng[k][1] else b""
        aud = []
        for k in range(self.audio_count):
            p = part(2 + k)
            if p:
                s0, blocks, *_ = AUDIO.unpack_from(p)
                bs = adpcm.BLOCK * self.audio_channels[k]
                if len(p) != AUDIO.size + blocks * bs:
                    raise ValueError(f"chunk {i}: audio size is wrong")
                aud.append((s0, np.frombuffer(p, np.uint8, offset=AUDIO.size).reshape(blocks, bs)))
            else:
                aud.append(None)
        subs = []
        for k in range(self.sub_count):
            p, ev = part(2 + MAX_AUDIO + k), []
            if p:
                for q in range(SUBS.unpack_from(p)[0]):
                    eid, s, e, x, y, w, h, fl, o, n2 = SUB_EVENT.unpack_from(p, SUBS.size + q * SUB_EVENT.size)
                    if o + n2 > len(d):
                        raise ValueError(f"chunk {i}: subtitle outside the chunk")
                    ev.append(SubEvent(s, e, x, y, w, h, d[o:o + n2], bool(fl & SUB_FORCED), eid))
            subs.append(ev)
        return {"first": first, "frames": n, "video": part(0), "audio": aud, "subs": subs,
                "pictures": [(o & 0xFFFFFFF, o >> 28, disp) for o, disp, _ in PICTURE.iter_unpack(part(1))]}

    def chunks(self):
        for i in range(self.chunk_count):
            yield self.chunk(i)


def extract_video(path):
    """Iterator over the video data, for feeding a decoder."""
    with Reader(path) as r:
        for c in r.chunks():
            yield c["video"]


def verify(path, cancel=None) -> list[Check]:
    """Check every chunk of a .DCV file against the format."""
    name = Path(path).name
    try:
        r = Reader(path)
    except (OSError, ValueError, struct.error) as e:
        return [Check(f"{name}: header", False, str(e))]
    with r:
        bad: list[str] = []
        need = lambda ok, msg: bad.append(msg) if not ok and len(bad) < 20 else None
        size = Path(path).stat().st_size
        need(size == r.total_sectors * SECTOR, f"file has {size} bytes, header says {r.total_sectors * SECTOR}")
        need(r.width % 16 == 0 and r.height % 16 == 0 and 0 < r.width <= 640 and 0 < r.height <= 480, "video size")
        need(r.audio_count <= MAX_AUDIO and r.sub_count <= MAX_SUBS, "track count")
        need(r.index_sector == 1 and r.index[0] == (r.data_sector, 0) and r.index[-1] == (r.total_sectors, r.frame_count), "index ends")
        need(not r.audio_count or r.audio_rate in (44100, 32000, 22050), f"audio rate {r.audio_rate}")
        need(r.data_sector >= 1 + -(-len(r.index) * 8 // SECTOR), "index overlaps the data")
        head = [Check(f"{name}: header", not bad, "; ".join(bad) or f"{r.width}x{r.height}, {r.frame_count} pictures")]
        bad.clear()
        nxt = [0] * r.audio_count
        frame, longest, ids = 0, 0, [dict() for _ in range(r.sub_count)]
        fps = r.fps_num / r.fps_den
        try:
            for i, c in enumerate(r.chunks()):
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                n = c["frames"]
                need(c["first"] == frame and 0 < n <= MAX_FRAMES and n <= MAX_S * fps + 1, f"chunk {i}: {n} pictures from {c['first']}")
                v, p = c["video"], c["pictures"]
                longest = max(longest, r.index[i + 1][0] - r.index[i][0])
                need(len(p) == n and sorted(x[2] for x in p) == list(range(n)), f"chunk {i}: picture list")
                need(bool(p) and p[0][0] == 0 and p[0][1] == 1 and v[:4] == b"\0\0\1\xb3", f"chunk {i}: does not begin with a key picture")
                for (o, typ, _), (o2, *_) in zip(p, p[1:] + [(len(v), 0, 0)]):
                    k = v.find(b"\0\0\1\0", o, o2)
                    need(k >= 0 and v[k + 5] >> 3 & 7 == typ and v[o:o + 3] == b"\0\0\1", f"chunk {i}: picture at {o}")
                frame += n
                for k, a in enumerate(c["audio"]):
                    if a is None:
                        continue
                    need(a[0] == nxt[k] * adpcm.SAMPLES, f"chunk {i}: audio {k} does not continue")
                    need(nxt[k] == first_block(c["first"], r.fps_num, r.fps_den, r.audio_rate), f"chunk {i}: audio {k} out of step")
                    nxt[k] += len(a[1])
                    hd = a[1][:, :4 * r.audio_channels[k]].reshape(len(a[1]), -1, 4)
                    need(hd[..., 2].max(initial=0) <= 88 and not hd[..., 3].any(), f"chunk {i}: audio {k} block header")
                t0, t1 = (r.start_ms + (c["first"] + q) * 1000 / fps for q in (0, n))
                for k, ev in enumerate(c["subs"]):
                    for e in ev:
                        need(e.start_ms < e.end_ms and e.start_ms < t1 + 1 and e.end_ms > t0 - 1, f"chunk {i}: subtitle {e.id} time")
                        need(e.x >= 0 and e.y >= 0 and e.x + e.w <= 640 and e.y + e.h <= (360 if r.aspect else 480), f"subtitle {e.id} position")
                        key = (e.start_ms, e.end_ms, e.x, e.y, e.data)
                        if ids[k].setdefault(e.id, key) is key:
                            need(bitmap.decode(e.data)[0].shape == (e.h, e.w), f"subtitle {e.id} size")
                        else:
                            need(ids[k][e.id] == key, f"chunk {i}: subtitle {e.id} differs from its first copy")
        except (ValueError, struct.error) as e:
            bad.append(str(e))
        need(frame == r.frame_count, f"{frame} pictures, header says {r.frame_count}")
        need(longest == r.max_chunk_sectors and longest * SECTOR <= MAX_CHUNK, f"largest chunk {longest} sectors")
        out = head + [Check(f"{name}: all {r.chunk_count} chunks", not bad, "; ".join(bad) or f"largest {longest * 2} KB")]
        if r.audio_count:
            want = blocks_needed(r.frame_count, r.fps_num, r.fps_den, r.audio_rate)
            ms = [round((k * adpcm.SAMPLES / r.audio_rate - r.frame_count / fps) * 1000) for k in nxt]
            out.append(Check(f"{name}: audio length", all(k == want for k in nxt), f"audio minus video {ms} ms"))
        return out
