# The video decoder and its limits

`player/src/m1v.c` decodes MPEG-1 video in software. The hot parts (inverse transform, motion compensation, coefficient
reading) are SH-4 assembly made by `m1v_sh4.py` with the instruction scheduler `sh4sched.py`. `yuv.c` sends finished rows to
the PowerVR's YUV converter.

**No console was measured.** All times come from an emulator (Flycast) with an added timing model of the SH-4 caches, memory
and store queues. The model charges about 8 ms per 512x384 picture for sending it to the graphics chip. That is a pessimistic
guess; the last column leaves it out.

## Measurements (26 December 2026)

Hard scenes of a PAL animation film (`w`), two other scenes (`x`, `t`), two-pass encoded, 2 B pictures unless stated.
At 25 pictures per second there are 40 ms for one picture, at 29.97 there are 33 ms.

| Size | kbit/s | mean ms | 95 % ms | longest ms | mean without upload cost |
|---|---|---|---|---|---|
| 640x480 | 2884 | 44.2 | 59.2 | 67.6 | 32.5 |
| 576x432 | 2683 | 35.8 | 49.0 | 57.1 | 26.1 |
| 512x384 | 3356 | 32.9 | 40.3 | 47.3 | 25.1 |
| 512x384 | 2462 | 29.9 | 40.5 | 48.3 | 22.1 |
| 512x384, 1 B picture | 2494 | 29.3 | 38.5 | 45.4 | 22.0 |
| 512x384, no B pictures | 2598 | 29.1 | 40.1 | 45.6 | 21.5 |
| 512x384, scene `x` | 2448 | 30.5 | 44.8 | 47.4 | 23.0 |
| 512x384, scene `t` | 2433 | 24.9 | 43.4 | 45.3 | 17.3 |
| 448x336 | 2138 | 22.9 | 31.7 | 37.7 | 17.1 |
| 640x352 | 2466 | 33.0 | 46.2 | 53.7 | 24.2 |
| 512x288 | 2131 | 23.2 | 31.1 | 36.9 | 17.5 |

640x480 needs more time than there is. 512x384 leaves about a quarter of the time for sound, disc and subtitles, and single
long pictures are absorbed by the queue of six finished pictures. The table the converter uses, with the bitrate limits and
how they were derived, is in `dvdreamcast/media/limits.py`.

## Limits

Highest picture size and bitrate (kbit/s, average / peak) the converter uses, for every quality profile:

| Pictures per second | 4:3 | 16:9 |
|---|---|---|
| 23.976 | 512x384, 2300 / 2500 | 512x288, 3400 / 3600 |
| 25 | 512x384, 2200 / 2400 | 512x288, 3400 / 3600 |
| 29.97 | 448x336, 2200 / 2400 | 448x256, 3000 / 3500 |

The whole player needs more time per picture than the decoder alone, in one hard passage 28 % more. With higher limits
(512x384 at 25 with a peak of 3000, 512x288 at 29.97 with 3000 / 4000) it dropped pictures under the timing model. With
512x384 at 25 and 2200 / 2400 a hard passage of 10 seconds played without a late picture. The other rows are calculated and
were not run in the whole player.

A scene cannot use more bitrate than the encoder's finest setting needs: still pictures 0.4 to 1.3 Mbit/s, ordinary scenes
1.7 to 3.8 Mbit/s. So discs with simple pictures may stay less full than planned.

## Colours

The YUV converter uses BT.601 coefficients on full range data (measured in the emulator to within 0.9 of 255). The converter
program therefore encodes full range BT.601.

## Tests

`player/tests/dec_run.py` compares decoded pictures with ffmpeg's, `dec_fuzz.c` feeds damaged data, `dec_yuv.c` checks colours,
`dec_bench.c` measures time.
