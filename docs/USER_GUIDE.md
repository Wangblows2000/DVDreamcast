# User guide

## What you need

- A DVD-Video ISO image of a disc that is **not copy protected**. Protected discs are refused. The program does not
  remove protection.
- ffmpeg. The packages contain it. If you run from source, install a full build, version 5 or newer. The program looks
  in this order: the `DVDC_FFMPEG` setting (if set, only that), an `ffmpeg` folder next to the program, your system path.
- Free disk space. A build needs about three times the size of the finished disc images when the working files and the
  images are on the same drive.
- To play: a drive emulator, a software emulator, or a CD-R and a console that can start it.

## GDI or CDI

| | GDI | CDI |
|---|---|---|
| Use it with | optical drive emulators (GDEMU, MODE) and software emulators | a CD-R (80 or 74 minutes), also emulators |
| Burn to CD-R | **No.** A GDI cannot be burned to a normal CD-R | Yes |
| Console | one fitted with a drive emulator | one that boots MIL-CDs |
| Space | GD-ROM size, about 1 GB | CD-R size, about 700 MB |

Most consoles made before about late 2000 can boot MIL-CDs. We have not tested this on any console.

## Step by step

1. **Choose a DVD.** Press "Choose DVD image" or drop an ISO file on the window. You can also open a project file.
   The program reads the disc structure and follows every menu. This can take a while.
2. **What is on the DVD.** Titles, bonus videos, tracks and menus are listed. Everything is kept unless you untick it.
3. **What kind of disc.** Choose GDI or CDI, a profile, the output folder and a name.
4. **Check before building.** You see the number of discs, sizes, a time estimate and every change the program must make.
   If something is left out, you must tick a box to accept that.
5. **Building.** You can cancel. Finished parts are kept, and "Resume build" continues the work.
6. **Result.** Open the report (HTML, with a JSON copy) and the output folder. Read the checks.

The report and the images are written to your output folder. A working folder `dvdreamcast-work-...` is made there during
the build. After a good build it is removed and the log is kept as `..._build.log`. After a failed or cancelled build it
stays, so the work can continue.

`Ctrl+O` opens a DVD image. `Ctrl+S` saves the project.

## Profiles

| Profile (name in the window) | What it does |
|---|---|
| Best picture (`quality`) | Keeps the largest picture size and 44.1 kHz sound. Uses more discs if needed. |
| Balanced (`balanced`, default) | Good picture at a moderate size. May lower the sound to 32 kHz. |
| Fit more on a disc (`content`) | Lower bit rates. May also lower the picture size and sound to 22.05 kHz. |

"Advanced settings" can set the video bit rate and size, the audio sample rate, deinterlacing, the CD-R length, and
whether more than one disc may be used. Values above what the player can handle are reduced.

## Using the disc

- **GDI:** each disc is a folder with a `.gdi` file and three track files. Copy the folder to your drive emulator as its
  instructions say, or open the `.gdi` file in an emulator.
- **CDI:** burn the `.cdi` file with a program that understands DiscJuggler images, or open it in an emulator.

## Player controls

The analog stick works like the D-pad.

### While a title plays

| Button | Action |
|---|---|
| A or Start | Play / pause |
| B | Stop |
| Left / right trigger | Rewind / fast forward. Press again for x2, x4, x8, x16. A or Start to play. |
| D-pad left / right | Previous / next chapter |
| D-pad up | Control panel |
| D-pad down | Show or hide information |
| X | Next audio track |
| Y | Next subtitle track, then off |

While winding, you see single pictures without sound.

### In a DVD menu

| Button | Action |
|---|---|
| D-pad | Move between buttons |
| A | Press the button |
| B | Back to the previous menu |
| Start | Control panel |

### Stopped, title list, control panel

| Screen | Buttons |
|---|---|
| Stopped | A or Start: continue. B: title list. |
| Title list | D-pad up/down: choose. Left/right: one page. A or Start: play. B: back to the stopped screen or root menu. |
| Panel icons | Left/right: choose. A or up: open. B, Start or down: close. |
| Panel lists | Up/down: choose. Left/right: one page. A or Start: select. B: back. |
| Go to time | Left/right: digit. Up/down: change. A or Start: go. B: back. |
| Anywhere | A + B + X + Y + Start together: leave the player |

The panel has: Titles, Chapters, Audio, Subtitles, Go to time, Repeat (off, chapter, title), TV shape (4:3 or 16:9),
Display (automatic, 50 Hz, 60 Hz), Disc menu, Stop, Help. Items that do not apply are greyed out.

After you change the display rate, the player asks if you see the picture. With no answer it goes back after 12 seconds.
Automatic uses 50 Hz only for PAL material on a European console with a cable that allows it.

## Multi-disc sets

If the content does not fit, the program makes several discs. Short titles stay whole. Long titles are cut at chapters.
Menus are on every disc. File names end with "(disc 1 of 2)" and so on.

The player asks for the right disc when it needs it. Open the lid, change the disc, close the lid.
With a drive emulator, switch to the other image. This has not been tested on hardware.

## Resume and the memory card (VMU)

The player saves your position, the audio and subtitle track, and the TV shape and display settings in a file named
`DVDREAMC.SYS` (2 blocks). It holds positions for up to 12 projects. When you insert the disc again, you can choose
"Resume" or "Start over".

**The card is written when you press Stop, leave with the five-button combination, open the lid, or must change discs.
If you just switch the console off during playback, the position is not saved. Press B first.**

A position is not kept for the first 10 seconds or the last 15 seconds of a title.
Two discs built from the same ISO share one saved position, even if you chose different titles.

## Command line

```sh
dvdreamcast-cli analyze movie.iso -o project.json
dvdreamcast-cli estimate project.json --output cdi --profile content
dvdreamcast-cli build movie.iso --output gdi --out discs
dvdreamcast-cli validate discs/Movie/Movie.gdi
```

`--audio` and `--subs` take track numbers that **start at 0**, as printed by `analyze`. The window and the report count
from 1. Run `dvdreamcast-cli build --help` for all options.

## Troubleshooting

| Problem | What to do |
|---|---|
| "No usable ffmpeg was found" | Install a full ffmpeg build, or put it into an `ffmpeg` folder next to the program. The message lists what is missing. |
| "This disc image is copy protected" | This disc is not supported. |
| "The DVD image has changed since it was analysed" | Analyse the ISO again. |
| "Not enough free disk space" | Free space, or choose another output folder. |
| It does not fit | Leave out titles or tracks, choose "Fit more on a disc", or allow more discs. |
| "The video around ... needs too much data" | Choose a lower video bit rate. |
| The build stopped | Start it again. Finished parts are reused. Look at `build.log` in the working folder. |
| CD-R does not start | The console may not boot MIL-CDs. Try a GDI with a drive emulator or an emulator. |
| "This disc uses format ..." | The player and the disc data do not match. Build the disc again with the current program. |
| "PROJECT.DCM is damaged" | The disc or the file is bad. Check the image with `validate`, then burn or copy again. |
