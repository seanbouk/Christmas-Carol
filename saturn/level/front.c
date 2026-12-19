/* The front end: the loading screen (the logo) and the title (the knocker), in VDP2's hi-res mode,
 * 640x448 interlaced, before the level's own display is set up. (704 wide needs the Saturn's other
 * clock, and the SMPC's clock change resets the sound chip: 640 runs on the game's own, so the title
 * has its wind.) Data: cd/FRONT.DAT and
 * gen/front.h (tools/front/build_front.py).
 *
 * The title is two layers. NBG0, in front: the door and its knocker, with a hole where the knocker's
 * brass is polished. NBG1, behind it: that polished brass, drawn by the CPU each frame as an environment
 * map. Each of its pixels looks up Scrooge's face (FACE_S) at a place set by the surface's slope there
 * (where its reflection lands, looking straight in), shifted as his head moves (more where the surface
 * is steep), with the door art's own gloss added over it. His head sways a little all the time: the
 * door stays still, and his reflection slides and warps over the dome.
 *
 * VDP2 VRAM (512 KiB): NBG0's cells from 0x00000, the title's in A0 and A1 only, its pattern names at
 * 0x50000 (B0; two pages, 2-word). On the hardware, cells in the bank the names are read from come out
 * with their 4-pixel halves jumbled (the logo's "presents", 2026-12-16), so the title's cells are merged
 * down to fit A0 and A1 (build_front.py), and the logo (more cells, no NBG1) reads its names from B1 at
 * 0x70000, its cells filling A0, A1 and B0. NBG1's pattern names at 0x60000 (B1, one page) and its cells from 0x64000 (a blank
 * one, then the mirror's). The level's own VDP2 setup comes after and writes all it uses; the colour
 * RAM is saved and put back. */
#include <yaul.h>

#include <string.h>

#include "audio.h"
#include "disc.h"
#include "front.h"
#include "front_data.h"               /* gen/front_data.h */

#define VRAM(o) ((volatile uint8_t *)(0x25E00000UL + (o)))
#define CRAM16 ((volatile uint16_t *)0x25F00000UL)
#define N0_CPD 0x00000
#define N0_PND 0x50000                /* the title's pattern names (B0, which holds no cells) */
#define LOGO_PND 0x70000              /* the logo's (B1: no NBG1 then; its cells in A0, A1 and B0) */
#define N1_PND 0x60000
#define N1_CPD 0x64000
#define SWAY_T0 600                   /* the sway starts this far in (vblanks): his face just about to come
                                       * forward, then pan right (before it, ten seconds of little movement) */
#define WIND_VOL 128                  /* the title's wind (Q8) */
#define REFL_PAL 256                  /* NBG1's colours: CRAM 256..511 (NBG0's: 0..255) */
#define LW_STAGE ((uint8_t *)0x20200000UL + 0x68000)   /* low work RAM above LEVEL.DAT (as the sound bank) */

static uint16_t _cram_save[2048];
static vdp2_vram_cycp_t _cycp_save;
static uint8_t *_dat;                 /* FRONT.DAT, read into low work RAM */

static void
_wait(uint32_t vblanks)
{
    while (vblanks--) { vdp2_sync(); vdp2_sync_wait(); }
}

/* a part of FRONT.DAT to the staging area (the logo, then the title over it: the logo's in VRAM by
 * then); _dat is set so the file's offsets still find their way */
static bool
_read(uint32_t off, uint32_t bytes)
{
    const cdfs_filelist_entry_t * const e = disc_find("FRONT.DAT", 9, FR_DAT_SIZE);
    if (e == NULL) return false;
    _dat = LW_STAGE - off;
    return disc_read(e->starting_fad + off / 2048, LW_STAGE, (bytes + 2047) / 2048 * 2048);
}

static void
_copy(uint32_t vram, uint32_t off, uint32_t bytes)
{
    volatile uint32_t * const d = (volatile uint32_t *)VRAM(vram);
    const uint32_t * const s = (const uint32_t *)(_dat + off);
    for (uint32_t i = 0; i < bytes / 4; i++) d[i] = s[i];
}

static void
_palette(uint32_t first, uint32_t off)
{
    const uint16_t * const s = (const uint16_t *)(_dat + off);
    for (uint32_t i = 0; i < 256; i++) CRAM16[first + i] = s[i];
}

