/* DVDreamcast on-disc formats, version 1.0. THE CONTRACT between the PC compiler (dvdreamcast/build/) and the
 * Dreamcast player. All integers little endian, all structs naturally aligned, no pointers. Prose: docs/FORMAT.md.
 * Major version differs -> the player refuses the disc with a message. Minor may grow (fields only appended). */
#ifndef DCFMT_H
#define DCFMT_H
#include <stdint.h>

#define DCF_VER_MAJOR 1
#define DCF_VER_MINOR 0
#define DCF_SECTOR    2048
#define DCF_NONE      0xFFFFFFFFu

/* ---- disc files (ISO9660 root, upper case 8.3) ----
 * 1ST_READ.BIN  player        PROJECT.DCM  manifest        MENUS.DCI  menu bitmaps
 * Tnnn_pp.DCV   title nnn (001..), part pp (01..)          Mnnn.DCV   menu background nnn (001..)            */

/* ---- coordinates ----
 * "Picture space": the full source video frame maps to 640 x H, where H = 480 for 4:3 content and 360 for 16:9
 * content (square pixels, i.e. how the picture sits letterboxed on a 4:3 screen). Every subtitle, button and overlay
 * rectangle is in picture space of the stream it belongs to. The player maps picture space to the screen:
 * 4:3 TV: 16:9 content centred at y=60, 4:3 content full screen. 16:9 TV (user setting): 16:9 content stretched to
 * 640x480 (the TV un-squeezes it), 4:3 content pillarboxed at 480 px width. */
#define DCF_ASPECT_4_3   0
#define DCF_ASPECT_16_9  1

/* ======================= PROJECT.DCM (runtime manifest) ======================= */
#define DCM_MAGIC 0x4D435644u  /* "DVCM" */
typedef struct {               /* a table: count records at byte offset off from file start */
    uint32_t off, count;
} dcm_table;

typedef struct {
    uint32_t magic;
    uint16_t ver_major, ver_minor;
    uint32_t file_size;        /* whole manifest, bytes */
    uint32_t crc32;            /* zlib crc32 of the whole file with this field = 0 */
    uint32_t project_id;       /* same on all discs of a set; keys resume data */
    uint16_t disc_index;       /* 1-based */
    uint16_t disc_count;
    uint32_t title_str;        /* offsets into the string blob (NUL-terminated UTF-8, restricted to Latin-1) */
    uint32_t first_play;       /* node index */
    uint32_t root_node;        /* node for the Menu button when nothing better is known; DCF_NONE = built-in list */
    uint32_t flags;            /* DCMF_* */
    dcm_table titles;          /* dcm_title */
    dcm_table parts;           /* dcm_part */
    dcm_table chapters;        /* dcm_chapter */
    dcm_table audio;           /* dcm_track */
    dcm_table subs;            /* dcm_track */
    dcm_table menus;           /* dcm_menu */
    dcm_table buttons;         /* dcm_button */
    dcm_table nodes;           /* dcm_node */
    dcm_table targets;         /* uint32_t node indices, button targets of menu nodes */
    dcm_table images;          /* dcm_image */
    dcm_table strings;         /* count = bytes */
    uint32_t reserved[4];
} dcm_header;
#define DCMF_SOURCE_PAL  1     /* main content is 25 fps: prefer a 50 Hz display mode where the console/TV allows it */

typedef struct {
    uint32_t name_str;
    uint32_t duration_ms;
    uint32_t first_part, part_count;        /* a title may be cut into parts, on one or several discs */
    uint32_t first_chapter, chapter_count;
    uint32_t first_audio, audio_count;      /* order = stream order inside the .DCV */
    uint32_t first_sub, sub_count;
    uint8_t  aspect;                        /* DCF_ASPECT_* */
    uint8_t  kind;                          /* DCM_KIND_* */
    int8_t   def_audio;                     /* default stream index, -1 none */
    int8_t   def_sub;                       /* default stream index, -1 off */
    uint32_t reserved;
} dcm_title;
#define DCM_KIND_FEATURE 0
#define DCM_KIND_EXTRA   1
#define DCM_KIND_OTHER   2

