# User guide

## What you need

- A DVD-Video ISO image of a disc that is **not copy protected**. Protected discs are refused. The program does not
  remove protection.
- ffmpeg. The packages contain it. If you run from source, install a full build, version 5 or newer. The program looks
  in this order: the `DVDC_FFMPEG` setting (if set, only that), an `ffmpeg` folder next to the program, your system path.
- Free disk space: about three times the size of the finished disc images when the working files and the images are on the
  same drive. A finished disc has its full size: about 1 GB for a GDI, about 0.8 GB for an 80 minute CDI.
- To play: a drive emulator, a software emulator, or a CD-R and a console that can start it.

## GDI or CDI

| | GDI | CDI |
|---|---|---|
| Use it with | optical drive emulators (GDEMU, MODE) and software emulators | a CD-R (80 or 74 minutes), also emulators |
| Burn to CD-R | **No.** A GDI cannot be burned to a normal CD-R | Yes |
| Console | one fitted with a drive emulator | one that boots MIL-CDs |
| Space for content | about 1 GB | about 700 MB (80 minutes), 650 MB (74 minutes) |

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
| Maximum quality (`quality`) | One disc if its picture is acceptable. Otherwise as few discs as needed, and the program asks you first. |
| Balanced (`balanced`, default) | Always one disc. If the picture would be poor, it refuses and tells you what to change. |
| Maximum content (`content`) | Always one disc with everything that you kept, even if the picture becomes poor. |

When space is short, the program chooses the picture size, the bit rate and the sound rate (44.1, 32 or 22.05 kHz) that
together look best. No profile leaves space unused, see the next section. The window recommends a profile for your DVD.

### How the space on a disc is used

Every disc is used completely (setting "Fill the disc completely", on by default; command line: `--no-fill` turns it off):

1. The bit rate of the picture is raised until the disc is full, or until the limit of what the console can play is reached.
2. If space is still left, for example with a short film, the rest is filled with empty data (zeros). The film files then lie
   at the outer edge of the disc, where the drive reads fastest. The filler does not change the picture.

So the image always has the full size of a GD-ROM or of the chosen CD-R, whatever the length of the film. Choose the CD-R
length that you will really burn. The check page and the report say how much of each disc is content, and why it is not more.
With the setting off, the bit rate stops at a good value and the image ends after the last file.

### Advanced settings

"Advanced settings" can set the video bit rate and size, the audio sample rate, deinterlacing, the CD-R length, and
whether more than one disc may be used. Values above what the player can handle are reduced.

## Using the disc

- **GDI:** each disc is a folder with `disc.gdi` and three track files. Copy the folder to your drive emulator as its
  instructions say, or open `disc.gdi` in an emulator. Do not rename the files.
  - GDEMU wants a number as the folder's name: `02`, `03` and so on (`01` is the menu or the disc that starts by itself).
    It ignores image files that are not called `disc`. For a CDI: put it into such a folder as `disc.cdi`.
  - A GDI made with version 1.0.0 does not start on a real console. Convert it again.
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
| Stopped | A or Start: continue. B: title list. X: disc menu (if the disc has one). |
| Title list | D-pad up/down: choose. Left/right: one page. A or Start: play. B: back to the stopped screen or root menu. |
| Panel icons | Left/right: choose. A or up: open. B, Start or down: close. |
| Panel lists | Up/down: choose. Left/right: one page. A or Start: select. B: back. |
| Volume (last line of the Audio list) | Left/right: 0 to 150 % in steps of 10 %. A or B: back. |
| Go to time | Left/right: digit. Up/down: change. A or Start: go. B: back. |
| Anywhere | A + B + X + Y + Start together: leave the player |

The panel has: Titles, Chapters, Audio, Subtitles, Go to time, Repeat (off, chapter, title), TV shape (4:3 or 16:9),
Display (automatic, 50 Hz, 60 Hz), Disc menu, Stop, Help. Items that do not apply are greyed out.