/* the colour offset on every layer: 0 as painted, -255 black */
static void
_fade(int32_t v)
{
    const vdp2_scrn_coff_rgb_t c = { (int16_t)v, (int16_t)v, (int16_t)v };
    vdp2_scrn_coff_rgb_set(VDP2_SCRN_COFF_A, &c);
}

static void
_fade_to(int32_t from, int32_t to, uint32_t vblanks)
{
    for (uint32_t t = 1; t <= vblanks; t++) {
        _fade(from + ((to - from) * (int32_t)t) / (int32_t)vblanks);
        _wait(1);
    }
}

static void
_layers(bool nbg1)                    /* nbg1: the title (else the logo) */
{
    static const vdp2_scrn_cell_format_t f0 = {
        .scroll_screen = VDP2_SCRN_NBG0, .ccc = VDP2_SCRN_CCC_PALETTE_256, .char_size = VDP2_SCRN_CHAR_SIZE_1X1,
        .pnd_size = 2, .aux_mode = VDP2_SCRN_AUX_MODE_0, .plane_size = VDP2_SCRN_PLANE_SIZE_2X1,
        .cpd_base = VDP2_VRAM_ADDR(0, N0_CPD), .palette_base = VDP2_CRAM_ADDR(0)
    };
    const uint32_t pnd = nbg1 ? N0_PND : LOGO_PND;
    const vdp2_scrn_normal_map_t m0 = { .plane_a = VDP2_VRAM_ADDR(0, pnd), .plane_b = VDP2_VRAM_ADDR(0, pnd),
                                        .plane_c = VDP2_VRAM_ADDR(0, pnd), .plane_d = VDP2_VRAM_ADDR(0, pnd) };
    static const vdp2_scrn_cell_format_t f1 = {
        .scroll_screen = VDP2_SCRN_NBG1, .ccc = VDP2_SCRN_CCC_PALETTE_256, .char_size = VDP2_SCRN_CHAR_SIZE_1X1,
        .pnd_size = 2, .aux_mode = VDP2_SCRN_AUX_MODE_0, .plane_size = VDP2_SCRN_PLANE_SIZE_1X1,
        .cpd_base = VDP2_VRAM_ADDR(0, N1_CPD), .palette_base = VDP2_CRAM_ADDR(REFL_PAL)
    };
    static const vdp2_scrn_normal_map_t m1 = { .plane_a = VDP2_VRAM_ADDR(0, N1_PND), .plane_b = VDP2_VRAM_ADDR(0, N1_PND),
                                              .plane_c = VDP2_VRAM_ADDR(0, N1_PND), .plane_d = VDP2_VRAM_ADDR(0, N1_PND) };
    vdp2_scrn_cell_format_set(&f0, &m0);
    vdp2_scrn_priority_set(VDP2_SCRN_NBG0, 6);
    vdp2_scrn_scroll_x_set(VDP2_SCRN_NBG0, 0);
    vdp2_scrn_scroll_y_set(VDP2_SCRN_NBG0, 0);
    if (nbg1) {
        vdp2_scrn_cell_format_set(&f1, &m1);
        vdp2_scrn_priority_set(VDP2_SCRN_NBG1, 5);
    }
    /* VRAM access (hi-res: four slots a bank). The title: NBG0's cells in A0 and A1, its names in B0;
     * NBG1's names and cells in B1, with a slot left for the CPU (the mirror's redrawn each frame). The
     * logo: its cells in A0, A1 and B0, its names in B1. (No bank has both a layer's names and its
     * cells: see the top.) */
    vdp2_vram_cycp_t c;
    memset(&c, 0xFF, sizeof(c));
    c.pt[0].t0 = c.pt[0].t1 = c.pt[0].t2 = c.pt[0].t3 = VDP2_VRAM_CYCP_CHPNDR_NBG0;
    c.pt[1].t0 = c.pt[1].t1 = c.pt[1].t2 = c.pt[1].t3 = VDP2_VRAM_CYCP_CHPNDR_NBG0;
    if (nbg1) {
        c.pt[2].t0 = VDP2_VRAM_CYCP_PNDR_NBG0;
        c.pt[3].t0 = VDP2_VRAM_CYCP_PNDR_NBG1;
        c.pt[3].t1 = c.pt[3].t2 = VDP2_VRAM_CYCP_CHPNDR_NBG1;
        c.pt[3].t3 = VDP2_VRAM_CYCP_CPU_RW;
    } else {
        c.pt[2].t0 = c.pt[2].t1 = c.pt[2].t2 = c.pt[2].t3 = VDP2_VRAM_CYCP_CHPNDR_NBG0;
        c.pt[3].t0 = VDP2_VRAM_CYCP_PNDR_NBG0;
    }
    vdp2_vram_cycp_set(&c);
    vdp2_scrn_display_set(VDP2_SCRN_DISPTP_NBG0 | (nbg1 ? VDP2_SCRN_DISPTP_NBG1 : 0));
    vdp2_scrn_coff_set(VDP2_SCRN_NBG0, VDP2_SCRN_COFF_A);
    vdp2_scrn_coff_set(VDP2_SCRN_NBG1, VDP2_SCRN_COFF_A);
    vdp2_scrn_coff_set(VDP2_SCRN_BACK, VDP2_SCRN_COFF_A);
    vdp2_scrn_coff_set(VDP2_SCRN_SPRITE, VDP2_SCRN_COFF_A);
}