typedef struct { uint32_t start_ms, end_ms; uint16_t disc, part_no; uint32_t reserved; } dcm_part; /* disc 1-based; file Tnnn_pp.DCV */
typedef struct { uint32_t start_ms, name_str; } dcm_chapter;       /* title time; first is 0 */
typedef struct {
    char     lang[4];                       /* ISO 639-1/2, "" unknown, NUL padded */
    uint32_t name_str;                      /* "English", "Director's commentary"... */
    uint8_t  channels;                      /* audio: 1 or 2 in the output. subs: 0 */
    uint8_t  src_channels;
    uint8_t  flags;                         /* DCM_TRK_* */
    uint8_t  dvd_stream;                    /* logical DVD stream number (menu SetSTN numbering), 0xFF none */
} dcm_track;
#define DCM_TRK_COMMENTARY 1
#define DCM_TRK_FORCED     2                /* sub track has events flagged forced */

typedef struct {
    uint32_t stream;                        /* nnn of Mnnn.DCV, DCF_NONE = black */
    uint32_t first_button, button_count;
    uint32_t overlay;                       /* image drawn over the background outside buttons, or DCF_NONE */
    uint32_t hold_ms;                       /* 0: stream loops from loop_ms / last frame holds forever; else time after
                                               the menu starts at which the node's `next` is taken (still time/timeout) */
    uint32_t loop_ms;                       /* loop start position */
    uint32_t button_start_ms;               /* buttons become active/visible at this stream time */
    uint8_t  aspect, flags, reserved[2];    /* flags DCM_MENU_* */
    uint32_t name_str;                      /* "Root menu", ... */
} dcm_menu;
#define DCM_MENU_LOOP      1                /* at the end of the stream restart at loop_ms */
#define DCM_MENU_END_NEXT  2                /* at the end of the stream (when not held) take the node's `next` */
/* neither flag: freeze on the last frame, buttons stay active */

typedef struct {
    int16_t  x, y, w, h;                    /* picture space */
    uint8_t  up, down, left, right;         /* 0-based button index in this menu; own index = no move */
    uint8_t  flags, reserved[3];            /* DCM_BTN_* */
    uint32_t img_normal, img_select, img_action;  /* images or DCF_NONE; drawn at their own x,y */
} dcm_button;
#define DCM_BTN_AUTO 1                      /* activates as soon as it is selected by navigation */

/* Navigation graph: the DVD's VM behaviour, already evaluated on the PC. A node = "go here". */
typedef struct {
    uint8_t  type;                          /* DCM_NODE_* */
    int8_t   set_audio;                     /* applied on entry: -1 keep, else DVD logical audio stream (match dvd_stream) */
    int8_t   set_sub;                       /* -1 keep, -2 off, else DVD logical sub stream (match dvd_stream) */
    uint8_t  reserved;
    uint32_t a;                             /* MENU: menu index. PLAY: title index */
    uint32_t b;                             /* MENU: 0-based button to select first (0xFFFFFFFE: keep last). PLAY: 0-based chapter */
    uint32_t c;                             /* PLAY: end chapter, exclusive; DCF_NONE = to the end of the title */
    uint32_t next;                          /* node after playback end / menu timeout; DCF_NONE = root_node/title list */
    uint32_t menu;                          /* node for the Menu button while here; DCF_NONE = header root_node */
    uint32_t first_target;                  /* MENU: index into targets, one node per button of the menu */
} dcm_node;
#define DCM_NODE_STOP    0                  /* stop: show the player's own title list */
#define DCM_NODE_MENU    1
#define DCM_NODE_PLAY    2
#define DCM_NODE_RESUME  3                  /* back to the interrupted title position; if none, take next */

typedef struct {                            /* a 4 bpp bitmap; payload in MENUS.DCI (menus) */
    uint32_t off, size;                     /* byte range in MENUS.DCI holding a dci_bitmap */
    int16_t  x, y, w, h;
} dcm_image;

/* ---- bitmap payload, used by MENUS.DCI and by subtitle events ----
 * 16-entry ARGB4444 palette, then RLE of 4-bit indices, row by row from the top; a run never crosses a row end.
 * Byte codes: 0x00           rest of the row is index 0
 *             0x10..0x7F     (n << 4) | i, n 1..7: run of n pixels of index i
 *             0x80..0xFF     0x80 | m (m 0..127), then a second byte i (0..15): run of m + 8 pixels of index i
 * A row ends when w pixels are produced (no end code then) or with 0x00.
 * w <= 640, h <= 480. Index 0 is always fully transparent. */
typedef struct { uint16_t w, h; uint16_t palette[16]; /* uint8_t rle[] */ } dci_bitmap;

