# Architecture

The PC compiles, the Dreamcast plays. Nothing DVD-specific (IFO, VOB, VM commands, MPEG-2, AC3) reaches the console.

    DVD ISO --dvd.analyze--> Project (project.json) --user choices--> build.build --> GDI / CDI + report
                                                                        |  media: ffmpeg -> MPEG-1 + IMA ADPCM + bitmaps
                                                                        |  compile: PROJECT.DCM, MENUS.DCI, *.DCV
                                                                        '  image: ISO9660 + IP.BIN + 1ST_READ.BIN (universal player)

| Component | Where | Contract |
|---|---|---|
| Source analysis, DVD VM evaluation | `dvdreamcast/dvd/` | returns `model.Project` |
| Intermediate format | `dvdreamcast/model.py` | `project.json`, versioned |
| Conversion engine | `dvdreamcast/media/`, `dvdreamcast/build/` | `player/include/dcfmt.h` |
| Disc images | `dvdreamcast/image/` | files -> GDI/CDI, validator |
| GUI, CLI, report | `dvdreamcast/gui/`, `cli.py`, `report.py` | only uses the public API below |
| Universal player | `player/` (C, KallistiOS) | `player/include/dcfmt.h`; binary shipped as `dvdreamcast/data/player.bin` |

## Decisions
1. **MPEG-1 video with our own SH-4 decoder instead of Sofdec.** The Sofdec encoder/muxer and the player binary in
   video2dreamcastdisc come from the leaked Sega SDK and may not be redistributed; that player also has no menus, tracks or
   seeking. Sofdec video *is* MPEG-1, so quality is the same or better. YUV to RGB is done by the PVR's YUV converter.
2. **One interleaved stream per title (.DCV).** Chunks of ~0.5 s hold the video GOP, every audio track and every subtitle
   track. Switching a track never seeks, never restarts; seeking is one read. Cost: all tracks pass the drive (a few hundred
   kbit/s each, the drive has ~10 Mbit/s).
3. **IMA ADPCM audio, decoded in software to 16-bit PCM for the AICA.** Each 23 ms block carries its state, so a stream can be
   entered anywhere. ADX (the reference project's format) costs more CPU for similar quality; AICA hardware ADPCM cannot be
   entered in mid-stream without a click. The AICA play position is the master clock.
4. **Subtitles are 16-colour bitmaps in the stream** (rendered and scaled on the PC), drawn as paletted textures. Only the events
   of the chunks around the play position are in memory.
5. **Navigation is precomputed.** The DVD virtual machine runs on the PC, exploring every button from every reachable state;
   the result is a plain graph of nodes. The console never evaluates a DVD command.
6. **Menus are streams too**: background (still = one picture) as .DCV, highlights as bitmaps per button state.

7. **The whole disc is used** (`BuildOptions.fill_disc`, on by default). `build/plan.py` raises the picture bit rate until the disc
   is full or the player's limit (`media/limits.py`) is reached. `image/` then makes the image as large as the medium: player and
   small files first, zeros, and the `.DCV` media files last, at the outer edge.

## Python API between components
```python
dvdreamcast.dvd.analyze(iso_path, progress=None, cancel=None) -> model.Project       # raises dvd.DvdError(user message)
dvdreamcast.build.estimate(project) -> results.Estimate                              # fast, no ffmpeg run
dvdreamcast.build.build(project, work_dir, progress=None, cancel=None) -> results.BuildResult   # raises build.BuildError / Cancelled
dvdreamcast.image.make_gdi(files, out_dir, name, title) / make_cdi(files, out_path, title) ; validate_image(path) -> list[results.Check]
dvdreamcast.report.write(project, result, out_dir) -> (html_path, json_path)
```
`progress(fraction 0..1, message)`; `cancel` is a `threading.Event`. All paths are str or Path. Logging: the `dvdreamcast` logger.
Must run on Linux and Windows (Python 3.11+): no shell, no POSIX-only calls, ffmpeg found by `media/tools.py`.
