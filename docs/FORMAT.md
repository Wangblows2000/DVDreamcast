# File formats

Sources: `dvdreamcast/model.py` (project file), `player/include/dcfmt.h` (disc files), `dvdreamcast/build/` and
`dvdreamcast/image/` (writers). If this text and the code differ, the code is right.

## 1. project.json

The analysed DVD and your choices. UTF-8 JSON. Version **1.0**, `"format": "dvdreamcast-project"`.
Times are in milliseconds. Coordinates are DVD source pixels.

| Key | Content |
|---|---|
| `format`, `version` | identifier and `[major, minor]` |
| `name`, `project_id` | disc name; 32-bit number made from the source image. The number in `PROJECT.DCM` also covers the contents, so it is the same on all discs of a set and differs between builds with other choices |
| `source` | path, size, volume id, hash of the start of the image, `encrypted`, notes |
| `titles[]` | id (`t001`), DVD numbers, name, kind (`feature`, `extra`, `other`) and reason, duration, angles, video facts, chapters, audio and subtitle tracks, cells (sector ranges), palette, size |
| `menus[]` | id (`m001`), domain, video facts, cells, palette, still and loop behaviour, audio, buttons (position, neighbours, colours, label) |
| `nav` | `first_play`, `root`, `nodes[]`, `notes[]` |
| `build` | `output` (gdi, cdi), `profile`, per title choices, `include_menus`, `cdr_minutes`, `allow_multi_disc`, overrides, `deinterlace`, output folder and name |
| `extra` | other data |

A navigation node has a `type` (`stop`, `menu`, `play`, `resume`), a menu or title id, button, chapter range, track
changes, `next`, `menu_node` and, for menus, one target node per button. Node references are indexes into `nodes`.

**Versioning.** A different major number is refused. A higher minor number is accepted. Unknown keys at the top level are
kept in `extra`. Unknown keys inside nested objects are ignored and lost on save.

## 2. Files on the disc

ISO9660 root directory, upper-case 8.3 names.

| File | Content |
|---|---|
| `1ST_READ.BIN` | the player (scrambled on CDI only) |
| `PROJECT.DCM` | runtime manifest |
| `MENUS.DCI` | menu bitmaps |
| `Tnnn_pp.DCV` | title `nnn` (from 001), part `pp` (from 01) |
| `Mnnn.DCV` | menu background `nnn` |

Each disc of a set has the player, its own manifest, all menu files and its own title parts.

All integers are little endian. Structures are naturally aligned and contain no pointers. `0xFFFFFFFF` means "none".

### Picture space

The full video frame maps to 640 x H. H is 480 for 4:3 and 360 for 16:9. All button and subtitle rectangles use this
space. The player maps it to the screen according to the TV shape setting.

### Versioning of disc files

Format version **1.0** (`DCF_VER_MAJOR`, `DCF_VER_MINOR`). The player refuses a manifest with another major version and
shows a message. A new minor version may only append fields.

## 3. PROJECT.DCM

Header (`dcm_header`): magic `DVCM`, version, file size, CRC-32 (zlib, computed with the field set to 0), project id,
disc index (from 1) and count, title string, first node, root menu node, flags (bit 0: main content is PAL), then one
`{offset, count}` pair per table, and 4 reserved words. The player limits the file to 3 MiB.

Strings are NUL-terminated UTF-8, limited to Latin-1 characters. For the string table, `count` is the size in bytes.

| Table | Record | Content |
|---|---|---|
| titles | `dcm_title` | name, duration, ranges into parts, chapters, audio and subs; aspect; kind; default tracks |
| parts | `dcm_part` | start and end time, disc number, part number |
| chapters | `dcm_chapter` | start time, name |
| audio, subs | `dcm_track` | language, name, channels, flags (commentary, forced), DVD stream number |
| menus | `dcm_menu` | background stream, buttons, overlay, hold and loop times, button start, aspect, flags (loop, end takes next), name |
| buttons | `dcm_button` | rectangle, four neighbours, auto-action flag, images for normal, selected, activated |
| nodes | `dcm_node` | type (0 stop, 1 menu, 2 play, 3 resume), track changes, menu or title, button or chapter, end chapter, next, Menu-button node, first target |
| targets | `uint32` | node index per menu button |
| images | `dcm_image` | byte range in `MENUS.DCI`, position and size |
| strings | bytes | string data |

## 4. Bitmaps

Used in `MENUS.DCI` and in subtitle events (`dci_bitmap`): width, height, 16 ARGB4444 palette entries, then run-length
coded 4-bit indices, row by row. Index 0 is transparent. At most 640 x 480. A run does not cross a row end.

| Code | Meaning |
|---|---|
| `0x00` | rest of the row is index 0 |
| `0x10`..`0x7F` | `(n << 4) \| i`: n (1..7) pixels of index i |
| `0x80`..`0xFF`, then `i` | `(code & 0x7F) + 8` pixels of index i |

## 5. .DCV streams

Video, all audio tracks and all subtitle tracks of one title part, interleaved. Menu backgrounds use the same format.

Layout: sector 0 holds `dcv_header` (magic `DCV1`, version, project id, coded size, frame rate, frame and chunk counts,
sector positions, start time in the title, largest chunk, aspect, track counts, audio rate and channels). The chunk index
starts at sector 1: one `{sector, first_frame}` pair per chunk plus an end record. The chunks follow.

A chunk (magic `DCHK`) is sector aligned, holds one or more closed GOPs (about 0.25 to 1.2 s) and can be decoded on its
own. Limits: 1 MiB, 64 pictures, 8 audio tracks, 32 subtitle tracks. Its header has byte ranges for:

- **video**: MPEG-1 video elementary stream.
- **pictures**: one record per picture: offset, type (I, P, B), display position.
- **audio** (per track): `dcv_audio` (first sample, block count), then IMA ADPCM blocks. Each block has 1017 samples and
  its own start state: 512 bytes mono, 1024 bytes stereo (Microsoft IMA WAV layout).
- **subs** (per track): the events visible in this chunk, each with id, start and end time, rectangle, forced flag and a
  bitmap. An event that spans chunks is repeated.

## 6. Disc images

- **GDI**: `track01.bin` (low density data), `track02.raw` (audio), `track03.bin` (high density, from LBA 45000, with
  IP.BIN and the files) and `disc.gdi`. `1ST_READ.BIN` ends 150 sectors before the end of the area (LBA 549150), because a
  real console does not load it from another place on a GD-ROM; track 3 therefore always has its full length. Track 1 holds a second directory that points to the files in track 3.
- **CDI** (DiscJuggler 4): an audio session, then a data session at LBA 11702 (mode 2 form 1).