/* ======================= .DCV (video + all audio + all subtitles, interleaved) =======================
 * sector 0: dcv_header (2048 bytes incl. padding), then the chunk index, zero padded to a sector, then the chunks.
 * One chunk = one or more whole closed GOPs (starts with an I picture), 0.25..1.2 s, sector aligned, contiguous
 * on disc. A chunk is self-contained: decoding, any audio track and any subtitle can start at any chunk. */
#define DCV_MAGIC 0x31564344u  /* "DCV1" */
#define DCV_CHUNK_MAGIC 0x4B484344u /* "DCHK" */
#define DCV_MAX_AUDIO 8
#define DCV_MAX_SUBS  32
#define DCV_MAX_CHUNK (1024 * 1024)
#define DCV_MAX_FRAMES 64      /* pictures per chunk */
typedef struct {
    uint32_t magic;
    uint16_t ver_major, ver_minor;
    uint32_t project_id;       /* 0: not checked (the number of the set is only known when all streams are done) */
    uint16_t width, height;                 /* coded size, multiples of 16, width <= 640, height <= 480 */
    uint32_t fps_num, fps_den;              /* constant frame rate */
    uint32_t frame_count, chunk_count;
    uint32_t index_sector;                  /* always 1 */
    uint32_t data_sector;                   /* first chunk */
    uint32_t total_sectors;
    uint32_t start_ms;                      /* title time of frame 0 (parts) */
    uint32_t max_chunk_sectors;
    uint8_t  aspect, audio_count, sub_count, flags;
    uint32_t audio_rate;                    /* same for all tracks: 44100, 32000 or 22050; 0 = no audio */
    uint8_t  audio_channels[DCV_MAX_AUDIO];
} dcv_header;

typedef struct { uint32_t sector; uint32_t first_frame; } dcv_index;  /* sector relative to file start; + 1 sentinel record
                                                                          {total_sectors, frame_count} (chunk_count + 1 records) */
typedef struct { uint32_t off, size; } dcv_range;                      /* bytes from chunk start; off multiple of 32; size 0 = none */

typedef struct {
    uint32_t magic;
    uint32_t sectors;                       /* chunk length */
    uint32_t first_frame, frames;
    dcv_range video;                        /* MPEG-1 video elementary stream, decode order */
    dcv_range pictures;                     /* dcv_picture[frames], decode order */
    dcv_range audio[DCV_MAX_AUDIO];         /* see below */
    dcv_range subs[DCV_MAX_SUBS];           /* see below */
} dcv_chunk;

typedef struct { uint32_t off_type; uint16_t display; uint16_t reserved; } dcv_picture;
/* off_type: bits 0..27 offset of the picture start code (or of a sequence/GOP header before it) from video.off,
 * bits 28..31 type 1=I 2=P 3=B. display: display position within the chunk (0..frames-1). */

/* Audio payload: dcv_audio, then blocks x dcv_audio_block. IMA ADPCM in blocks that carry their own state:
 *   mono:   int16 pred; uint8 index; uint8 0;                 then 508 bytes  -> 1 + 1016 = 1017 samples (512 B)
 *   stereo: the 4-byte header for L, then R;                  then 1016 bytes -> 1017 samples (1024 B), data in groups
 *           of 4 bytes L, 4 bytes R (Microsoft IMA WAV layout, low nibble first). Sample 0 = pred. */
#define DCV_AUDIO_BLOCK_SAMPLES 1017
typedef struct { uint32_t first_sample; uint32_t blocks; uint32_t reserved[6]; } dcv_audio;  /* 32 bytes */
/* first_sample: stream sample index (sample 0 = frame 0 of this file) of the first block. Block k of a track starts at
 * sample k * 1017. A block belongs to the chunk in which its first sample is presented. */

/* Subtitle payload: dcv_subs, then the bitmaps. Lists every event visible at any time inside the chunk's time span, so
 * an event that spans chunks is repeated in each of them (same id). */
typedef struct { uint32_t count; uint32_t reserved[3]; /* dcv_sub_event[count] */ } dcv_subs;
typedef struct {
    uint32_t id;                            /* unique per track: the player keeps a texture while the id is unchanged */
    uint32_t start_ms, end_ms;              /* title time (header.start_ms already added) */
    int16_t  x, y, w, h;                    /* picture space */
    uint32_t flags;                         /* DCV_SUB_FORCED: shown even when subtitles are off (if the track matches) */
    uint32_t off, size;                     /* dci_bitmap, bytes from chunk start */
} dcv_sub_event;
#define DCV_SUB_FORCED 1
#endif
