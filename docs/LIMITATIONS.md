# Limitations

## Testing

- On a real Dreamcast, CDI discs work (reported by a user). GDI discs of version 1.0.0 did not start there; version 1.0.1 changes the
  layout to what a console needs, which has not been confirmed on a console yet.
- Emulator runs do not prove that a console is fast enough, or that its drive reads fast enough.

## Input

- Only DVD-Video ISO images. Copy-protected (CSS) discs are refused. The check reads samples of the video data.
- Only the first camera angle of a title is converted.
- DVD-ROM content (files for computers) is not carried over.

## Menus

The DVD menu program is not run on the console. The computer tries the menus in advance and stores a fixed map.

- The computer plays the part of a viewer with all regions allowed and parental control off. Its language is English.
  If a DVD has menus in several languages, only the English ones are converted, or the first language if there are none in
  English. The program tells you which ones are left out.
- Random choices (shuffle, games) always give the same result.
- DVD menu timers become a fixed waiting time per menu. Counters count playing time only.
- Very complex menus may be cut down: there is a limit on stored states. Rare paths may then lead to the root menu.
- A button that leads to something you left out returns to the menu.
- A jump into the middle of a chapter starts at the chapter before. A stop in the middle of a chapter runs to its end.
- Track changes made by the disc in the middle of a title are ignored. Your choice stays.
- A menu plays only its first audio track.
- Menus are redrawn by the player. Colours and timing may differ a little.

The report lists the approximations that apply to your disc.

## Picture

- Video is converted to MPEG-1 with fewer pixels than the DVD. Fine detail is lost. The largest sizes and average bit rates:

  | Pictures per second | 4:3 | 16:9 |
  |---|---|---|
  | 24 (NTSC film) | 512x384, 2300 kbit/s | 512x288, 3400 kbit/s |
  | 25 (PAL) | 512x384, 2200 kbit/s | 512x288, 3400 kbit/s |
  | 30 (NTSC video) | 448x336, 2200 kbit/s | 448x256, 3000 kbit/s |

  These limits come from an emulator with a timing model, not from a console. Several sound tracks lower them a little.
  A size or bit rate that you set yourself is reduced to them.
- The bit rate is raised until the disc is full or this limit is reached. A short film therefore cannot use the whole disc
  for its picture; the rest of the disc is filler.
- Interlaced material is deinterlaced on the computer.

## Sound and subtitles

- Sound is mono or stereo IMA ADPCM at 44.1, 32 or 22.05 kHz. Surround sound is mixed down to stereo.
- At most 8 audio tracks and 32 subtitle tracks per title.
- Subtitles are pictures with at most 16 colours.
- Subtitles are off at the start unless a menu choice turns them on. Forced subtitles in the language of the sound
  are still shown.
- Names on the console use Latin-1 letters only. Other letters are replaced.

## Player

- The player texts are in English only.
- No slow motion and no frame stepping.
- Fast forward and rewind show single pictures without sound.
- The resume position is saved on Stop, on a pause of 2 seconds, on the way to the disc menu, at the end of a title, on the
  exit combination, on lid open and on disc change. It is not saved when you switch the console off during playback.
- In the 50 Hz mode the picture has a border on all sides, because the console draws 480 of the 576 lines of a PAL screen.
  Proportions are right. At 60 Hz on a TV the picture is about 9 % too narrow, as with other Dreamcast programs.
- Saved positions belong to one build. A build with other choices starts without them.
- Up to 12 projects are remembered.

## Discs

- At most 9 discs in a set. Only the profile "Maximum quality" makes sets; the others always make one disc.
- A CDI needs a console that boots MIL-CDs.
- A chapter longer than one disc is cut inside the chapter.