The volume also applies to the disc's menus and is kept on the memory card. Above 100 % the quiet parts become louder; parts
that are loud already can distort.

While the panel is open in a DVD menu, the menu waits: buttons do not reach it, and it does not go on by itself.

After you change the display rate, the player asks if you see the picture. With no answer it goes back after 12 seconds.
Automatic uses 50 Hz only for PAL material on a European console with a cable that allows it.

### On the memory card's screen

While a title plays, the VMU shows the name of the disc, the title, "current time/total time" and a progress bar. Long names scroll.
Titles under an hour show minutes and seconds only. In a DVD menu it shows the disc name and "Menu".

## Disc titles

Every disc is titled after its ISO file: `nanacast.iso` becomes "nanacast DVDreamcast". The image file gets the same name unless you type another one.

## Multi-disc sets

Only the profile "Maximum quality" makes several discs, and only if one disc cannot give an acceptable picture. Short titles stay whole. Long titles are cut at chapters.
Menus are on every disc. File names end with "(disc 1 of 2)" and so on.

The player asks for the right disc when it needs it. Open the lid, change the disc, close the lid.
With a drive emulator, switch to the other image. This has not been tested on hardware.

## Resume and the memory card (VMU)

The player saves your position, the audio and subtitle track, and the TV shape and display settings in a file named
`DVDREAMC.SYS` (2 blocks). It holds positions for up to 12 projects. When you insert the disc again, you can choose
"Resume" or "Start over".

**The card is written when you press Stop, pause for 2 seconds, go to the disc menu or the title list, reach the end of a
title, leave with the five-button combination, open the lid, or must change discs. If you just switch the console off during
playback, the position is not saved. Pause or press B first.** Writing takes about a second.

If nothing could be saved, the player says "Not saved: no free memory card". Then there is no memory card, or not enough free space on it.

In the first 10 seconds of a title nothing is saved. In the last 15 seconds the title counts as watched and its position
is removed. Watching an extra does not change the
saved position of the film.
Two discs built from the same ISO share one saved position only if you chose the same titles, tracks and menus.

## Command line

```sh
dvdreamcast-cli analyze movie.iso -o project.json
dvdreamcast-cli estimate project.json --output cdi --profile content
dvdreamcast-cli build movie.iso --output gdi --out discs
dvdreamcast-cli validate "discs/movie DVDreamcast/disc.gdi"
```

`--audio` and `--subs` take track numbers that start at 1, as printed by `analyze` and shown in the window and the report.
Run `dvdreamcast-cli build --help` for all options.

## Troubleshooting

| Problem | What to do |
|---|---|
| "No usable ffmpeg was found" | Install a full ffmpeg build, or put it into an `ffmpeg` folder next to the program. The message lists what is missing. |
| "This disc image is copy protected" | This disc is not supported. |
| "The DVD image has changed since it was analysed" | Analyse the ISO again. |
| "Not enough free disk space" | Free space, or choose another output folder. |
| It does not fit | Leave out titles or tracks, choose GDI, or choose "Maximum quality" (several discs) or "Maximum content" (one disc, poorer picture). |
| "The video around ... needs too much data" | Choose a lower video bit rate. |
| The build stopped | Start it again. Finished parts are reused. Look at `build.log` in the working folder. |
| The picture is blocky although the disc is full | The film is long for one disc. Leave out titles or sound tracks, choose GDI, or use "Maximum quality" with more discs. |
| The image is large although the film is short | This is intended, see "How the space on a disc is used". |
| CD-R does not start | The console may not boot MIL-CDs. Try a GDI with a drive emulator or an emulator. |
| "This disc uses format ..." | The player and the disc data do not match. Build the disc again with the current program. |
| "PROJECT.DCM is damaged" | The disc or the file is bad. Check the image with `validate`, then burn or copy again. |
