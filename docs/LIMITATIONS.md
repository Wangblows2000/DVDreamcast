# Limitations

## Testing

- Nothing has been tested on a real Dreamcast console, drive emulator or burned CD-R.
- Emulator runs do not prove that a console is fast enough.

## Input

- Only DVD-Video ISO images. Copy-protected (CSS) discs are refused. The check reads samples of the video data.
- Only the first camera angle of a title is converted.
- DVD-ROM content (files for computers) is not carried over.

## Menus

The DVD menu program is not run on the console. The computer tries the menus in advance and stores a fixed map.

- The computer plays the part of a viewer with all regions allowed and parental control off. Its language is English.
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

- Video is converted to MPEG-1. By default at most 512x384 (4:3) or 512x288 (16:9), at most about 1800 kbit/s.
  Fine detail of the DVD is lost. A manual size can go up to 640x480. Whether a console can play that is not confirmed.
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
- The resume position is saved on Stop, on the exit combination, on lid open and on disc change. It is not saved when
  you switch the console off during playback.
- Saved positions are keyed to the source ISO, not to your choices. Two different builds of one ISO share a position.
- Up to 12 projects are remembered.

## Discs

- At most 99 discs in a set.
- A CDI needs a console that boots MIL-CDs.
- A chapter longer than one disc is cut inside the chapter.