void
front_logo_begin(void)
{
    for (uint32_t i = 0; i < 2048; i++) _cram_save[i] = CRAM16[i];
    _cycp_save = *vdp2_vram_cycp_get();
    vdp2_sprite_priority_set(0, 0);           /* VDP1's frame buffer isn't ours yet: hidden */
    vdp2_sprite_priority_set(1, 0);
    _fade(-255);
    vdp2_tvmd_display_res_set(VDP2_TVMD_INTERLACE_DOUBLE, VDP2_TVMD_HORZ_HIRESO_A, VDP2_TVMD_VERT_224);
    vdp2_tvmd_display_set();          /* (640: the same clock as the game's 320, so no SMPC clock change, which would reset the sound chip) */
    if (_read(0, FR_LOGO_BYTES)) {
        _palette(0, FR_LOGO_PAL_OFF);
        _copy(LOGO_PND, FR_LOGO_PND_OFF, FR_LOGO_PND_SIZE);
        _copy(N0_CPD, FR_LOGO_CPD_OFF, (FR_LOGO_CPD_SIZE + 3) & ~3u);
        _layers(false);
    }
    _fade_to(-255, 0, 40);
}

void
front_logo_end(void)
{
    _wait(90);                                /* (the loading behind it has taken its own time too) */
    _fade_to(0, -255, 40);
}

/* ---------------------------------------------------------------- the title */
/* a sine, 1024 to the turn, Q14 (a parabola a half-turn long: smooth enough for a sway) */
static int32_t
_sn(uint32_t a)
{
    a &= 1023;
    const int32_t x = (int32_t)(a & 511);
    const int32_t y = (x * (512 - x)) / 4;
    return a < 512 ? y : -y;
}

/* the head's sway: slow breathing and a wander (about -1..1, Q8), from sines at unrelated rates */
static int32_t
_wave(uint32_t t, uint32_t a, uint32_t b, uint32_t c)
{
    return (_sn(t * a / 8) * 5 + _sn(t * b / 8 + 250) * 3 + _sn(t * c / 8 + 600) * 2) / 640;
}

static const uint8_t *_face;

/* the mirror, redrawn: for each of its pixels (cell by cell, as the VRAM holds them) its look-up in
 * the face, moved by the head (su, sv: Q8) and its zoom (Q7: leaning in), then lit */
static void
_mirror(int32_t su, int32_t sv, int32_t zoom)
{
    const uint8_t *t = _dat + FR_REFL_TAB_OFF;
    volatile uint32_t *d = (volatile uint32_t *)VRAM(N1_CPD + 64);
    const uint32_t n = FR_REFL_CW * FR_REFL_CH * 8;          /* rows of 8 pixels */
    for (uint32_t r = 0; r < n; r++) {
        uint32_t w[2] = { 0, 0 };
        for (uint32_t i = 0; i < 8; i++, t += 3) {
            const uint32_t sh = t[2] & 7;
            uint32_t p = 0;
            if (sh != 7) {
                const int32_t k = t[2] >> 3;
                const int32_t u = 128 + (((int32_t)(int8_t)t[0] * zoom) >> 7) + ((k * su) >> 8);
                const int32_t v = 128 + (((int32_t)(int8_t)t[1] * zoom) >> 7) + ((k * sv) >> 8);
                p = 32u + sh * 32u + _face[(((uint32_t)v & 255u) << 8) | ((uint32_t)u & 255u)];
            }
            w[i >> 2] |= p << (24 - 8 * (i & 3));
        }
        d[0] = w[0];
        d[1] = w[1];
        d += 2;
    }
}

/* PRESS START: its 16 colours, from the door's colour under it (0) to the text's (256) */
static void
_text(int32_t a)
{
    for (uint32_t i = 0; i < FR_TEXT_N; i++) {
        const int32_t f = (a * (int32_t)i) / (FR_TEXT_N - 1);
        uint16_t c = 0x8000;
        for (uint32_t k = 0; k < 3; k++) {
            const int32_t v = fr_text_rgb[1][k] + (((fr_text_rgb[0][k] - fr_text_rgb[1][k]) * f) >> 8);
            c |= (uint16_t)(((uint32_t)v >> 3) << (5 * k));
        }
        CRAM16[FR_TEXT0 + i] = c;
    }
}

void
front_title(void)
{
    smpc_peripheral_digital_t pad;
    if (!_read(FR_LOGO_BYTES, FR_DAT_SIZE - FR_LOGO_BYTES)) return;
    _palette(0, FR_DOOR_PAL_OFF);
    _palette(REFL_PAL, FR_REFL_PAL_S_OFF);
    _copy(N0_PND, FR_DOOR_PND_OFF, FR_DOOR_PND_SIZE);
    _copy(N0_CPD, FR_DOOR_CPD_OFF, (FR_DOOR_CPD_SIZE + 3) & ~3u);
    /* NBG1: a blank cell everywhere, the mirror's cells over its place (palette 16: CRAM 256) */
    {
        volatile uint32_t * const pn = (volatile uint32_t *)VRAM(N1_PND);
        const uint32_t pal = (uint32_t)(REFL_PAL * 2 / 32) << 16;
        for (uint32_t i = 0; i < 64 * 64; i++) pn[i] = pal | (N1_CPD >> 5);
        for (uint32_t cy = 0; cy < FR_REFL_CH; cy++)
            for (uint32_t cx = 0; cx < FR_REFL_CW; cx++)
                pn[(FR_REFL_Y / 8 + cy) * 64 + FR_REFL_X / 8 + cx] = pal | ((N1_CPD + 64 + (cy * FR_REFL_CW + cx) * 64) >> 5);
        volatile uint32_t * const z = (volatile uint32_t *)VRAM(N1_CPD);
        for (uint32_t i = 0; i < 16; i++) z[i] = 0;
    }
    _face = _dat + FR_FACE_S_OFF;
    _layers(true);
    _text(0);
    /* the flicker on START: Scrooge (0) and Marley (1) in turn, for so many vblanks each (twice as
     * fast as at first, 2026-12-16; the mirror takes ~2 vblanks a frame, so a phase is a frame or two) */
    static const uint8_t flick[][2] = { { 1, 2 }, { 0, 4 }, { 1, 3 }, { 0, 3 }, { 1, 5 }, { 0, 2 }, { 1, 70 } };
    int32_t started = -1, fl = 0, fl_t = 0, fade = -255;
    /* the colour RAM is written only in the vblank (just after _wait): written while the picture's
     * being drawn, the hardware shows white dots along the line it's on (2026-12-16, worst on START,
     * when the whole reflection palette went in) */
    int32_t text_a = 0, pal_m = -1;
    const uint32_t vb0 = audio_vblanks();
    uint32_t t = 0, n_frames = 0;
    for (;;) {
        const uint32_t dt = audio_vblanks() - vb0 - t;     /* vblanks since the last frame (the mirror takes ~2) */
        t += dt;
        n_frames++;
        /* the head: a slow sway (x), a slower bob (y), leaning in and out */
        const uint32_t ts = t + SWAY_T0;
        const int32_t sx = _wave(ts, 3, 7, 11), sy = (_wave(ts + 777, 2, 5, 9) * 2) / 3;
        const int32_t lean = 128 + (_sn(ts / 2) >> 10);             /* leaning in and back: +-12% */
        _mirror(sx * 2, sy * 2, lean);              /* (k 8..31: ~8 to 30 texels at the sway's widest) */
        if (fade < 0) { fade += 6 * (int32_t)dt; if (fade > 0) fade = 0; _fade(fade); }
        /* the wind, up over two seconds as the door comes up (it blows on till the door's slammed) */
        audio_wind(t >= 120 ? WIND_VOL : (WIND_VOL * (int32_t)t) / 120);
        smpc_peripheral_process();
        smpc_peripheral_digital_port(1, &pad);
        if (started < 0) {
            /* PRESS START: in and out, slowly */
            text_a = 128 + (_sn(t * 6) >> 7);
#ifdef TEST_NO_TEXT
            text_a = 0;                             /* test builds: no PRESS START (clean shots) */
#endif
#ifdef TEST_FRONT
            if (t >= TEST_FRONT) pad.pressed.raw |= PERIPHERAL_DIGITAL_START;   /* test builds: START by itself */
#endif
            if (fade == 0 && t > 60 && (pad.pressed.raw & PERIPHERAL_DIGITAL_START)) { started = 0; text_a = 0; }
        } else {
            /* Marley's face, in the knocker, in place of Scrooge's: flickering, then holding */
            if (fl_t-- <= 0 && fl < (int32_t)(sizeof(flick) / sizeof(flick[0]))) {
                const bool m = flick[fl][0] != 0;
                _face = _dat + (m ? FR_FACE_M_OFF : FR_FACE_S_OFF);
                pal_m = m;
                fl_t = flick[fl][1];
                fl++;
            }
            fl_t -= (int32_t)dt - 1;
            started += (int32_t)dt;
            if (fl >= (int32_t)(sizeof(flick) / sizeof(flick[0])) && fl_t <= 0) break;
        }
        _wait(1);
        _text(text_a);
        if (pal_m >= 0) { _palette(REFL_PAL, pal_m ? FR_REFL_PAL_M_OFF : FR_REFL_PAL_S_OFF); pal_m = -1; }
    }
    (void)n_frames;
    /* to black (then the door, opening and slamming behind him, in the dark: main.c) */
    for (int32_t f = 0; f >= -255; f -= 8) { _fade(f); _wait(1); }
    _fade(-255);
    _wait(2);
}

void
front_end(void)
{
    vdp2_scrn_display_set(VDP2_SCRN_DISPTP_NONE);
    vdp2_scrn_scroll_x_set(VDP2_SCRN_NBG0, 0);
    vdp2_scrn_scroll_y_set(VDP2_SCRN_NBG0, 0);
    vdp2_scrn_scroll_x_set(VDP2_SCRN_NBG1, 0);
    vdp2_scrn_scroll_y_set(VDP2_SCRN_NBG1, 0);
    vdp2_vram_cycp_set(&_cycp_save);
    for (uint32_t i = 0; i < 2048; i++) CRAM16[i] = _cram_save[i];
    vdp2_tvmd_display_res_set(VDP2_TVMD_INTERLACE_NONE, VDP2_TVMD_HORZ_NORMAL_A, VDP2_TVMD_VERT_224);
    vdp2_tvmd_display_set();
    vdp2_sprite_priority_set(0, 6);
    vdp2_sprite_priority_set(1, 7);
    _fade(-255);                              /* still black: the game fades itself up (front_fade_in) */
    vdp2_sync();
    vdp2_sync_wait();
}

/* the game's first frames: black and still while the door's going (true), then up from black over half
 * a second (the game moving again) */
bool
front_fade_in(void)
{
    static int32_t f = -255, hold = -1;
    if (f >= 0) return false;
    if (hold < 0) {
        hold = 0;
        vdp2_scrn_coff_set(VDP2_SCRN_NBG2, VDP2_SCRN_COFF_A);     /* the prompts and the HUD, faded too */
        vdp2_scrn_coff_set(VDP2_SCRN_NBG3, VDP2_SCRN_COFF_A);
    }
    if (audio_bark_busy() && hold < 300) { hold++; return true; }      /* (the door's still going) */
    f += 16;
    if (f >= 0) {
        f = 0;
        vdp2_scrn_coff_unset(VDP2_SCRN_NBG0);
        vdp2_scrn_coff_unset(VDP2_SCRN_NBG1);
        vdp2_scrn_coff_unset(VDP2_SCRN_NBG2);
        vdp2_scrn_coff_unset(VDP2_SCRN_NBG3);
        vdp2_scrn_coff_unset(VDP2_SCRN_BACK);
        vdp2_scrn_coff_unset(VDP2_SCRN_SPRITE);
    }
    _fade(f);
    return false;
}
