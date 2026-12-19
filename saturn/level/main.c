/*
 * The whole route, first person: front door, hall, stairs, Scrooge's rooms (plan step 3).
 *
 * Per frame, on both CPUs (each face belongs to one: build_level.py's level_face_cpu); the bounce
 * light comes back in step 5:
 *   1. camera: the scripted route, or the D-pad (kept on the walk mesh)
 *   2. the walk polygon you stand in gives the faces you can possibly see (PVS)
 *   3. transform the vertices of PVS faces that face you and touch the view (grid-incremental)
 *   4. cull quads, light their vertices (candle, shadowed from the floor's 0.5 m grid, + ambient)
 *   5. VDP1 commands straight into their slots, depth order by jump links
 *
 * Controls: D-pad walk / turn, L/R strafe, hold C to raise the candle. START: back to the route.
 */
#include <yaul.h>

#include <stdio.h>
#include <string.h>

#include "level_data.h"
#include "arm_mesh.h"            /* tools/level/arm_model.py: arm, hand and chamberstick */
#include "prompts.h"             /* tools/level/prompts.py: interactions and their prompt panels */
#include "flames.h"              /* tools/level/flames.py: the animated flame sprite */
#include "sound.h"               /* tools/audio/build_sound.py: the sound bank */
#include "audio.h"
#include "front.h"
#include "disc.h"
/* the logo and title first (front.c), except in test builds (bench.sh, sndrec.sh) unless TEST_FRONT */
#if !defined(NO_FRONT) && (!defined(BENCH_TAG) || defined(TEST_FRONT))
#define FRONT 1
#endif
#ifdef NO_HUD
#define dbgio_printf(...) ((void)0)          /* test builds: shots without the HUD */
#endif
/* the one-line HUD (fps, quads, times, walk polygon, state): test builds only, or -DSHOW_HUD */
#if !defined(SHOW_HUD) && (defined(BENCH_TAG) || defined(SURVEY) || defined(FX_DEBUG) || defined(BOUNCE_DEBUG))
#define SHOW_HUD 1
#endif
#include "lighting.h"
/* the scripted walk through the house (tools/level/walkmesh.py's route) when nobody touches the pad,
 * and START back to it: survey and bench builds (which time the route), or -DAUTO_WALK. The game
 * itself starts where the route does, just inside the front door, and leaves the rest to you. */
#if !defined(AUTO_WALK) && !defined(NO_AUTO_WALK) && (defined(SURVEY) || defined(BENCH_TAG))
#define AUTO_WALK 1
#endif

/* bulk data from the disc (cd/LEVEL.DAT), loaded into low work RAM at boot */
static const uint16_t *level_tex;
static const uint32_t *level_cl_vis;

static bool
_load_level_dat(void)
{
    const cdfs_filelist_entry_t *e = disc_find("LEVEL.DAT", 9, LEVEL_DAT_SIZE);
    if (e == NULL || e->size > LWRAM_SIZE) return false;
    {
        const uint32_t sectors = (e->size + CDFS_SECTOR_SIZE - 1) / CDFS_SECTOR_SIZE;
        if (!disc_read(e->starting_fad, (void *)LWRAM(0), sectors * CDFS_SECTOR_SIZE)) return false;
        level_tex = (const uint16_t *)LWRAM(LEVEL_DAT_TEX_OFF);
        level_cl_vis = (const uint32_t *)LWRAM(LEVEL_DAT_CLVIS_OFF);
        return true;
    }
    return false;
}

#define SCREEN_W 320
#define SCREEN_H 224
#define FOCAL 197                  /* pixels: ~78 degree horizontal FOV */
#define NEAR_Z 154                 /* 0.15 m, Q10 */
#define COORD_LIMIT 1000           /* VDP1 vertex coordinates are 11-bit signed */
#define EYE_H 1638                 /* eye above the floor, 1.6 m */
#define CANDLE_H_LO 1382           /* flame above the floor: 1.35 m held low, 1.65 m raised */
#define CANDLE_H_HI 1690
#define PITCH_MANUAL (-23)         /* -8 degrees in 1/1024 turns */

#define NV LEVEL_NUM_VERTS
#define NQ LEVEL_NUM_QUADS
#define NF LEVEL_NUM_FACES

#define MAXQ_DRAW 880              /* VDP1 commands per frame at most (quads and pieces of split quads) */
#define SPLIT_PX 300               /* a quad wider or taller than this on screen is drawn in pieces */
#define PIECE_PX 160               /* ... of about this size */
#define SPLIT_BANDS 6              /* ... bands of texture rows */
#define SPLIT_FLAT 4               /* ... untextured quads: 4 x 4 */
#define SPLIT_MAX 8
#define ORDER_SYSTEM_CLIP 0
#define ORDER_LOCAL 1
#define ORDER_FIRST_QUAD 2
#define FX_MAX 48                  /* depth-sorted sprites a frame: the grate, its flames, reflections, the ghost */
#define CMDT_COUNT (MAXQ_DRAW + 3 + ARM_NQ + 3 + FX_MAX)
/* exactly the textures (32-byte rounded): VDP1 VRAM is 512 KiB for commands, textures, gouraud and CLUTs */
#define LEVEL_TEX_AREA ((LEVEL_TEX_TOTAL + 31) & ~31)

#define NBUCKETS 256
#define TRIM_STEP (4 << BUCKET_SHIFT)   /* one depth bucket, in z sums */
#define BUCKET_SHIFT 6             /* Q10 z >> 6 -> 1/16 m buckets, 16 m deep */

#define ARM_FLAME_R_LO 150            /* flame right of the eye (Q10): the chamberstick and hand in view */
#define ARM_FLAME_R_HI 200
#define ARM_FLAME_F_LO 560            /* ... and ahead: held low, far enough out that the pan shows */
#define ARM_FLAME_F_HI 512
#define RAISE_RATE 17
#define CANDLE_PUSH 205            /* B: 0.20 m forward */
#define CANDLE_PUSH_LEFT 61        /* ... and 6 cm left */
#define CANDLE_OUT 225             /* Z: 0.22 m further right, just past the edge of the view */
#define WAVE_SEG 43                /* Y: ~0.7 s per stroke */
#define ARM_PITCH_SIN (-9121)      /* the arm is posed in view as if pitched -8 degrees, Q16 */
#define ARM_PITCH_COS 64898
#ifndef CANDLE_I8
#define CANDLE_I8 480              /* the candle's brightness (a dip: dimmer than the fire) */
#endif
#ifndef CANDLE_RGB
#define CANDLE_RGB 256, 196, 128   /* its colour, Q8: a warm white, against the fire's orange */
#endif
#ifndef EXPOSURE_KNEE
#define EXPOSURE_KNEE 2600         /* light -> screen: 31 L / (L + knee); lower = brighter mid-tones */
#endif
static const uint32_t _candle_col[3] = { CANDLE_RGB };
static const uint32_t _ambient[3] = { 102, 123, 184 };    /* faint night blue, Q12 */

/* ---------------------------------------------------------------- state */
typedef struct {                   /* one 16-byte cache line per vertex */
    int32_t z;                     /* view depth, Q10; < NEAR_Z: behind the near plane */
    union {
        struct { int16_t sx, sy; };
        uint32_t sxy;
    };
    uint8_t scale[3];              /* light scale 0..31, valid when lit == frame tag */
    uint8_t vpk;                   /* candle samples: 4 corners low (bits 0-3), raised (4-7) */
    uint16_t lit;                  /* frame tag: scale[] is fresh */
    uint16_t vtag;                 /* candle grid cell tag: vpk is valid */
} vtx_t;
_Static_assert(sizeof(vtx_t) == 16, "vtx_t should be one cache line");

static vtx_t _v[NV] __aligned(16);
static uint8_t _face_front[NF];
static int16_t _face_c[NF][3];     /* face bounds: centre, half extents (Q10) */
static int16_t _face_h[NF][3];
static int32_t _face_nd[NF];       /* this frame: distance of the flame in front of the face, Q10 */
static int32_t _face_gnd[NF];      /* ... and of the ghost's light */

/* The sitting-room fire: a second light, warm and flickering, wherever the sitting-room is in
 * view (unshadowed, but only out through the fire opening). Embers until it's lit (X: Light). */
#define FIRE_X LEVEL_FIRE_X        /* the grate, game Q10: x, y up, z (tools/level/build_level.py) */
#define FIRE_Y LEVEL_FIRE_Y
#define FIRE_Z LEVEL_FIRE_Z
#define FIRE_OPEN_X 7501           /* the breast's face (BX): the light leaves the opening only */
#define FIRE_BACK_X 7962           /* ... or lights the firebox itself (within FIRE_HALF of its middle) */
#define FIRE_HALF 470
#define FIRE_REACH 5632           /* 5.5 m: further than this it's not lit by the fire */
#define FIRE_I8_LIT 620
#define FIRE_I8_EMBERS 110
#define ROOM_SITTING 6             /* tools/level/walkmesh.py ROOMS */
#define FL_CB 0x110                /* VDP2 CRAM (colour banks): the fire's flames, and dim (reflections) */
#define FL_CB_DIM 0x120
#define FL_CB_CANDLE 0x130         /* the candle's flame, and dim */
#define FL_CB_CANDLE_DIM 0x140
#define FL_CB_GRATE 0x150          /* the grate and the coal: blended cold..lit each frame */
#define FL_CB_COAL 0x160
#define FL_CB_GHOST 0x170          /* Marley: a livid blue */
#define FL_CB_ORB 0x180            /* the bell's orb */
#define FL_CB_PHANTOM 0x190        /* the phantoms outside the window */
#define FL_CB_WOMAN 0x1A0          /* ... the living woman below, by the gas lamp over her */
static bool _fire_on;              /* the fire lit and the sitting-room in view: its light this frame */
#ifdef TEST_CANDLE_OUT
static bool _candle_out = true;    /* test builds */
#else
static bool _candle_out;           /* snuffed (relit from the fire) */
#endif

/* Marley's ghost (Observe, from the chair): he comes in through the heavy door, crosses the lobby,
 * passes into the sitting-room (the fire leaps up) and sits across the fire. A sprite in the scene,
 * half-transparent (VDP1 half-transparency through his own palette), its highlights drawn again over
 * it opaque, and a blue light. (He was meshed once: the dither, its phase flipped each frame.) */
static int32_t _ghost_t = -1;      /* vblanks since he came, or -1 */
static bool _ghost_on;             /* his light this frame */
static int32_t _gpos[3];           /* his light: his chest, game Q10 */
static int32_t _ghost_i8;
static const uint32_t _ghost_col[3] = { 64, 118, 256 };
static int32_t _leap;              /* vblanks left of the fire's leap */
/* after he sits: he points at the window; when you've looked away he's by it, pointing out, and the
 * air outside is full of phantoms; when you've seen him there and looked away again he's gone (the
 * fire lights itself) */
enum { MP_NONE, MP_ARRIVE, MP_GONE };
static bool _marley_points;        /* he's pointing: you may stand (to your right only) */
static int32_t _mphase = MP_NONE;
static int32_t _proc_t = -1;       /* vblanks since the phantoms began, or -1 */
static uint8_t _hide_glass;        /* the window panes not drawn (the phantoms are beyond them) */
static void _marley_load(bool in);
#define MARLEY_OFF(o) ((int32_t)(o) + LEVEL_SWAP_VRAM - LEVEL_TEX_AREA)   /* Marley's, as an fl_tex offset */
static uint32_t _n_fx;             /* depth-sorted flame sprites this frame */
static int32_t _fx_bias;           /* (Q10) sort the next _fx_quad this much nearer than its middle */
static int32_t _bell_swing;        /* the bell's angle (1024ths of a turn): it rings when he's called */
static int32_t _flean_x, _flean_y;  /* the candle flame's lean (view space, Q10), for its reflections */
static int32_t _fire_i8 = FIRE_I8_EMBERS;
static uint32_t _fire_col[3] = { 256, 60, 12 };
static uint8_t _scale_lut[2048];
static uint8_t _g_lut[32][32];     /* [mean texel][light scale] -> gouraud value */
static uint8_t _qcol2[NQ * 3];
static uint16_t _frame_tag = 1;

static uint16_t _qnext[MAXQ_DRAW];          /* by command slot: both CPUs, each in its own half */
static uint32_t _n_drawn;
#define MAXQ_HALF (MAXQ_DRAW / 2)          /* command slots per CPU: master [0, half), slave [half, 2 half) */

/* What each CPU keeps while it builds its share of the frame (the slave's is only ever touched by
 * the slave, except its bucket heads, which the master reads uncached when it chains the list). */
typedef struct {
    uint32_t cpu, base, end;               /* this CPU's command slots [base, end) */
    uint16_t bucket_head[NBUCKETS];
    uint16_t vq[MAXQ_HALF];
    uint16_t need[NV];
    uint32_t n_need;
    uint32_t n_split, n_splitnear, n_pieces;
    int32_t gx[SPLIT_MAX + 1][SPLIT_MAX + 1], gy[SPLIT_MAX + 1][SPLIT_MAX + 1], gz[SPLIT_MAX + 1][SPLIT_MAX + 1];
    int16_t px[SPLIT_MAX + 1][SPLIT_MAX + 1], py[SPLIT_MAX + 1][SPLIT_MAX + 1];
    uint8_t gs[SPLIT_MAX + 1][SPLIT_MAX + 1][3];
} ctx_t;
static ctx_t _ctx[2] __aligned(16);

/* master <-> slave, uncached: the frame the slave is to build, the one it last finished, and where
 * its commands end */
#define SH_PING 0xFFFFFFFFu
static volatile uint32_t _sh_job __uncached;
static volatile uint32_t _sh_done __uncached;
static volatile uint32_t _sh_end __uncached;
static uint32_t _sh_seq;
static int32_t _planes[5][8];              /* this frame's view frustum, world space (set by the master) */
static vdp1_gouraud_table_t _gouraud[MAXQ_DRAW + 32] __aligned(16);
static uint32_t _gouraud_half;
static uint32_t _grda0;
static uint32_t _tex_srca0;        /* cmd_srca of the texture area */
static uint32_t _clut_colr0;        /* cmd_colr of the first palette (VRAM address / 8) */
static uint32_t _w_tex_ctrl, _w_tex_pmod, _w_poly_ctrl, _w_poly_pmod, _w_lut_pmod, _w_lutc_pmod;

/* a textured quad's draw mode and colour word: 15-bit texels, or 4-bit through its material's
 * palette (16 colours of 16 bytes x 2 = 32 bytes: 4 units of 8 bytes); bit 7 of the palette: a
 * sprite, its index 0 clear */
static inline uint32_t
_tex_mode_word(uint32_t q)
{
    const uint32_t pal = level_quad_pal[q];
    if (pal == 0xFF) return (_w_tex_pmod << 16) | 0x8000u;
    return ((pal & 0x80 ? _w_lutc_pmod : _w_lut_pmod) << 16) | (_clut_colr0 + (pal & 0x7F) * 4);
}
static uint16_t _link0;

static vdp1_cmdt_list_t *_cmdt_list;
static vdp1_vram_partitions_t _vram;
static smpc_peripheral_digital_t _digital;
static volatile uint32_t _vblanks;
static volatile uint32_t _vb_total;
static bool _double;
static uint32_t _t_xform, _t_build, _t_emit, _t_wait, _t_vwait;
static uint32_t _t_swait;                 /* the master waiting for the slave to finish its share */

/* Bounce light (src/lighting, baked by blender_level.py bounce): patches on the big faces receive,
 * clusters of them send. The slave runs it in the time it has left after drawing its share: the
 * candle's direct light into the patches, then the clusters, then a gather, in small steps, until
 * the next frame's job arrives. Both CPUs read the patches' bounce when they light a vertex. */
static int16_t _bp_direct[LEVEL_NUM_BP * 3];
static int16_t _bp_indirect[LEVEL_NUM_BP * 3] __aligned(16);
static int16_t _bc_out[LEVEL_NUM_BC * 3];
static int32_t _bc_acc[LEVEL_NUM_BC * 3];
static uint8_t _bp_vpk[LEVEL_NUM_BP * 4];  /* the slave's cache of each light sample's candle visibility */
static uint16_t _bp_vtag[LEVEL_NUM_BP * 4];
static lt_system _lt;
static volatile uint32_t _sh_sweeps __uncached;
/* The arm's bounce: an "ambient cube", the bounce arriving from +x, -x, +y, -y, +z, -z (Q12), from the
 * patches around you in the rooms you can see, gathered an eighth of the patches a frame (master). */
#ifndef PROBE_SLICES
#define PROBE_SLICES 8                     /* patches gathered over this many frames, in a rolling sum */
#endif
#ifndef PROBE_EASE
#define PROBE_EASE 2                       /* the arm moves 1/4 of the way to the probe each frame */
#endif
static int32_t _probe[6][3], _probe_part[PROBE_SLICES][6][3];
#define PROBE_RANGE (6 * 64)               /* 6 m, in Q6 */
static uint32_t _sweeps_per_s;
#ifndef BOUNCE_GAIN
#define BOUNCE_GAIN 2048                   /* bounce added to a vertex, Q8: 8x, an artistic lift (physically it sits under the night ambient on dark paint) */
#endif

/* camera */
static int32_t _cam_x, _cam_y, _cam_z;   /* eye, Q10 */
static int32_t _floor_y;
static int32_t _yaw, _pitch;             /* 1/1024 turns */
static int32_t _m[3][3];                 /* view rows, Q16 */
static int32_t _ps16 = -9121, _pc16 = 64898;   /* pitch sin/cos, Q16 */
static uint32_t _wp;                     /* walk polygon you're in */
static bool _manual;
static bool _seated;                     /* in Scrooge's chair (interactions) */
static int32_t _seat_yaw;                /* facing the fire from the chair */
static int32_t _stand_side;              /* turned this way (-1 left, +1 right) to stand */
static bool _marley_called;              /* Observe: the portrait (the ghost's cue, for later) */
#define SEAT_YAW_MAX 213                 /* seated: turn up to 75 degrees either way */
#define SEAT_STAND_YAW 114               /* ... past 40 degrees: stand up, on that side */
#define SEAT_PITCH_LO (-90)              /* ... look down to -32 degrees, up to +28 */
#define SEAT_PITCH_HI 80
#ifdef TEST_FIRE_LIT
static bool _fire_lit = true;            /* test builds */
#else
static bool _fire_lit;
#endif
static uint32_t _route_f;                /* route frame, Q4 (30 fps frames) */

static int32_t _candle[3];
static int32_t _candle_i8 = CANDLE_I8;
static int32_t _raise, _rs;
static int32_t _rs_vis;                  /* flame height between the low and raised shadow layers, Q8 */
static int32_t _toff[3];                 /* candle offset from B, Z, X (right, up, forward), Q10 */
static uint32_t _wave_t;                 /* vblanks X has been held */

/* candle visibility: the 4 grid samples around the flame on this walk level, both heights,
 * decoded into bitsets when the flame enters a new cell */
static uint32_t _cbits[8][LEVEL_CL_CHUNKS];
static uint32_t _vis_w[2][4];
static uint16_t _vis_sum[2][16];
static uint32_t _vis_layers;
static uint16_t _ctag = 1;               /* changes whenever the 4 samples change */
static int32_t _ccell = -1;
static const uint32_t _bit[32] = {
    1u << 0, 1u << 1, 1u << 2, 1u << 3, 1u << 4, 1u << 5, 1u << 6, 1u << 7, 1u << 8, 1u << 9,
    1u << 10, 1u << 11, 1u << 12, 1u << 13, 1u << 14, 1u << 15, 1u << 16, 1u << 17, 1u << 18,
    1u << 19, 1u << 20, 1u << 21, 1u << 22, 1u << 23, 1u << 24, 1u << 25, 1u << 26, 1u << 27,
    1u << 28, 1u << 29, 1u << 30, 1u << 31 };

static void _vblank_in_handler(void *work);
static void _vblank_out_handler(void *work);
static void _init_vdp1(void);
static void _emit(uint32_t e0, uint32_t e1);
static uint32_t _split_quad(ctx_t *x, uint32_t q, const uint8_t *m, uint32_t ns, int32_t bw, int32_t bh);
static void _set_double(bool on);
static void _arm_init(void);
static void _arm_update(void);
static void _fx_update(void);
static inline uint16_t _gouraud_colour(const uint8_t *scale, const uint8_t *m);
static inline int16_t _clampc(int32_t v);

static inline int32_t _sin(int32_t a) { return level_sin[a & 1023]; }   /* Q14 */
static inline int32_t _cos(int32_t a) { return level_sin[(a + 256) & 1023]; }

/* ---------------------------------------------------------------- walk mesh */

static bool
_wp_contains(uint32_t k, int32_t x, int32_t z)
{
    const int16_t *p = &level_wp_xz[level_wp_vstart[k] * 2];
    const uint32_t n = level_wp_vstart[k + 1] - level_wp_vstart[k];
    int32_t sgn = 0;
    for (uint32_t i = 0; i < n; i++) {
        const int16_t *a = &p[i * 2], *b = &p[((i + 1) % n) * 2];
        const int32_t c = (b[0] - a[0]) * (z - a[1]) - (b[1] - a[1]) * (x - a[0]);
        if (c == 0) continue;
        const int32_t s = c > 0 ? 1 : -1;
        if (sgn == 0) sgn = s; else if (s != sgn) return false;
    }
    return true;
}

static int32_t
_wp_floor(uint32_t k, int32_t x, int32_t z)
{
    const int32_t *pl = &level_wp_plane[k * 3];
    return (int32_t)(((int64_t)pl[0] * x + (int64_t)pl[1] * z) >> 16) + (pl[2] >> 6);
}

/* the walk polygon under (x, z) whose floor is nearest to floor_y, within 0.6 m */
static int32_t
_wp_locate(int32_t x, int32_t z, int32_t floor_y)
{
    int32_t best = -1, bestd = 615;
    if (_wp_contains(_wp, x, z)) {
        const int32_t d = _wp_floor(_wp, x, z) - floor_y;
        if ((d < 0 ? -d : d) < bestd) return (int32_t)_wp;
    }
    for (uint32_t k = 0; k < LEVEL_NUM_WP; k++) {
        if (!_wp_contains(k, x, z)) continue;
        int32_t d = _wp_floor(k, x, z) - floor_y;
        if (d < 0) d = -d;
        if (d < bestd) { bestd = d; best = (int32_t)k; }
    }
    return best;
}

/* The walk-mesh step (tools/level/walkmesh.py WalkMesh.move): move inside the current convex
 * polygon; leave through a portal edge into the neighbour, or slide along any other edge. Worked in
 * map coordinates (x, y = -z), where the polygons wind counter-clockwise. */
static void
_walk_move(int32_t dxg, int32_t dzg)
{
    int32_t px = _cam_x, py = -_cam_z, rx = dxg, ry = -dzg;
    uint32_t k = _wp;
    for (uint32_t it = 0; it < 8 && (rx != 0 || ry != 0); it++) {
        const int16_t *v = &level_wp_xz[level_wp_vstart[k] * 2];
        const uint32_t n = level_wp_vstart[k + 1] - level_wp_vstart[k];
        int32_t tmin = 4096, emin = -1;                  /* Q12 fraction of the step */
        for (uint32_t e = 0; e < n; e++) {
            const int32_t ax = v[e * 2], ay = -v[e * 2 + 1];
            const int32_t bx = v[((e + 1) % n) * 2], by = -v[((e + 1) % n) * 2 + 1];
            const int32_t nx = by - ay, ny = -(bx - ax);   /* outward normal (CCW) */
            const int64_t den = (int64_t)nx * rx + (int64_t)ny * ry;
            if (den <= 0) continue;
            int64_t num = (int64_t)nx * (ax - px) + (int64_t)ny * (ay - py);
            int32_t t = (int32_t)((num * 4096) / den);
            if (t < 0) t = 0;
            if (t < tmin) { tmin = t; emin = (int32_t)e; }
        }
        if (emin < 0) { px += rx; py += ry; break; }
        const int32_t ax = v[emin * 2], ay = -v[emin * 2 + 1];
        const int32_t bx = v[((emin + 1) % n) * 2], by = -v[((emin + 1) % n) * 2 + 1];
        const int32_t hx = px + (int32_t)(((int64_t)rx * tmin) >> 12), hy = py + (int32_t)(((int64_t)ry * tmin) >> 12);
        const int32_t ex = bx - ax, ey = by - ay;
        const int64_t l2 = (int64_t)ex * ex + (int64_t)ey * ey;
        const int32_t s = l2 ? (int32_t)((((int64_t)(hx - ax) * ex + (int64_t)(hy - ay) * ey) * 4096) / l2) : 0;
        const int32_t lrx = (int32_t)(((int64_t)rx * (4096 - tmin)) >> 12), lry = (int32_t)(((int64_t)ry * (4096 - tmin)) >> 12);
        int32_t nxt = -1;
        const uint32_t eg = level_wp_vstart[k] + (uint32_t)emin;
        for (uint32_t pi = level_wp_pstart[eg]; pi < level_wp_pstart[eg + 1]; pi++) {
            const uint16_t *pp = &level_wp_portal[pi * 3];
            if (s >= (int32_t)pp[1] - 8 && s <= (int32_t)pp[2] + 8) { nxt = pp[0]; break; }
        }
        px = hx; py = hy;
        if (nxt >= 0) {
            k = (uint32_t)nxt;
            rx = lrx; ry = lry;
            continue;
        }
        /* a wall: keep the part of the motion along the edge, and step back inside */
        const int64_t d = (int64_t)lrx * ex + (int64_t)lry * ey;
        rx = l2 ? (int32_t)((d * ex) / l2) : 0;
        ry = l2 ? (int32_t)((d * ey) / l2) : 0;
        px -= (ey > 0) - (ey < 0);     /* -outward normal, one unit */
        py += (ex > 0) - (ex < 0);
    }
    _cam_x = px; _cam_z = -py; _wp = k;
}

/* ---------------------------------------------------------------- proximity prompts
 * "A  Sit": a small panel over the scene on VDP2 NBG2 (cells from tools/level/prompts.py), its
 * panel colours blended with the scene behind (colour calculation per dot, by the CRAM MSB), the
 * text and button solid. It sits by the thing it's for on screen. Hold the button and the bar
 * fills over a second; let go and it drains. */
#define PR_CPD VDP2_VRAM_ADDR(2, 0x00000)
#define PR_PND VDP2_VRAM_ADDR(2, 0x10000)
#define PR_PAL VDP2_CRAM_MODE_0_OFFSET(0, 100, 0)
#define PR_RATIO 9                  /* NBG2 colour calculation ratio: the panel ~70%, the scene ~30% */
#define PR_HOLD_VB 60               /* a second's hold */
#define PR_MAX_Y 132                /* the panel's top no lower than this (the arm is below) */
#define PR_PND_OF(t) ((uint16_t)VDP2_SCRN_PND_CONFIG_1(0, PR_CPD + (t) * 32, PR_PAL))

static bool _project_world(const int32_t *w, int16_t *sx, int16_t *sy, int32_t *zout);
static void _look(uint32_t look);
static bool _look_spent(uint32_t look);
static void _react(uint32_t which);
static void _bark_due(uint32_t kind);
static uint32_t _look_take(uint32_t look);
static void _scene_update(uint32_t dt);
static uint8_t _react_n[2];                 /* candle lines said: snuffing, relighting */
/* Marley's scene (tools/audio/scene.json, gen/sound.h scene_step): the step it's on (-1 before he
 * comes, SCENE_N when it's done), whether its line has been asked for, vblanks waited before it */
static int32_t _sc = -1;
static bool _sc_said;
static int32_t _sc_wait;
static bool _m_may_sit, _m_sat;             /* he's been asked to sit (and said he can); he has */
static int32_t _point_t = -1;               /* vblanks since he screamed and pointed, or -1 */
#define SCENE_ON (_sc >= 0 && _sc < SCENE_N)
#define CAROL_DELAY 90             /* after Marley's last line, this long (vblanks) to the music box */
#define WINDOW_Z (-1434)            /* game z: within 1.4 m of the sitting-room's front wall (its windows) */

static int32_t _pr_panel = -1;      /* panel in the map */
static int32_t _pr_hold;            /* Q8: 0..256 */
static bool _pr_latch;              /* an action done: wait for the button's release */
static int32_t _pr_barpx = -1;
static int32_t _sit_save[4];        /* where you stood: x, z, walk polygon, yaw */
static int32_t _pr_seen = -1;       /* the interaction shown (for the HUD) */

static void
_prompt_init(void)
{
    static const vdp2_scrn_cell_format_t fmt = {
        .scroll_screen = VDP2_SCRN_NBG2,
        .ccc = VDP2_SCRN_CCC_PALETTE_16,
        .char_size = VDP2_SCRN_CHAR_SIZE_1X1,
        .pnd_size = 1,
        .aux_mode = VDP2_SCRN_AUX_MODE_1,
        .plane_size = VDP2_SCRN_PLANE_SIZE_1X1,
        .cpd_base = PR_CPD,
        .palette_base = PR_PAL
    };
    static const vdp2_scrn_normal_map_t nmap = { .plane_a = PR_PND, .plane_b = PR_PND, .plane_c = PR_PND, .plane_d = PR_PND };
    vdp2_scrn_cell_format_set(&fmt, &nmap);
    vdp2_scrn_priority_set(VDP2_SCRN_NBG2, 7);     /* over the scene (6); the flame (7) stays over it */
    memcpy((void *)PR_CPD, pr_tiles, sizeof(pr_tiles));
    volatile uint16_t * const cram = (volatile uint16_t *)PR_PAL;
    for (uint32_t i = 0; i < 16; i++) cram[i] = pr_cram[i];
    volatile uint16_t * const map = (volatile uint16_t *)PR_PND;
    for (uint32_t i = 0; i < 64 * 64; i++) map[i] = PR_PND_OF(0);
    vdp2_vram_cycp_t * const cy = vdp2_vram_cycp_get();
    cy->pt[2].t0 = VDP2_VRAM_CYCP_PNDR_NBG2;
    cy->pt[2].t1 = VDP2_VRAM_CYCP_CHPNDR_NBG2;
    vdp2_vram_cycp_set(cy);
    vdp2_scrn_display_set(vdp2_scrn_display_get() | VDP2_SCRN_DISPTP_NBG2);
    vdp2_scrn_scroll_x_set(VDP2_SCRN_NBG2, 256 << 16);   /* an empty part of the map: hidden */
    vdp2_scrn_scroll_y_set(VDP2_SCRN_NBG2, 256 << 16);
    vdp2_ioregs_t * const r = vdp2_regs_get();
    r->ccctl |= 0x0004;                                   /* N2CCEN */
    r->sfccmd = (r->sfccmd & ~0x0030) | (3 << 4);         /* NBG2: per dot, by the colour's MSB */
    r->ccrnb = (r->ccrnb & ~0x001F) | PR_RATIO;
}

/* the yaw (0..1023) looking from the eye towards (x, z) */
static int32_t
_yaw_towards(int32_t x, int32_t z)
{
    const int32_t dx = x - _cam_x, dz = z - _cam_z;
    int32_t best = 0, bd = -0x7FFFFFFF;
    for (int32_t y = 0; y < 1024; y += 4) {
        const int32_t d = (dx * _sin(y) - dz * _cos(y)) >> 4;
        if (d > bd) { bd = d; best = y; }
    }
    return best;
}

static void
_prompt_action(uint32_t ia)
{
    const pr_ia_t *a = &pr_ia[ia];
    if (a->look != 255) { _look(a->look); return; }
    if (ia == PR_IA_CHAIR) {
        if (!_seated) {
            _sit_save[0] = _cam_x; _sit_save[1] = _cam_z; _sit_save[2] = (int32_t)_wp; _sit_save[3] = _yaw;
            _cam_x = a->sx; _cam_y = a->sy; _cam_z = a->sz;
            _yaw = _yaw_towards(a->fx, a->fz);
            _seat_yaw = _yaw;
            _pitch = PITCH_MANUAL;
            _seated = true;
        } else {
            /* up on the side you've turned to, facing the way you look */
            const int32_t x = _stand_side < 0 ? a->lx : a->rx, z = _stand_side < 0 ? a->lz : a->rz;
            const int32_t floor_y = _cam_y - 1100;
            const int32_t k = _wp_locate(x, z, floor_y);
            if (k >= 0) { _cam_x = x; _cam_z = z; _wp = (uint32_t)k; }
            else { _cam_x = _sit_save[0]; _cam_z = _sit_save[1]; _wp = (uint32_t)_sit_save[2]; }
            _floor_y = _wp_floor(_wp, _cam_x, _cam_z);
            _cam_y = _floor_y + EYE_H;
            _seated = false;
            /* he's gone: the fire lights itself, and the candle with it (so its reflection's in the
             * window as you look out at the phantoms) */
            if (_marley_called && _mphase == MP_ARRIVE) { _mphase = MP_GONE; _fire_lit = true; _candle_out = false; }
        }
    } else if (ia == PR_IA_FIRE) {
        _fire_lit = true;
        _bark_due(5);                         /* "A very low fire." */
    } else if (ia == PR_IA_SNUFF) {
        _candle_out = true;                   /* Z: snuff it */
        _react(0);
    } else if (ia == PR_IA_RELIGHT) {
        _candle_out = false;                  /* B: relight it from the fire */
        _react(1);
    } else if (ia == PR_IA_PORTRAIT) {
        _marley_called = true;
        if (_ghost_t < 0) { _ghost_t = 0; audio_bark(SCENE_BELL); }      /* the bell, then the bang */
        _candle_out = true;                   /* he's the only light */
        _fire_lit = false;
    }
}

static void
_prompt_update(uint32_t dt)
{
#ifdef PR_TEST_HELD
    const uint16_t held = (uint16_t)(_digital.pressed.raw | PR_TEST_HELD);   /* test builds: a button held */
#else
    const uint16_t held = _digital.pressed.raw;
#endif
    int32_t best = -1;
    if (_seated) {
        const int32_t yo = ((_yaw - _seat_yaw + 512) & 1023) - 512;
        if (yo < -SEAT_STAND_YAW || yo > SEAT_STAND_YAW) {
            best = PR_IA_CHAIR;
            _stand_side = yo < 0 ? -1 : 1;
        } else {
            /* what you're looking at: the most central within ~20 degrees of the view's middle */
            int64_t bz2 = 0, bd2 = 1;
            for (uint32_t i = 0; i < PR_NIA; i++) {
                const pr_ia_t *a = &pr_ia[i];
                if (a->when == 0 || (i == PR_IA_PORTRAIT && _marley_called)
                    || (i == PR_IA_FIRE && _fire_lit) || (i == PR_IA_SNUFF && (!_fire_lit || _candle_out))
                    || (i == PR_IA_RELIGHT && (!_fire_lit || !_candle_out))) continue;
                const int32_t dx = a->x - _cam_x, dy = a->y - _cam_y, dz = a->z - _cam_z;
                const int32_t zv = (int32_t)(((int64_t)_m[2][0] * dx + (int64_t)_m[2][1] * dy + (int64_t)_m[2][2] * dz) >> 16);
                if (zv <= 0) continue;
                const int64_t d2 = (int64_t)dx * dx + (int64_t)dy * dy + (int64_t)dz * dz;
                if ((int64_t)zv * zv * 100 < d2 * 88) continue;            /* cos^2 >= 0.88: within ~20 degrees */
                if (best < 0 || (int64_t)zv * zv * bd2 > bz2 * d2) { bz2 = (int64_t)zv * zv; bd2 = d2; best = (int32_t)i; }
            }
        }
    } else if (_manual) {
        const int32_t s = _sin(_yaw), c = _cos(_yaw);
        int64_t bf2 = 0, bd2 = 1;              /* the best so far: fwd^2 / d^2 (the most central) */
        for (uint32_t i = 0; i < PR_NIA; i++) {
            const pr_ia_t *a = &pr_ia[i];
            if (a->when == 1 || (i == PR_IA_FIRE && _fire_lit) || (a->look != 255 && (_look_spent(a->look) || SCENE_ON))
                || !(a->rooms & (1u << level_wp_room[_wp]))) continue;     /* not through a wall */
            const int32_t dx = a->x - _cam_x, dz = a->z - _cam_z, dy = a->y - _cam_y;
            if (dy < -2048 || dy > 1024) continue;                  /* another floor */
            const int32_t d2 = (dx * dx + dz * dz) >> 10;            /* Q10 */
            if (d2 > (int32_t)((a->reach * a->reach) >> 10)) continue;
            /* in front: within ~45 degrees of where you're looking */
            const int32_t fwd = (dx * s - dz * c) >> 14;             /* Q10 */
            if (fwd <= 0 || (int64_t)fwd * fwd * 2 < (int64_t)d2 * 1024) continue;
            /* the one nearest the middle of the view wins (cos^2 = fwd^2 / d^2) */
            if (best < 0 || (int64_t)fwd * fwd * bd2 > bf2 * d2) { bf2 = (int64_t)fwd * fwd; bd2 = d2 > 0 ? d2 : 1; best = (int32_t)i; }
        }
    }
    if (_marley_called && _mphase < MP_GONE) {
        /* while he's here: nothing, until he points; then only standing up, to your right */
        best = -1;
        if (_seated && _marley_points) {
            const int32_t yo = ((_yaw - _seat_yaw + 512) & 1023) - 512;
            if (yo > SEAT_STAND_YAW) { best = PR_IA_CHAIR; _stand_side = 1; }
        }
    }
    _pr_seen = best;
    /* the line it'll start, read off the disc while you decide (most are spoken the moment the bar fills) */
    if (best >= 0) {
        const pr_ia_t *q = &pr_ia[best];
        if (q->look != 255) audio_prefetch(_look_take(q->look));
        else if (best == PR_IA_FIRE) audio_prefetch(BARK_LOWFIRE);
        else if (best == PR_IA_SNUFF && _react_n[0] < 2) audio_prefetch(SND_REACT_SNUFF + _react_n[0]);
        else if (best == PR_IA_RELIGHT && _react_n[1] < 2) audio_prefetch(SND_REACT_LIGHT + _react_n[1]);
        else if (best == PR_IA_PORTRAIT) audio_prefetch(SCENE_BELL);
    }
    const pr_ia_t *a = best >= 0 ? &pr_ia[best] : NULL;
    const int32_t panel = a == NULL ? -1 : (_seated && best == PR_IA_CHAIR ? a->alt : a->panel);
    /* hold to act: about a second to fill, a quarter to drain */
    if (a != NULL && (held & a->button) && !_pr_latch) {
        _pr_hold += (int32_t)(dt * 256 / PR_HOLD_VB);
    } else {
        _pr_hold -= (int32_t)(dt * 256 * 4 / PR_HOLD_VB);
    }
    if (a == NULL || !(held & a->button)) _pr_latch = false;
    if (_pr_hold < 0) _pr_hold = 0;
#ifdef PR_TEST_FILL
    _pr_hold = PR_TEST_FILL;                /* test builds: the bar held part-full */
#endif
    if (_pr_hold >= 256 && a != NULL) {
        _prompt_action((uint32_t)best);
        _pr_hold = 0;
        _pr_latch = true;
    }
    volatile uint16_t * const map = (volatile uint16_t *)PR_PND;
    if (panel != _pr_panel) {
        for (uint32_t r = 0; r < PR_ROWS; r++)
            for (uint32_t c = 0; c < 32; c++)
                map[r * 64 + c] = PR_PND_OF(panel >= 0 && c < pr_width[panel] ? pr_map[panel][r][c] : 0);
        _pr_panel = panel;
        _pr_barpx = -1;
    }
    if (panel < 0) {
        vdp2_scrn_scroll_x_set(VDP2_SCRN_NBG2, 256 << 16);
        vdp2_scrn_scroll_y_set(VDP2_SCRN_NBG2, 256 << 16);
        return;
    }
    /* the bar: over the interior cells of the bottom row */
    const int32_t w = pr_width[panel], inner = (w - 2) * 8;
    const int32_t px = (_pr_hold * inner) >> 8;
    if (px != _pr_barpx) {
        for (int32_t c = 1; c < w - 1; c++) {
            int32_t f = px - (c - 1) * 8;
            if (f < 0) f = 0; else if (f > 8) f = 8;
            map[2 * 64 + c] = PR_PND_OF(pr_bar[f]);
        }
        _pr_barpx = px;
    }
    /* by the thing on screen (above it), or low in the middle if it's behind you or you're in it */
    int32_t sx = (SCREEN_W - w * 8) / 2, sy = PR_MAX_Y;
    if (!_seated || best != PR_IA_CHAIR) {
        const int32_t wpos[3] = { a->x, a->y + 400, a->z };
        int16_t ax, ay;
        int32_t az;
        if (_project_world(wpos, &ax, &ay, &az)) {
            sx = SCREEN_W / 2 + ax - w * 4;
            sy = SCREEN_H / 2 + ay - 24 - 8;
        }
    }
    if (sx < 8) sx = 8; else if (sx > SCREEN_W - w * 8 - 8) sx = SCREEN_W - w * 8 - 8;
    if (sy < 40) sy = 40; else if (sy > PR_MAX_Y) sy = PR_MAX_Y;   /* clear of the arm and candle */
    vdp2_scrn_scroll_x_set(VDP2_SCRN_NBG2, ((512 - sx) & 511) << 16);
    vdp2_scrn_scroll_y_set(VDP2_SCRN_NBG2, ((512 - sy) & 511) << 16);
}

/* ---------------------------------------------------------------- footsteps and barks
 * Footsteps: one every stride on the flat, one a tread on the stairs; left and right feet
 * alternate (their own recordings, a touch to each side: the feet are close together, below the
 * ears). Stone on the ground floor, boards upstairs and on the landings, wooden treads on the
 * stairs (recorded on real stairs: hollower than the boards). Out in a room the boards sound a
 * little deeper and fuller than by a wall, where they sit on it. Some boards creak, and always the
 * same ones with the same creak (a hash of the board): more often by doorways, where boards wear,
 * and on the stairs. All of it real recordings (tools/audio/build_sound.py). */
#define STRIDE 573                  /* Q10: an old man's step, 0.56 m */
#define TREAD_RUN 266               /* a tread's run, 0.26 m */
#define BOARD_W 154                 /* boards 0.15 m wide, 2.4 m long, their joints staggered */
#define BOARD_L 2458
#define TURN_STEP 200               /* turning on the spot: a shuffle of the feet every ~70 degrees */
#define TURN_GAIN 100               /* Q8: ... quiet, a gentle movement */
#define STRAFE_GAIN 170             /* Q8: side-stepping: quieter than walking, louder than turning */

static int32_t _st_acc;             /* distance walked since the last step, Q10 */
static int32_t _st_x, _st_z, _st_fy;
static uint32_t _st_n;              /* steps taken (left foot on even) */
static int32_t _st_walked;          /* in all, Q10 (for "walked" barks) */
static int32_t _st_yaw, _st_turn;   /* the facing last frame; turned since the last step (on the spot) */

static uint32_t
_hash(uint32_t a, uint32_t b, uint32_t c)
{
    uint32_t h = a * 0x9E3779B1u ^ (b + 0x7F4A7C15u) * 0x85EBCA77u ^ (c + 0x165667B1u) * 0xC2B2AE3Du;
    h ^= h >> 15; h *= 0x2C1B3C6Du; h ^= h >> 12; h *= 0x297A2D39u; h ^= h >> 15;
    return h;
}

static void
_footstep(bool stair, bool up, int32_t gain)
{
    const uint32_t room = level_wp_room[_wp];
    const bool foot = (_st_n++ & 1) != 0;                  /* false: left */
    const uint32_t hv = _hash(_st_n, 77, 3);
    int32_t vol;
    uint32_t smp;
    int32_t pitch = 1000 + (int32_t)((hv >> 8) & 47);      /* a little variety */
    const bool stone = !stair && _floor_y < 512 && (room == 0 || room == 1);
    if (stair) {
        smp = (up ? SND_STAIR_UP : SND_STAIR_DOWN) + (hv % 3) * 2 + foot;
        vol = 190;
    } else if (stone) {
        smp = SND_STONE + (hv % 3) * 2 + foot;
        vol = 150;
    } else {
        smp = SND_BOARD + (hv % 3) * 2 + foot;
        /* the nearest wall of the room: out in the open the boards span the joists, deeper and a
         * little louder (up to 5% lower and 15% up, 1.2 m out); by a wall they're dull */
        const int16_t *b = snd_room_in[room];
        int32_t d = _cam_x - b[0];
        if (b[2] - _cam_x < d) d = b[2] - _cam_x;
        if (_cam_z - b[1] < d) d = _cam_z - b[1];
        if (b[3] - _cam_z < d) d = b[3] - _cam_z;
        if (d < 0) d = 0;
        if (d > 1229) d = 1229;
        pitch -= (d * 50) / 1229;
        vol = 140 + (d * 22) / 1229;
    }
    vol = vol * (232 + (int32_t)(hv >> 27)) >> 8;
    vol = vol * gain >> 8;
    const int32_t pan = foot ? 1 : -1;
    audio_play(smp, vol, pan, pitch, 0);
    if (stone) return;
    /* does this board (or tread) creak? */
    uint32_t key, p;
    if (stair) {
        key = _hash(0x5747u, (uint32_t)((_floor_y + 40) / 169), (uint32_t)(_cam_x > 2150));   /* the tread */
        p = 64;                                                 /* of 256: a quarter of the treads */
    } else {
        const uint32_t across = (uint32_t)((_cam_x + 32768) / BOARD_W);
        const uint32_t stagger = _hash(across, 11, 0) % BOARD_L;
        const uint32_t along = (uint32_t)((_cam_z + 32768 + (int32_t)stagger) / BOARD_L);
        key = _hash(across, along, (uint32_t)(_floor_y >> 10));
        p = 10;                                                 /* ~4% of boards in the open */
        for (uint32_t i = 0; i < SND_NDOOR; i++) {
            const int32_t dy = snd_door[i][1] - _floor_y;
            if (dy < -600 || dy > 600) continue;
            const int32_t dx = snd_door[i][0] - _cam_x, dz = snd_door[i][2] - _cam_z;
            const int32_t d2 = (dx * dx + dz * dz) >> 10;
            if (d2 < 1024) {                                    /* within a metre of a doorway: up to ~35% */
                const uint32_t q = (uint32_t)(90 - (d2 * 80) / 1024);
                if (q > p) p = q;
            }
        }
    }
    if ((key & 255) >= p) return;
    const uint32_t k = (key >> 8) % SND_CREAK_N;
    const int32_t cp = 960 + (int32_t)((key >> 16) & 127);         /* its own pitch (within 6%), always the same */
    /* the board gives as the weight comes onto it, a moment after the heel */
    audio_play(SND_CREAK + k, (70 + (int32_t)((key >> 24) & 31)) * gain >> 8, pan, cp, 2 + ((key >> 12) & 3));
}

static void
_footsteps_update(void)
{
    const int32_t dx = _cam_x - _st_x, dz = _cam_z - _st_z, dy = _floor_y - _st_fy;
    _st_x = _cam_x; _st_z = _cam_z; _st_fy = _floor_y;
    const int32_t dyaw = ((_yaw - _st_yaw + 512) & 1023) - 512;
    _st_yaw = _yaw;
    if (_seated) { _st_acc = 0; _st_turn = 0; return; }
    const int32_t adx = dx < 0 ? -dx : dx, adz = dz < 0 ? -dz : dz;
    if (adx > 1024 || adz > 1024) return;                   /* a jump (sitting, standing, a reset) */
    /* |d| without a square root: max + 3/8 min */
    const int32_t d = adx > adz ? adx + (adz * 3 >> 3) : adz + (adx * 3 >> 3);
    _st_walked += d;
    const int32_t *pl = &level_wp_plane[_wp * 3];
    const bool stair = pl[0] != 0 || pl[1] != 0;
    _st_acc += d;
    const int32_t stride = stair ? TREAD_RUN : STRIDE;
    if (d == 0) {
        /* stood still: the next step comes a little sooner when you set off */
        if (_st_acc > stride / 2) _st_acc = stride / 2;
        /* turning on the spot: now and then a quiet shuffle of the feet (the first soon after
         * starting to turn) */
        if (dyaw == 0) { if (_st_turn > TURN_STEP / 2) _st_turn = TURN_STEP / 2; return; }
        _st_turn += dyaw < 0 ? -dyaw : dyaw;
        if (_st_turn >= TURN_STEP) {
            _st_turn -= TURN_STEP;
            if (_st_turn > TURN_STEP) _st_turn = 0;
            _footstep(stair, true, TURN_GAIN);
        }
        return;
    }
    _st_turn = TURN_STEP / 2;
    if (_st_acc >= stride) {
        _st_acc -= stride;
        if (_st_acc > stride) _st_acc = 0;
        /* side-stepping is quieter: by how much of this frame's motion is across the facing */
        const int32_t sn = _sin(_yaw), cs = _cos(_yaw);                     /* Q14 */
        int32_t fw = dx * sn - dz * cs, sd = dx * cs + dz * sn;              /* (both x Q14) */
        if (fw < 0) fw = -fw;
        fw >>= 4; 
        if (sd < 0) sd = -sd;
        sd >>= 4;
        const int32_t gain = fw + sd ? 256 - ((256 - STRAFE_GAIN) * sd) / (fw + sd) : 256;
        _footstep(stair, dy >= 0, gain);
    }
}

/* Scrooge's barks: some say themselves as you reach a place (once each, queued if he's talking);
 * the rest are A prompts ("Look"): the muttered take first, the sharp one after */
static uint8_t _bark_state[SND_NAUTO];      /* 0 waiting, 1 due, 2 said */
static uint8_t _look_n[SND_NLOOK];
static uint32_t _rooms_seen;
static uint32_t _bark_t;                    /* frames since the start */

static void
_bark_due(uint32_t kind)
{
    for (uint32_t i = 0; i < SND_NAUTO; i++)
        if (snd_auto[i].kind == kind && _bark_state[i] == 0) _bark_state[i] = 1;
}

static void
_barks_update(void)
{
    _bark_t++;
    const uint32_t room = level_wp_room[_wp];
    for (uint32_t i = 0; i < SND_NAUTO; i++) {
        const snd_auto_t *a = &snd_auto[i];
        if (_bark_state[i] != 0) continue;
        bool due = false;
        if (a->kind == 0) due = _bark_t > 45;
        else if (a->kind == 1) due = _bark_state[0] == 2 && _st_walked >= a->v;
        else if (a->kind == 2) due = _cam_x >= a->lo[0] && _cam_x <= a->hi[0] && _floor_y >= a->lo[1]
                                     && _floor_y <= a->hi[1] && _cam_z >= a->lo[2] && _cam_z <= a->hi[2];
        else if (a->kind == 3) due = room == a->room;
        else if (a->kind == 4) due = (_rooms_seen & 0xE0) == 0xE0;
        if (due) _bark_state[i] = 1;
    }
    if (room == 5 || room == 6 || room == 7) {
        /* a room counts as seen once its name has been said */
        for (uint32_t i = 0; i < SND_NAUTO; i++)
            if (snd_auto[i].kind == 3 && snd_auto[i].room == room && _bark_state[i] == 2) _rooms_seen |= 1u << room;
    }
    if (audio_bark_busy() || SCENE_ON || (_marley_called && _sc < 0)) return;
    for (uint32_t i = 0; i < SND_NAUTO; i++) {
        if (_bark_state[i] != 1) continue;
        /* a room's name only while you're still in it */
        if (snd_auto[i].kind == 3 && room != snd_auto[i].room) { _bark_state[i] = 0; continue; }
        audio_bark(snd_auto[i].bark);
        _bark_state[i] = 2;
        break;
    }
}

/* a Look prompt plays its takes in turn (most: the muttered one, then the sharp one or the next
 * thing), then it's gone; a repeating one (Belle) goes round its takes for ever */
static uint32_t
_look_take(uint32_t look)
{
    const uint32_t n = _look_n[look], takes = snd_look[look][1];
    return snd_look[look][0] + (snd_look[look][2] == 0 ? n % takes : (n < takes - 1u ? n : takes - 1u));
}

static void
_look(uint32_t look)
{
    const uint32_t take = _look_take(look);
    if (++_look_n[look] == 0) _look_n[look] = (uint8_t)snd_look[look][1];      /* (wrapped: keep going round) */
    audio_bark(take);
}

static bool
_look_spent(uint32_t look)
{
    return snd_look[look][2] != 0 && _look_n[look] >= snd_look[look][2];
}

/* snuffing the candle (0) and relighting it (1): a line the first time and the second; then he's
 * said his piece. Not over another line. */
static void
_react(uint32_t which)
{
    if (_react_n[which] >= 2 || audio_bark_busy() || SCENE_ON) return;
    audio_bark((which == 0 ? SND_REACT_SNUFF : SND_REACT_LIGHT) + _react_n[which]++);
}

/* ---------------------------------------------------------------- camera */

static void
_update_camera(uint32_t dt)
{
#ifdef TEST_CANDLE
    /* test builds: hold B, then Z, then X, two seconds each */
    static const uint16_t pick[4] = { 0, PERIPHERAL_DIGITAL_B, PERIPHERAL_DIGITAL_Z, PERIPHERAL_DIGITAL_Y };
    const uint16_t held = pick[(_vb_total / 120) % 4];
#elif defined(TEST_WALK)
    /* test builds: walk forward, turning a little now and then */
    const uint16_t held = (uint16_t)(PERIPHERAL_DIGITAL_UP | (((_vb_total >> 6) % 4 == 1) ? PERIPHERAL_DIGITAL_RIGHT : 0));
#else
    const uint16_t held = _digital.pressed.raw;   /* libyaul: "pressed" = down now */
#endif
    const uint16_t moves = PERIPHERAL_DIGITAL_UP | PERIPHERAL_DIGITAL_DOWN | PERIPHERAL_DIGITAL_LEFT |
                           PERIPHERAL_DIGITAL_RIGHT | PERIPHERAL_DIGITAL_L | PERIPHERAL_DIGITAL_R;
    if ((held & moves) != 0) _manual = true;
#ifdef AUTO_WALK
    if ((_digital.held.raw & PERIPHERAL_DIGITAL_START) != 0) _manual = false;
#endif
    int32_t route_raise = -1;

    if (_manual) {
        int32_t fwd = 0, side = 0;
        if (held & PERIPHERAL_DIGITAL_LEFT) _yaw -= 4 * (int32_t)dt;
        if (held & PERIPHERAL_DIGITAL_RIGHT) _yaw += 4 * (int32_t)dt;
        if (held & PERIPHERAL_DIGITAL_UP) fwd += 20 * (int32_t)dt;
        if (held & PERIPHERAL_DIGITAL_DOWN) fwd -= 20 * (int32_t)dt;
        if (held & PERIPHERAL_DIGITAL_L) side -= 20 * (int32_t)dt;   /* strafe as fast as walking */
        if (held & PERIPHERAL_DIGITAL_R) side += 20 * (int32_t)dt;
        if (_seated) {
            /* in the chair: no walking; up and down look up and down; turning is limited */
            if (held & PERIPHERAL_DIGITAL_UP) _pitch += 3 * (int32_t)dt;
            if (held & PERIPHERAL_DIGITAL_DOWN) _pitch -= 3 * (int32_t)dt;
            if (_pitch < SEAT_PITCH_LO) _pitch = SEAT_PITCH_LO; else if (_pitch > SEAT_PITCH_HI) _pitch = SEAT_PITCH_HI;
            int32_t yo = ((_yaw - _seat_yaw + 512) & 1023) - 512;
            if (yo < -SEAT_YAW_MAX) yo = -SEAT_YAW_MAX; else if (yo > SEAT_YAW_MAX) yo = SEAT_YAW_MAX;
            _yaw = (_seat_yaw + yo) & 1023;
        }
        const int32_t s = _sin(_yaw), c = _cos(_yaw);
        if (!_seated) {
            /* on the walk mesh: cross portals, slide along walls */
            _walk_move((fwd * s + side * c) / 16384, (-fwd * c + side * s) / 16384);
            _floor_y = _wp_floor(_wp, _cam_x, _cam_z);
            const int32_t target = _floor_y + EYE_H;
            _cam_y += (target - _cam_y) / 3;          /* smooth on the stairs */
            _pitch += (PITCH_MANUAL - _pitch) / 4;
        }
    } else {
#ifdef SURVEY
        _route_f += 16;                                /* every route frame once, however slow */
#else
        _route_f += dt * 8;                            /* Q4 frames at 30 fps: 2 vblanks per frame */
#endif
        if ((_route_f >> 4) >= LEVEL_ROUTE_FRAMES) _route_f = 0;
        const int16_t *r = &level_route[(_route_f >> 4) * LEVEL_ROUTE_STRIDE];
        _cam_x = r[0];
        _cam_z = r[1];
        _cam_y = r[2];
        _yaw = r[3];
        _pitch = r[4];
        route_raise = r[5];
        _wp = (uint32_t)r[6];
        _floor_y = _cam_y - EYE_H;
    }
#ifdef TEST_SEATED
    {   /* test builds: start in Scrooge's chair, turned TEST_SEATED (1024ths) from the fire */
        static int32_t sat = 0;      /* (with HOLD_WP: sits on the second frame, once in the room) */
        if (++sat == 2) { _prompt_action(PR_IA_CHAIR); _yaw = (_seat_yaw + TEST_SEATED) & 1023; _manual = true; }
    }
#endif
#ifdef HOLD_WP
    if (!_seated) {   /* test builds: stand in the middle of a walk polygon, facing HOLD_YAW */
        const int16_t *pp = &level_wp_xz[level_wp_vstart[HOLD_WP] * 2];
        const uint32_t n = level_wp_vstart[HOLD_WP + 1] - level_wp_vstart[HOLD_WP];
        int32_t sx = 0, sz = 0;
        for (uint32_t i = 0; i < n; i++) { sx += pp[i * 2]; sz += pp[i * 2 + 1]; }
        _cam_x = sx / (int32_t)n; _cam_z = sz / (int32_t)n; _wp = HOLD_WP;
        _floor_y = _wp_floor(_wp, _cam_x, _cam_z); _cam_y = _floor_y + EYE_H;
        _yaw = HOLD_YAW; _pitch = PITCH_MANUAL; _manual = true;
#ifdef HOLD_PITCH
        _pitch = HOLD_PITCH;                 /* (1024ths of a turn; down is negative) */
#endif
#ifdef HOLD_FWD
        _cam_x += (HOLD_FWD * _sin(_yaw)) / 16384;
        _cam_z -= (HOLD_FWD * _cos(_yaw)) / 16384;
#endif
    }
#endif
    _yaw &= 1023;

    _ps16 = _sin(_pitch) * 4;
    _pc16 = _cos(_pitch) * 4;
    const int32_t s16 = _sin(_yaw) * 4, c16 = _cos(_yaw) * 4;   /* Q16 */
    _m[0][0] = c16;  _m[0][1] = 0;  _m[0][2] = s16;
    _m[1][0] = (int32_t)(-((int64_t)s16 * _ps16) / 65536);
    _m[1][1] = _pc16;
    _m[1][2] = (int32_t)(((int64_t)c16 * _ps16) / 65536);
    _m[2][0] = (int32_t)(((int64_t)s16 * _pc16) / 65536);
    _m[2][1] = _ps16;
    _m[2][2] = (int32_t)(-((int64_t)c16 * _pc16) / 65536);

    /* hold C to raise the candle (the route raises it on the stairs) */
    if (route_raise >= 0 && !(held & PERIPHERAL_DIGITAL_C)) {
        _raise += (route_raise - _raise) / 4;
    } else {
        _raise += ((held & PERIPHERAL_DIGITAL_C) ? RAISE_RATE : -RAISE_RATE) * (int32_t)dt;
    }
    if (_raise < 0) _raise = 0; else if (_raise > 256) _raise = 256;
#ifdef HOLD_RAISE
    _raise = 256;                   /* test builds: the candle held up, the arm in view */
#endif
    _rs = (_raise * _raise * (768 - 2 * _raise)) >> 16;

    /* The candle's other powers, eased in and out (body frame, Q10: right, up, forward):
     * B pushes it forward (and a little left), Z holds it out to the right (just past the edge of the view), Y waves
     * it: up-left, then back and forth between top-right and lower-left while held. */
    {
        int32_t tr = 0, tu = 0, tf = 0;
        if (held & PERIPHERAL_DIGITAL_B) { tf += CANDLE_PUSH; tr -= CANDLE_PUSH_LEFT; }
        if (held & PERIPHERAL_DIGITAL_Z) tr += CANDLE_OUT;
        if (held & PERIPHERAL_DIGITAL_Y) {
            static const int16_t way[3][2] = { { -154, 194 }, { 72, 215 }, { -174, 10 } };   /* UL, TR, LL */
            _wave_t += dt;
            const uint32_t seg = _wave_t / WAVE_SEG;            /* 0: to UL, then TR, LL, TR, LL... */
            const int32_t f = (int32_t)(((_wave_t % WAVE_SEG) * 256) / WAVE_SEG);
            const int32_t e = (f * f * (768 - 2 * f)) >> 16;    /* smoothstep */
            const int16_t *from = seg == 0 ? way[0] : way[seg == 1 ? 0 : (seg & 1 ? 2 : 1)];
            const int16_t *to = seg == 0 ? way[0] : way[seg & 1 ? 1 : 2];
            const int32_t fx0 = seg == 0 ? 0 : from[0], fy0 = seg == 0 ? 0 : from[1];
            tr += fx0 + ((to[0] - fx0) * e) / 256;
            tu += fy0 + ((to[1] - fy0) * e) / 256;
        } else {
            _wave_t = 0;
        }
        _toff[0] += (tr - _toff[0]) / 4;
        _toff[1] += (tu - _toff[1]) / 4;
        _toff[2] += (tf - _toff[2]) / 4;
    }

    /* The arm is held still in view (as at the room's fixed -8 degree pitch), so it never swings
     * into the near plane when you look up the stairs; the flame's world position comes from the
     * same view-space pose, so light and arm agree. */
    const int32_t ff = ARM_FLAME_F_LO + ((ARM_FLAME_F_HI - ARM_FLAME_F_LO) * _rs) / 256 + _toff[2];
    const int32_t fr = ARM_FLAME_R_LO + ((ARM_FLAME_R_HI - ARM_FLAME_R_LO) * _rs) / 256 + _toff[0];
    const int32_t fy = CANDLE_H_LO - EYE_H + ((CANDLE_H_HI - CANDLE_H_LO) * _rs) / 256 + _toff[1];
    /* shadows: blend the low and raised visibility by how high the flame actually is */
    _rs_vis = ((fy - (CANDLE_H_LO - EYE_H)) * 256) / (CANDLE_H_HI - CANDLE_H_LO);
    if (_rs_vis < 0) _rs_vis = 0; else if (_rs_vis > 256) _rs_vis = 256;
    const int32_t vx = fr;
    const int32_t vy = (int32_t)(((int64_t)fy * ARM_PITCH_COS - (int64_t)ff * ARM_PITCH_SIN) >> 16);
    const int32_t vz = (int32_t)(((int64_t)fy * ARM_PITCH_SIN + (int64_t)ff * ARM_PITCH_COS) >> 16);
    _candle[0] = _cam_x + ((_m[0][0] * vx + _m[1][0] * vy + _m[2][0] * vz) >> 16);
    _candle[1] = _cam_y + ((_m[1][1] * vy + _m[2][1] * vz) >> 16);
    _candle[2] = _cam_z + ((_m[0][2] * vx + _m[1][2] * vy + _m[2][2] * vz) >> 16);

    static uint32_t seed = 12345;   /* flicker */
    seed = seed * 1103515245u + 12345u;
    _candle_i8 = _candle_out ? 0 : CANDLE_I8 - 20 + (int32_t)((seed >> 16) % 40);
}

/* ---------------------------------------------------------------- candle light */

static void
_decode_row(uint32_t row, uint32_t *out)
{
    const uint32_t *w = &level_cl_vis[level_cl_row_off[row]];
    const uint32_t *masks = w + LEVEL_CL_PRES_WORDS;
    for (uint32_t c = 0; c < LEVEL_CL_CHUNKS; c++) {
        if (w[c >> 5] & _bit[c & 31]) out[c] = *masks++;
        else out[c] = 0;
    }
}

static void
_prepare_candle(void)
{
    const uint32_t L = level_wp_level[_wp];
    const int16_t *g = &level_cl_grid[L * 4];
    const int32_t step = LEVEL_CL_STEP, nx = g[2], nz = g[3];
    int32_t gx = _candle[0] - g[0], gz = g[1] - _candle[2];   /* grid rows run north = -z */
    if (gx < 0) gx = 0;
    if (gz < 0) gz = 0;
    int32_t ix = gx / step, iz = gz / step;
    const int32_t mx = nx > 1 ? nx - 2 : 0, mz = nz > 1 ? nz - 2 : 0;
    if (ix > mx) ix = mx;
    if (iz > mz) iz = mz;
    int32_t fx = ((gx - ix * step) * 256) / step, fz = ((gz - iz * step) * 256) / step;
    if (fx > 256) fx = 256;
    if (fz > 256) fz = 256;
    if (nx == 1) fx = 0;
    if (nz == 1) fz = 0;
    const int32_t ix1 = nx > 1 ? ix + 1 : ix, iz1 = nz > 1 ? iz + 1 : iz;

    const int32_t cell = (int32_t)((L << 16) | (iz << 8) | ix);
    if (cell != _ccell) {
        _ccell = cell;
        if (++_ctag == 0) _ctag = 1;
        const uint16_t *tab = &level_cl_table[level_cl_table_off[L]];
        const uint32_t s[4] = { tab[iz * nx + ix], tab[iz * nx + ix1], tab[iz1 * nx + ix], tab[iz1 * nx + ix1] };
        for (uint32_t i = 0; i < 4; i++) {
            const uint32_t row = (level_cl_sbase[L] + s[i]) * 2;
            _decode_row(row, _cbits[i]);         /* low */
            _decode_row(row + 1, _cbits[4 + i]); /* raised */
        }
    }
    const uint32_t w[4] = {
        (uint32_t)((256 - fx) * (256 - fz)) >> 8, (uint32_t)(fx * (256 - fz)) >> 8,
        (uint32_t)((256 - fx) * fz) >> 8, (uint32_t)(fx * fz) >> 8 };
    const uint32_t wh = (uint32_t)_rs_vis, wl = 256 - wh;
    for (uint32_t i = 0; i < 4; i++) {
        _vis_w[0][i] = (w[i] * wl) >> 8;
        _vis_w[1][i] = (w[i] * wh) >> 8;
    }
    _vis_layers = (wl != 0 ? 1u : 0u) | (wh != 0 ? 2u : 0u);
    for (uint32_t l = 0; l < 2; l++)
        for (uint32_t b = 0; b < 16; b++)       /* a lit sample counts 3 (the room's 2-bit scale) */
            _vis_sum[l][b] = (uint16_t)(3 * (((b & 1) ? _vis_w[l][0] : 0) + ((b & 2) ? _vis_w[l][1] : 0) +
                                             ((b & 4) ? _vis_w[l][2] : 0) + ((b & 8) ? _vis_w[l][3] : 0)));
}

static __attribute__((noinline)) void
_vpk_fill(vtx_t *t, uint32_t v)
{
    const uint32_t c = v >> 5, m = _bit[v & 31];
    uint32_t b = 0;
    for (uint32_t i = 0; i < 8; i++)
        if (_cbits[i][c] & m) b |= 1u << i;
    t->vpk = (uint8_t)b;
    t->vtag = _ctag;
}

/* Candle light arriving at vertex v (Q12, before colour). */
static inline __attribute__((always_inline)) uint32_t
_candle_at(vtx_t *t, uint32_t v)
{
    const int32_t ndotv = _face_nd[level_vert_face[v]];
    if (ndotv <= 0) return 0;
    if (t->vtag != _ctag) _vpk_fill(t, v);
    uint32_t vis = 0;
    if (_vis_layers & 1) vis = _vis_sum[0][t->vpk & 15];
    if (_vis_layers & 2) vis += _vis_sum[1][t->vpk >> 4];
#ifdef TEST_NO_SHADOW
    vis = 768;                              /* test builds: the candle unshadowed */
#endif
    if (vis == 0) return 0;
    const int16_t *p = &level_vert_pos[v * 3];
    const int32_t dx = _candle[0] - p[0], dy = _candle[1] - p[1], dz = _candle[2] - p[2];
    uint32_t idx = (uint32_t)(dx * dx + dy * dy + dz * dz) >> 14;
    if (idx >= LEVEL_FALLOFF_SIZE) idx = LEVEL_FALLOFF_SIZE - 1;
    const uint32_t e = (uint32_t)(((int64_t)((_candle_i8 * ndotv) << 9) *
                                   (level_falloff[idx] << 1)) >> 32);
    return (((e * vis) >> 8) * 85u) >> 8;   /* x vis/768 */
}

/* the fire's light at a vertex: baked per vertex at intensity 256 (level_vert_fire: cos / d^2 as
 * the candle's, unshadowed, out through the opening), scaled by its flicker */
static inline uint32_t
_fire_at(uint32_t v)
{
    return ((uint32_t)_fire_i8 * level_vert_fire[v]) >> 8;
}

/* the ghost's blue light at a vertex: cos / d^2 as the candle's, unshadowed, within 3.5 m */
static inline uint32_t
_ghost_at(uint32_t v)
{
    const int16_t *p = &level_vert_pos[v * 3];
    const int32_t dx = _gpos[0] - p[0], dy = _gpos[1] - p[1], dz = _gpos[2] - p[2];
    if (dx > 3584 || dx < -3584 || dz > 3584 || dz < -3584 || dy > 3584 || dy < -3584) return 0;
    const int32_t nd = _face_gnd[level_vert_face[v]];
    if (nd <= 0) return 0;
    const uint32_t idx = (uint32_t)(dx * dx + dy * dy + dz * dz) >> 14;
    if (idx >= LEVEL_FALLOFF_SIZE) return 0;
    return (uint32_t)(((int64_t)((_ghost_i8 * nd) << 9) * (level_falloff[idx] << 1)) >> 32);
}

__attribute__((noinline)) static void
_light_needed(ctx_t *x)
{
    static const uint16_t recip[5] = { 0, 256 * BOUNCE_GAIN / 256, 128 * BOUNCE_GAIN / 256,
                                       85 * BOUNCE_GAIN / 256, 64 * BOUNCE_GAIN / 256 };
    const uint32_t c0 = _candle_col[0], c1 = _candle_col[1], c2 = _candle_col[2];
    const uint32_t a0 = _ambient[0], a1 = _ambient[1], a2 = _ambient[2];
    const int16_t * const ind = _bp_indirect;
    for (uint32_t n = 0; n < x->n_need; n++) {
        const uint32_t v = x->need[n];
        vtx_t * const t = &_v[v];
#ifdef TEST_NO_DIRECT
        const uint32_t e = 0;                   /* test builds: the candle's light only by its bounce */
#else
        const uint32_t e = _candle_at(t, v);
#endif
        const uint32_t ef = _fire_on ? _fire_at(v) : 0;
        const uint32_t eg = _ghost_on ? _ghost_at(v) : 0;
        /* bounce: the average of the patches this vertex reads (up to 4) */
        uint32_t b0 = 0, b1 = 0, b2 = 0, nb = 0;
        const uint16_t *bp = &level_vert_bp[v * 4];
        for (; nb < 4 && bp[nb] != 0xFFFF; nb++) {
            const int16_t *pi = &ind[bp[nb] * 3];
            b0 += (uint16_t)pi[0]; b1 += (uint16_t)pi[1]; b2 += (uint16_t)pi[2];
        }
        const uint32_t rc = recip[nb];
        uint32_t l0 = ((e * c0) >> 8) + a0 + ((b0 * rc) >> 8) + ((ef * _fire_col[0]) >> 8) + ((eg * _ghost_col[0]) >> 8);
        uint32_t l1 = ((e * c1) >> 8) + a1 + ((b1 * rc) >> 8) + ((ef * _fire_col[1]) >> 8) + ((eg * _ghost_col[1]) >> 8);
        uint32_t l2 = ((e * c2) >> 8) + a2 + ((b2 * rc) >> 8) + ((ef * _fire_col[2]) >> 8) + ((eg * _ghost_col[2]) >> 8);
        if (l0 > 32767) l0 = 32767;
        if (l1 > 32767) l1 = 32767;
        if (l2 > 32767) l2 = 32767;
        t->scale[0] = _scale_lut[l0 >> 4];
        t->scale[1] = _scale_lut[l1 >> 4];
        t->scale[2] = _scale_lut[l2 >> 4];
    }
}

/* ---------------------------------------------------------------- geometry */

/* Portal culling: from the room you're in, follow the openings you can see; each room reached gets
 * the part of the screen you see it through (the opening's box projected, cut by the way in), as
 * four planes through the eye. A face outside your room is drawn only if it's in a room reached and
 * inside that room's planes. */
static uint32_t _rooms_reached;
static int32_t _room_planes[LEVEL_NUM_ROOMS][4][6];
static uint32_t _n_rooms;

static void
_room_planes_set(uint32_t room, const int32_t *rect, const int32_t *r, const int32_t *u, const int32_t *w)
{
    /* rect: x0, x1, y0, y1 in centred screen pixels (y down); planes as the frustum's, Q16 / 2048 */
    int32_t (*pl)[6] = _room_planes[room];
    for (uint32_t k = 0; k < 3; k++) {
        pl[0][k] = (FOCAL * r[k] - rect[0] * w[k]) / 2048;      /* sx >= x0 */
        pl[1][k] = (-FOCAL * r[k] + rect[1] * w[k]) / 2048;     /* sx <= x1 */
        pl[2][k] = (-FOCAL * u[k] - rect[2] * w[k]) / 2048;     /* sy >= y0 */
        pl[3][k] = (FOCAL * u[k] + rect[3] * w[k]) / 2048;      /* sy <= y1 */
    }
    for (uint32_t i = 0; i < 4; i++)
        for (uint32_t k = 0; k < 3; k++) pl[i][3 + k] = pl[i][k] < 0 ? -pl[i][k] : pl[i][k];
}

static void
_portals(const int32_t *r, const int32_t *u, const int32_t *w)
{
    int32_t rect[LEVEL_NUM_ROOMS][4];
    uint32_t stack[LEVEL_NUM_ROOMS], from[LEVEL_NUM_ROOMS], sp = 0;
    const uint32_t r0 = level_wp_room[_wp];
    _rooms_reached = 1u << r0;
    _n_rooms = 1;
    rect[r0][0] = -SCREEN_W / 2; rect[r0][1] = SCREEN_W / 2; rect[r0][2] = -SCREEN_H / 2; rect[r0][3] = SCREEN_H / 2;
    stack[sp] = r0; from[sp++] = 0xFF;
    while (sp > 0) {
        sp--;
        const uint32_t room = stack[sp], via = from[sp];
        for (uint32_t pi = 0; pi < LEVEL_NUM_PORTALS; pi++) {
            const int16_t *p = &level_portal[pi * 8];
            if (pi == via) continue;
            uint32_t other;
            if ((uint32_t)p[0] == room) other = (uint32_t)p[1];
            else if ((uint32_t)p[1] == room) other = (uint32_t)p[0];
            else continue;
            if (_rooms_reached & (1u << other)) continue;      /* the rooms form a tree: once each */
            /* the opening's box on the screen */
            int32_t x0 = 32767, x1 = -32767, y0 = 32767, y1 = -32767;
            bool behind = false;
            for (uint32_t c = 0; c < 8; c++) {
                const int32_t dx = p[2 + ((c & 1) ? 3 : 0)] - _cam_x;
                const int32_t dy = p[3 + ((c & 2) ? 3 : 0)] - _cam_y;
                const int32_t dz = p[4 + ((c & 4) ? 3 : 0)] - _cam_z;
                const int32_t vx = (r[0] * dx + r[2] * dz) >> 16;
                const int32_t vy = (u[0] * dx + u[1] * dy + u[2] * dz) >> 16;
                const int32_t vz = (w[0] * dx + w[1] * dy + w[2] * dz) >> 16;
                if (vz < NEAR_Z) { behind = true; break; }
                const int32_t sx = (FOCAL * vx) / vz, sy = -(FOCAL * vy) / vz;
                if (sx < x0) x0 = sx;
                if (sx > x1) x1 = sx;
                if (sy < y0) y0 = sy;
                if (sy > y1) y1 = sy;
            }
            int32_t *rr = rect[other];
            const int32_t *pr = rect[room];
            if (behind) {                                      /* you're in or by the opening */
                rr[0] = pr[0]; rr[1] = pr[1]; rr[2] = pr[2]; rr[3] = pr[3];
            } else {
                rr[0] = x0 > pr[0] ? x0 - 1 : pr[0];
                rr[1] = x1 < pr[1] ? x1 + 1 : pr[1];
                rr[2] = y0 > pr[2] ? y0 - 1 : pr[2];
                rr[3] = y1 < pr[3] ? y1 + 1 : pr[3];
                if (rr[0] >= rr[1] || rr[2] >= rr[3]) continue; /* not seen through this way */
            }
            _rooms_reached |= 1u << other;
            _n_rooms++;
            _room_planes_set(other, rr, r, u, w);
            stack[sp] = other; from[sp++] = pi;
        }
    }
}

/* Once a frame, on the master before the slave starts: the view frustum's planes in world space,
 * the rooms seen through the openings, this frame's half of the gouraud tables. */
static void
_frame_setup(void)
{
    const int32_t m00 = _m[0][0], m02 = _m[0][2];
    const int32_t m10 = _m[1][0], m11 = _m[1][1], m12 = _m[1][2];
    const int32_t m20 = _m[2][0], m21 = _m[2][1], m22 = _m[2][2];
    {
        const int32_t r[3] = { m00, 0, m02 }, u[3] = { m10, m11, m12 }, w[3] = { m20, m21, m22 };
        for (uint32_t k = 0; k < 3; k++) {
            _planes[0][k] = w[k] / 64;
            _planes[1][k] = (FOCAL * r[k] + (SCREEN_W / 2) * w[k]) / 2048;
            _planes[2][k] = (-FOCAL * r[k] + (SCREEN_W / 2) * w[k]) / 2048;
            _planes[3][k] = (-FOCAL * u[k] + (SCREEN_H / 2) * w[k]) / 2048;
            _planes[4][k] = (FOCAL * u[k] + (SCREEN_H / 2) * w[k]) / 2048;
        }
        for (uint32_t pl = 0; pl < 5; pl++) {
            for (uint32_t k = 0; k < 3; k++) _planes[pl][3 + k] = _planes[pl][k] < 0 ? -_planes[pl][k] : _planes[pl][k];
            _planes[pl][6] = 0;
            _planes[pl][7] = 0;
        }
        _planes[0][6] = NEAR_Z * 1024;
        _planes[0][7] = (NEAR_Z + 64) * 1024;
        _portals(r, u, w);
    }
    _gouraud_half ^= 1;
    _grda0 = ((((uintptr_t)_vram.gouraud_base) >> 3) & 0xFFFF) + (_gouraud_half ? 1024 : 0);
}

__attribute__((noinline)) static void
_transform(uint32_t cpu)
{
    const int32_t cx = _cam_x, cy = _cam_y, cz = _cam_z;
    const int32_t m00 = _m[0][0], m02 = _m[0][2];
    const int32_t m10 = _m[1][0], m11 = _m[1][1], m12 = _m[1][2];
    const int32_t m20 = _m[2][0], m21 = _m[2][1], m22 = _m[2][2];
    const uint32_t here = 1u << level_wp_room[_wp];

    const uint32_t *pvs = &level_pvs[_wp * LEVEL_PVS_WORDS];
    const uint8_t * const fcpu = level_face_cpu;
    const bool hide_glass = *(volatile uint8_t *)(CPU_CACHE_THROUGH | (uintptr_t)&_hide_glass);
    for (uint32_t f = 0; f < NF; f++) {
        if (fcpu[f] != cpu) continue;            /* the other CPU's face */
        _face_front[f] = 0;
        if ((pvs[f >> 5] & _bit[f & 31]) == 0) continue;
        const int16_t *n = &level_face_n[f * 3];
        const int32_t d = level_face_d[f];
        if (((n[0] * cx + n[1] * cy + n[2] * cz) >> 14) <= d) continue;   /* facing away */
        if (hide_glass) {                        /* the panes, while the phantoms pass beyond them */
            bool g = false;
            for (uint32_t w = 0; w < LEVEL_NUM_WIN; w++) g |= level_win_face[w] == f;
            if (g) continue;
        }
        _face_nd[f] = ((n[0] * _candle[0] + n[1] * _candle[1] + n[2] * _candle[2]) >> 14) - d;
        if (_ghost_on) _face_gnd[f] = ((n[0] * _gpos[0] + n[1] * _gpos[1] + n[2] * _gpos[2]) >> 14) - d;

        const int16_t *fc = _face_c[f], *fh = _face_h[f];
        const int32_t dx = fc[0] - cx, dy = fc[1] - cy, dz = fc[2] - cz;
        const int32_t hx = fh[0], hy = fh[1], hz = fh[2];
        bool out = false, inside = true;
        for (uint32_t k = 0; k < 5; k++) {
            const int32_t *pl = _planes[k];
            const int32_t nd = pl[0] * dx + pl[1] * dy + pl[2] * dz, nh = pl[3] * hx + pl[4] * hy + pl[5] * hz;
            if (nd + nh < pl[6]) { out = true; break; }
            if (nd - nh < pl[7]) inside = false;
        }
        if (out) continue;
        {   /* outside your room: only where it's seen through the openings */
            const uint32_t fr = level_face_rooms[f];
            if ((fr & here) == 0) {
                uint32_t m = fr & _rooms_reached;
                bool seen = false;
                while (m != 0 && !seen) {
                    const int32_t (*rp)[6] = _room_planes[__builtin_ctz(m)];
                    m &= m - 1;
                    seen = true;
                    for (uint32_t k = 0; k < 4; k++) {
                        const int32_t *pl = rp[k];
                        if (pl[0] * dx + pl[1] * dy + pl[2] * dz + pl[3] * hx + pl[4] * hy + pl[5] * hz < 0) {
                            seen = false;
                            break;
                        }
                    }
                }
                if (!seen) continue;
            }
        }
        _face_front[f] = inside ? 2 : 1;

        /* the face's vertices are a grid, row by row: transform the first row and column only */
        const uint32_t v0 = level_face_vert_start[f];
        const uint32_t nu1 = level_face_nu[f] + 1u, nv1 = level_face_nv[f] + 1u;
        int32_t rx[LEVEL_MAX_GRID], ry[LEVEL_MAX_GRID], rz[LEVEL_MAX_GRID];
        const int16_t *p = &level_vert_pos[v0 * 3];
        for (uint32_t iu = 0; iu < nu1; iu++, p += 3) {
            const int32_t ddx = p[0] - cx, ddy = p[1] - cy, ddz = p[2] - cz;
            rx[iu] = (m00 * ddx + m02 * ddz) >> 16;
            ry[iu] = (m10 * ddx + m11 * ddy + m12 * ddz) >> 16;
            rz[iu] = (m20 * ddx + m21 * ddy + m22 * ddz) >> 16;
        }
        vtx_t *t = &_v[v0];
        int32_t ox = 0, oy = 0, oz = 0;
        for (uint32_t iv = 0; iv < nv1; iv++) {
            if (iv != 0) {
                const int16_t *q = &level_vert_pos[(v0 + iv * nu1) * 3];
                const int32_t ddx = q[0] - cx, ddy = q[1] - cy, ddz = q[2] - cz;
                ox = ((m00 * ddx + m02 * ddz) >> 16) - rx[0];
                oy = ((m10 * ddx + m11 * ddy + m12 * ddz) >> 16) - ry[0];
                oz = ((m20 * ddx + m21 * ddy + m22 * ddz) >> 16) - rz[0];
            }
            for (uint32_t iu = 0; iu < nu1; iu++, t++) {
                const int32_t z = rz[iu] + oz;
                t->z = z;
                if (z < NEAR_Z) continue;
                cpu_divu_32_32_set(FOCAL << 16, (uint32_t)z);
                const int32_t x = rx[iu] + ox, y = ry[iu] + oy;
                const int32_t inv = (int32_t)cpu_divu_quotient_get();
                int32_t sx = (x * inv) >> 16, sy = -((y * inv) >> 16);
                if (sx > COORD_LIMIT) sx = COORD_LIMIT; else if (sx < -COORD_LIMIT) sx = -COORD_LIMIT;
                if (sy > COORD_LIMIT) sy = COORD_LIMIT; else if (sy < -COORD_LIMIT) sy = -COORD_LIMIT;
                t->sxy = ((uint32_t)(uint16_t)sx << 16) | (uint16_t)sy;
            }
        }
    }
}


#define QV_NEAR 0x8000

/* Trim (skirting, rails, frames) sorts with the wall quad it's fixed to, one bucket nearer, so it's
 * drawn just after that wall and never over anything in front of it. */
static inline uint32_t
_trim_zsum(uint32_t q, uint32_t own)
{
    const uint32_t mo = level_quad_mount[q];
    if (mo != 0xFFFF) {
        /* a wall mount: after every wall quad it touches (the nearest of them) */
        const uint16_t *e = &level_mount_parents[mo];
        int32_t best = 0x7FFFFFFF;
        /* (bit 15: a window's sash, on its glass: a bucket nearer again, so it's drawn over the
         * candle's reflection in the pane, a bucket in front of the glass) */
        const uint32_t step = e[0] & 0x8000 ? 2 * TRIM_STEP : TRIM_STEP;
        for (uint32_t k = 1; k <= (e[0] & 0x7FFFu); k++) {
            const uint16_t *pv = &level_quad_verts[e[k] * 4];
            if (!_face_front[level_vert_face[pv[0]]]) continue;
            /* by its nearest corner (x4, as a sum): a near wall quad is split into pieces, each
             * sorted by its own depth, and the picture must come after all of them */
            int32_t z = _v[pv[0]].z;
            for (uint32_t c = 1; c < 4; c++) if (_v[pv[c]].z < z) z = _v[pv[c]].z;
            z *= 4;
            if (z < best) best = z;
        }
        if (best == 0x7FFFFFFF) {
            if (!(e[0] & 0x8000)) return own;
            /* a sash whose glass isn't drawn (hidden while the phantoms pass, and after): by its own
             * nearest corner instead, in the glass's plane, so still over the reflection */
            const uint16_t *pv = &level_quad_verts[q * 4];
            int32_t z = _v[pv[0]].z;
            for (uint32_t c = 1; c < 4; c++) if (_v[pv[c]].z < z) z = _v[pv[c]].z;
            best = z * 4;
        }
        if (best <= (int32_t)step) return 0;
        return (uint32_t)best - step;
    }
    const uint32_t pq = level_quad_parent[q];
    if (pq == 0xFFFF) return own;
    const uint16_t *pv = &level_quad_verts[pq * 4];
    if (!_face_front[level_vert_face[pv[0]]]) return own;   /* its wall wasn't transformed this frame */
    const int32_t z = _v[pv[0]].z + _v[pv[1]].z + _v[pv[2]].z + _v[pv[3]].z;
    if (z <= (int32_t)TRIM_STEP) return 0;
    return (uint32_t)z - TRIM_STEP;
}

/* An open door leaf (level_quad_trim 2) sorts by its nearest corner: it stands at an angle in front
 * of the wall it's opened against, and by their middles that wall's quads can come out nearer than
 * the leaf (they fought near the hinge). */
static inline uint32_t
_near_zsum(uint32_t q)
{
    const uint16_t *qv = &level_quad_verts[q * 4];
    int32_t z = _v[qv[0]].z;
    for (uint32_t i = 1; i < 4; i++) if (_v[qv[i]].z < z) z = _v[qv[i]].z;
    return z > 0 ? (uint32_t)z * 4 : 0;
}

/* A quad across the near plane: is it wholly outside one side of the view? The side planes pass
 * through the eye, so the test holds for corners behind it too. */
static bool
_quad_outside(const uint16_t *qv)
{
    uint32_t out_l = 0, out_r = 0, out_t = 0, out_b = 0;
    for (uint32_t i = 0; i < 4; i++) {
        const int16_t *p = &level_vert_pos[qv[i] * 3];
        const int32_t dx = p[0] - _cam_x, dy = p[1] - _cam_y, dz = p[2] - _cam_z;
        const int32_t x = (_m[0][0] * dx + _m[0][2] * dz) >> 16;
        const int32_t y = (_m[1][0] * dx + _m[1][1] * dy + _m[1][2] * dz) >> 16;
        const int32_t z = _v[qv[i]].z;
        out_l += x * FOCAL < -z * (SCREEN_W / 2);
        out_r += x * FOCAL > z * (SCREEN_W / 2);
        out_t += y * FOCAL > z * (SCREEN_H / 2);
        out_b += y * FOCAL < -z * (SCREEN_H / 2);
    }
    return out_l == 4 || out_r == 4 || out_t == 4 || out_b == 4;
}
#ifdef TEST_TINT
/* test builds: every quad's gouraud replaced by a flat colour, to show how the scene is made:
 * 1 which CPU builds it, 2 each quad, 3 its bounce patch, 4 its patch's cluster, 5 its depth bucket */
static void
_test_tint(const ctx_t *x, uint32_t q, uint32_t bk, uint32_t *gw)
{
    uint32_t r = 16, g = 16, b = 16;
    if (TEST_TINT == 1) {
        if (x == &_ctx[0]) { r = 26; g = 14; b = 8; } else { r = 8; g = 14; b = 26; }
    } else if (TEST_TINT == 5) {
        const uint32_t t = bk / 3 > 31 ? 31 : bk / 3;
        r = 31 - t; g = 31 - t > 8 ? 12 : 8; b = t;
    } else {
        uint32_t id = q;
        if (TEST_TINT >= 3) {
            id = level_vert_bp[level_quad_verts[q * 4] * 4];
            if (id == 0xFFFF) { gw[0] = gw[1] = 0x80008000u | (4u << 26) | (4u << 21) | (4u << 16) | (4u << 10) | (4u << 5) | 4u; return; }
            if (TEST_TINT == 4) id = level_bp_cluster[id];
        }
        const uint32_t h = (id + 1) * 2654435761u;
        r = 6 + ((h >> 8) % 22); g = 6 + ((h >> 16) % 22); b = 6 + ((h >> 24) % 22);
    }
    const uint32_t c = 0x8000u | (b << 10) | (g << 5) | r;
    gw[0] = gw[1] = (c << 16) | c;
}
#endif

/* This CPU's share: cull its faces' quads, light their vertices, write their commands into its
 * slots and its depth buckets. Returns where its commands end. */
__attribute__((noinline)) static uint32_t
_build_quads(ctx_t *x)
{
    const uint16_t tag = _frame_tag;
    uint32_t nq = 0, nn = 0;

    /* 1. cull, and gather the vertices the surviving quads need */
    const uint8_t * const fcpu = level_face_cpu;
    for (uint32_t f = 0; f < NF && nq < MAXQ_HALF; f++) {
        if (fcpu[f] != x->cpu || !_face_front[f]) continue;
        if (_face_front[f] == 2) {
            const uint32_t q1 = level_face_quad_start[f + 1];
            for (uint32_t q = level_face_quad_start[f]; q < q1 && nq < MAXQ_HALF; q++) x->vq[nq++] = (uint16_t)q;
            for (uint32_t v = level_face_vert_start[f]; v < level_face_vert_start[f + 1]; v++) {
                _v[v].lit = tag;
                x->need[nn++] = (uint16_t)v;
            }
            continue;
        }
        const uint16_t *qv = &level_quad_verts[level_face_quad_start[f] * 4];
        for (uint32_t q = level_face_quad_start[f]; q < level_face_quad_start[f + 1] && nq < MAXQ_HALF; q++, qv += 4) {
            vtx_t * const a = &_v[qv[0]], * const b = &_v[qv[1]], * const c = &_v[qv[2]], * const d = &_v[qv[3]];
            const uint32_t behind = (a->z < NEAR_Z) + (b->z < NEAR_Z) + (c->z < NEAR_Z) + (d->z < NEAR_Z);
            if (behind == 4) continue;
            if (behind == 0) {
                if ((a->sx < -SCREEN_W / 2 && b->sx < -SCREEN_W / 2 && c->sx < -SCREEN_W / 2 && d->sx < -SCREEN_W / 2) ||
                    (a->sx > SCREEN_W / 2 && b->sx > SCREEN_W / 2 && c->sx > SCREEN_W / 2 && d->sx > SCREEN_W / 2) ||
                    (a->sy < -SCREEN_H / 2 && b->sy < -SCREEN_H / 2 && c->sy < -SCREEN_H / 2 && d->sy < -SCREEN_H / 2) ||
                    (a->sy > SCREEN_H / 2 && b->sy > SCREEN_H / 2 && c->sy > SCREEN_H / 2 && d->sy > SCREEN_H / 2))
                    continue;
    #ifdef SKIPBIG
                {
                    int32_t x0 = a->sx, x1 = a->sx;
                    const vtx_t *cs[3] = { b, c, d };
                    for (uint32_t k = 0; k < 3; k++) { if (cs[k]->sx < x0) x0 = cs[k]->sx; if (cs[k]->sx > x1) x1 = cs[k]->sx; }
                    if (x1 - x0 > 400) continue;
                }
#endif
                x->vq[nq++] = (uint16_t)q;
            } else {
#ifdef SKIPBIG
                continue;
#endif
                if (_quad_outside(qv)) continue;      /* across the near plane but out of view */
                x->vq[nq++] = (uint16_t)(q | QV_NEAR);
            }
            if (a->lit != tag) { a->lit = tag; x->need[nn++] = qv[0]; }
            if (b->lit != tag) { b->lit = tag; x->need[nn++] = qv[1]; }
            if (c->lit != tag) { c->lit = tag; x->need[nn++] = qv[2]; }
            if (d->lit != tag) { d->lit = tag; x->need[nn++] = qv[3]; }
        }
    }

    /* 2. light the gathered vertices */
    x->n_need = nn;
    _light_needed(x);

    /* 3. VDP1 commands + gouraud tables, straight into their slots; depth buckets. A quad that's
     * near the camera or big on screen is drawn as pieces (see _split_quad). */
    for (uint32_t b = 0; b < NBUCKETS; b++) x->bucket_head[b] = 0xFFFF;
    const uint8_t * const colours = _double ? _qcol2 : level_quad_colour;
    uint32_t ns = x->base;                            /* the next command slot */
    x->n_split = x->n_splitnear = x->n_pieces = 0;
    for (uint32_t n = 0; n < nq && ns < x->end; n++) {
        const uint32_t q = x->vq[n] & ~QV_NEAR;
        const uint16_t *qv = &level_quad_verts[q * 4];
        const uint8_t *m = &colours[q * 3];
        const vtx_t *a = &_v[qv[0]], *b = &_v[qv[1]], *c = &_v[qv[2]], *d = &_v[qv[3]];
        bool split = (x->vq[n] & QV_NEAR) != 0;
        int32_t bw = 0, bh = 0;                       /* screen size (unknown for near quads) */
        if (!split) {
            int32_t x0 = a->sx, x1 = a->sx, y0 = a->sy, y1 = a->sy;
            const vtx_t *cs[3] = { b, c, d };
            for (uint32_t k = 0; k < 3; k++) {
                if (cs[k]->sx < x0) x0 = cs[k]->sx; else if (cs[k]->sx > x1) x1 = cs[k]->sx;
                if (cs[k]->sy < y0) y0 = cs[k]->sy; else if (cs[k]->sy > y1) y1 = cs[k]->sy;
            }
            bw = x1 - x0;
            bh = y1 - y0;
            split = (bw > SPLIT_PX) || (bh > SPLIT_PX);
        }
        if (split && ns + 4 < x->end) {
            const uint32_t before = ns;
            x->n_split++;
            if (bw == 0) x->n_splitnear++;
            ns = _split_quad(x, q, m, ns, bw, bh);
            x->n_pieces += ns - before;
            continue;
        }
        if (x->vq[n] & QV_NEAR) continue;               /* no room left to split it: skip */
        uint32_t *cw = (uint32_t *)&_cmdt_list->cmdts[ORDER_FIRST_QUAD + ns];
        uint32_t *gw = (uint32_t *)&_gouraud[ns];
        const uint8_t *g0 = _g_lut[m[0]], *g1 = _g_lut[m[1]], *g2 = _g_lut[m[2]];
        const uint32_t tw = level_quad_tex[q];
        if (tw != 0xFFFFFFFFu) {
            cw[0] = (_w_tex_ctrl | VDP1_CMDT_LINK_TYPE_JUMP_ASSIGN) << 16;
            cw[1] = _tex_mode_word(q);
            cw[2] = tw + (_tex_srca0 << 16);
        } else {
            cw[0] = (_w_poly_ctrl | VDP1_CMDT_LINK_TYPE_JUMP_ASSIGN) << 16;
            cw[1] = (_w_poly_pmod << 16) | 0x8000u | ((uint32_t)m[2] << 10) | ((uint32_t)m[1] << 5) | m[0];
            cw[2] = 0;
        }
        cw[7] = (_grda0 + ns) << 16;
        cw[3] = a->sxy; cw[4] = b->sxy; cw[5] = c->sxy; cw[6] = d->sxy;
#define GC(t) (0x8000u | ((uint32_t)g2[(t)->scale[2]] << 10) | ((uint32_t)g1[(t)->scale[1]] << 5) | g0[(t)->scale[0]])
        gw[0] = (GC(a) << 16) | GC(b);
        gw[1] = (GC(c) << 16) | GC(d);
#undef GC
        uint32_t zsum = (uint32_t)(a->z + b->z + c->z + d->z);
        if (level_quad_trim[q] == 1) zsum = _trim_zsum(q, zsum);   /* just after the wall it's fixed to */
        else if (level_quad_trim[q] == 2) zsum = _near_zsum(q);
        uint32_t bk = zsum >> (2 + BUCKET_SHIFT);
        if (bk >= NBUCKETS) bk = NBUCKETS - 1;
#ifdef TEST_TINT
        _test_tint(x, q, bk, gw);
#endif
        _qnext[ns] = x->bucket_head[bk];
        x->bucket_head[bk] = (uint16_t)ns;
        ns++;
    }
    return ns;
}

/* A quad near the camera or big on screen, drawn as a grid of pieces: one per 8-texel column
 * (from the texture's column copies) by bands of rows, each placed exactly in view space. Pieces
 * off screen are dropped, and the near plane is handled per piece, so the VDP1 never plots a
 * huge, mostly off-screen polygon (it pays for every pixel, on screen or not). */
static uint32_t
_split_quad(ctx_t *x, uint32_t q, const uint8_t *m, uint32_t ns, int32_t bw, int32_t bh)
{
    const uint16_t *qv = &level_quad_verts[q * 4];
    const uint32_t tw = level_quad_tex[q], cwd = level_quad_col[q];
    const bool textured = tw != 0xFFFFFFFFu;
    uint32_t cwd_use = cwd;                           /* the column copies, only when splitting columns */
    const uint32_t W = textured ? ((tw >> 8) & 0x3F) * 8 : 0, H = textured ? (tw & 0xFF) : 0;
    /* pieces of about PIECE_PX; a quad across the near plane (bw = 0) gets the finest split */
    const bool near = bw == 0;
    uint32_t want_c = near ? 4 : (uint32_t)(bw / PIECE_PX) + 1;
    uint32_t want_b = near ? 4 : (uint32_t)(bh / PIECE_PX) + 1;
    if (want_b > SPLIT_BANDS) want_b = SPLIT_BANDS;
    uint32_t nc, nb;
    const bool lut = level_quad_pal[q] != 0xFF;
    if (textured) {
        nc = (cwd && want_c > 1) ? W / (lut ? 16 : 8) : 1;   /* columns of 8 bytes: 8 texels, or 16 at 4-bit */
        if (nc == 1) cwd_use = 0;
        nb = H < want_b ? H : want_b;
    } else {
        nc = want_c > SPLIT_FLAT ? SPLIT_FLAT : want_c;
        nb = want_b > SPLIT_FLAT ? SPLIT_FLAT : want_b;
    }
    if (nb < 1) nb = 1;
    /* corners in view space (A, B, C, D = (0,0), (1,0), (1,1), (0,1) in u, v) */
    int32_t cv[4][3];
    for (uint32_t i = 0; i < 4; i++) {
        const int16_t *p = &level_vert_pos[qv[i] * 3];
        const int32_t dx = p[0] - _cam_x, dy = p[1] - _cam_y, dz = p[2] - _cam_z;
        cv[i][0] = (_m[0][0] * dx + _m[0][2] * dz) >> 16;
        cv[i][1] = (_m[1][0] * dx + _m[1][1] * dy + _m[1][2] * dz) >> 16;
        cv[i][2] = (_m[2][0] * dx + _m[2][1] * dy + _m[2][2] * dz) >> 16;
    }
    const uint8_t *s0 = _v[qv[0]].scale, *s1 = _v[qv[1]].scale, *s2 = _v[qv[2]].scale, *s3 = _v[qv[3]].scale;
    /* grid points: view position, screen position, light scale */
    int32_t (* const gx)[SPLIT_MAX + 1] = x->gx, (* const gy)[SPLIT_MAX + 1] = x->gy, (* const gz)[SPLIT_MAX + 1] = x->gz;
    int16_t (* const px)[SPLIT_MAX + 1] = x->px, (* const py)[SPLIT_MAX + 1] = x->py;
    uint8_t (* const gs)[SPLIT_MAX + 1][3] = x->gs;
    uint32_t rows[SPLIT_MAX + 1];
    for (uint32_t j = 0; j <= nb; j++) rows[j] = textured ? (H * j) / nb : j;
    for (uint32_t j = 0; j <= nb; j++) {
        const int32_t v = textured ? (int32_t)((rows[j] * 256) / H) : (int32_t)((j * 256) / nb);   /* Q8 */
        for (uint32_t i = 0; i <= nc; i++) {
            const int32_t u = (int32_t)((i * 256) / nc);
            for (uint32_t k = 0; k < 3; k++) {
                /* planar quad: P = A + (B - A) u + (D - A) v */
                const int32_t val = cv[0][k] + (((cv[1][k] - cv[0][k]) * u + (cv[3][k] - cv[0][k]) * v) / 256);
                if (k == 0) gx[j][i] = val; else if (k == 1) gy[j][i] = val; else gz[j][i] = val;
            }
            const int32_t z = gz[j][i];
            if (z >= NEAR_Z) {
                cpu_divu_32_32_set(FOCAL << 16, (uint32_t)z);
                const int32_t inv = (int32_t)cpu_divu_quotient_get();
                px[j][i] = _clampc((gx[j][i] * inv) >> 16);
                py[j][i] = _clampc(-((gy[j][i] * inv) >> 16));
            }
            for (uint32_t k = 0; k < 3; k++) {
                const int32_t top = s0[k] + (((int32_t)s1[k] - s0[k]) * u) / 256;
                const int32_t bot = s3[k] + (((int32_t)s2[k] - s3[k]) * u) / 256;
                gs[j][i][k] = (uint8_t)(top + ((bot - top) * v) / 256);
            }
        }
    }
    for (uint32_t j = 0; j < nb; j++) {
        for (uint32_t i = 0; i < nc && ns < x->end; i++) {
            const uint32_t ci[4] = { i, i + 1, i + 1, i }, cj[4] = { j, j, j + 1, j + 1 };
            uint32_t behind = 0;
            for (uint32_t k = 0; k < 4; k++) behind += gz[cj[k]][ci[k]] < NEAR_Z;
            if (behind == 4) continue;
            int16_t sx[4], sy[4];
            uint8_t sc[4][3];
            int32_t zsum = 0;
            for (uint32_t k = 0; k < 4; k++) {
                const uint32_t a = cj[k], b = ci[k];
                if (gz[a][b] >= NEAR_Z) {
                    sx[k] = px[a][b];
                    sy[k] = py[a][b];
                    sc[k][0] = gs[a][b][0]; sc[k][1] = gs[a][b][1]; sc[k][2] = gs[a][b][2];
                    zsum += gz[a][b];
                } else {
                    /* behind the near plane: slide along a piece edge towards a corner in front */
                    uint32_t w = (k + 1) & 3;
                    if (gz[cj[w]][ci[w]] < NEAR_Z) w = (k + 3) & 3;
                    if (gz[cj[w]][ci[w]] < NEAR_Z) w = (k + 2) & 3;
                    const uint32_t wa = cj[w], wb = ci[w];
                    const int32_t tq = ((NEAR_Z - gz[a][b]) * 4096) / (gz[wa][wb] - gz[a][b]);
                    const int32_t x = gx[a][b] + ((gx[wa][wb] - gx[a][b]) * tq) / 4096;
                    const int32_t y = gy[a][b] + ((gy[wa][wb] - gy[a][b]) * tq) / 4096;
                    sx[k] = _clampc((x * FOCAL) / NEAR_Z);
                    sy[k] = _clampc(-(y * FOCAL) / NEAR_Z);
                    for (uint32_t t = 0; t < 3; t++)
                        sc[k][t] = (uint8_t)(gs[a][b][t] + (((int32_t)gs[wa][wb][t] - gs[a][b][t]) * tq) / 4096);
                    zsum += NEAR_Z;
                }
            }
            if ((sx[0] < -SCREEN_W / 2 && sx[1] < -SCREEN_W / 2 && sx[2] < -SCREEN_W / 2 && sx[3] < -SCREEN_W / 2) ||
                (sx[0] > SCREEN_W / 2 && sx[1] > SCREEN_W / 2 && sx[2] > SCREEN_W / 2 && sx[3] > SCREEN_W / 2) ||
                (sy[0] < -SCREEN_H / 2 && sy[1] < -SCREEN_H / 2 && sy[2] < -SCREEN_H / 2 && sy[3] < -SCREEN_H / 2) ||
                (sy[0] > SCREEN_H / 2 && sy[1] > SCREEN_H / 2 && sy[2] > SCREEN_H / 2 && sy[3] > SCREEN_H / 2))
                continue;
            uint32_t *cw = (uint32_t *)&_cmdt_list->cmdts[ORDER_FIRST_QUAD + ns];
            uint32_t *gw = (uint32_t *)&_gouraud[ns];
            if (textured) {
                const uint32_t r0 = rows[j], r1 = rows[j + 1];
                cw[0] = (_w_tex_ctrl | VDP1_CMDT_LINK_TYPE_JUMP_ASSIGN) << 16;
                cw[1] = _tex_mode_word(q);
                if (cwd_use) {
                    /* column i of the column copies: (i x strip rows + start row + r0) rows, each 8
                     * bytes at 4-bit (16 texels: width code 2) or 16 bytes at 15-bit (8 texels) */
                    const uint32_t row8 = lut ? 1 : 2;
                    const uint32_t srca = (cwd >> 16) + row8 * (i * ((cwd >> 8) & 0xFF) + (cwd & 0xFF) + r0);
                    cw[2] = ((srca + _tex_srca0) << 16) | ((lut ? 2u : 1u) << 8) | (r1 - r0);
                } else {
                    const uint32_t srca = (tw >> 16) + (lut ? (r0 * W) / 16 : (r0 * W * 2) / 8);
                    cw[2] = ((srca + _tex_srca0) << 16) | (tw & 0x3F00u) | (r1 - r0);
                }
            } else {
                cw[0] = (_w_poly_ctrl | VDP1_CMDT_LINK_TYPE_JUMP_ASSIGN) << 16;
                cw[1] = (_w_poly_pmod << 16) | 0x8000u | ((uint32_t)m[2] << 10) | ((uint32_t)m[1] << 5) | m[0];
                cw[2] = 0;
            }
            cw[3] = ((uint32_t)(uint16_t)sx[0] << 16) | (uint16_t)sy[0];
            cw[4] = ((uint32_t)(uint16_t)sx[1] << 16) | (uint16_t)sy[1];
            cw[5] = ((uint32_t)(uint16_t)sx[2] << 16) | (uint16_t)sy[2];
            cw[6] = ((uint32_t)(uint16_t)sx[3] << 16) | (uint16_t)sy[3];
            cw[7] = (_grda0 + ns) << 16;
            gw[0] = ((uint32_t)_gouraud_colour(sc[0], m) << 16) | _gouraud_colour(sc[1], m);
            gw[1] = ((uint32_t)_gouraud_colour(sc[2], m) << 16) | _gouraud_colour(sc[3], m);
            uint32_t zs = (uint32_t)zsum;
            if (level_quad_trim[q] == 1) zs = _trim_zsum(q, zs);
            else if (level_quad_trim[q] == 2) zs = _near_zsum(q);
            uint32_t bk = zs >> (2 + BUCKET_SHIFT);
            if (bk >= NBUCKETS) bk = NBUCKETS - 1;
#ifdef TEST_TINT
            _test_tint(x, q, bk, gw);
#endif
            _qnext[ns] = x->bucket_head[bk];
            x->bucket_head[bk] = (uint16_t)ns;
            ns++;
        }
    }
    return ns;

}

/* ---------------------------------------------------------------- main */

#ifdef SURVEY
/* survey builds (saturn/survey.sh): the route once, every frame; per frame the vblanks it took,
 * the master's time (transform + quads + emit, not waiting) and the VDP1 wait, and quads drawn */
static uint8_t _sv_dt[LEVEL_ROUTE_FRAMES];
static uint16_t _sv_cpu[LEVEL_ROUTE_FRAMES], _sv_vw[LEVEL_ROUTE_FRAMES], _sv_q[LEVEL_ROUTE_FRAMES];
static uint8_t _sv_wp[LEVEL_ROUTE_FRAMES];
static uint32_t _sv_sweeps, _sv_vb;                /* bounce sweeps and vblanks over the route */

static void
_survey_report(void)
{
    uint32_t n[5] = { 0 }, cpu_sum = 0, q_sum = 0, vw_sum = 0;
    for (uint32_t i = 1; i < LEVEL_ROUTE_FRAMES; i++) {
        n[_sv_dt[i] > 4 ? 4 : _sv_dt[i]]++;
        cpu_sum += _sv_cpu[i]; q_sum += _sv_q[i]; vw_sum += _sv_vw[i];
    }
    const uint32_t nf = LEVEL_ROUTE_FRAMES - 1;
    dbgio_printf("\x1b[H\x1b[2Jsurvey: %lu route frames\n60fps %lu 30fps %lu 20fps %lu slower %lu\n"
                 "mean: cpu %lu.%lu ms vdp1 wait %lu.%lu q %lu\nworst cpu (frame q wp cpu vw ms):\n",
                 nf, n[1], n[2], n[3], n[4],
                 cpu_sum / nf * 477 / 100000, cpu_sum / nf * 477 / 10000 % 10,
                 vw_sum / nf * 477 / 100000, vw_sum / nf * 477 / 10000 % 10, q_sum / nf);
    static uint8_t used[LEVEL_ROUTE_FRAMES];
    for (uint32_t k = 0; k < 8; k++) {
        uint32_t best = 0, bv = 0;
        for (uint32_t i = 1; i < LEVEL_ROUTE_FRAMES; i++) {
            const uint32_t v = (uint32_t)_sv_cpu[i] + _sv_vw[i];
            if (!used[i] && v > bv) { bv = v; best = i; }
        }
        /* skip the neighbours of a pick (one slow spot, not eight frames of it) */
        for (int32_t d = -15; d <= 15; d++) {
            const int32_t j = (int32_t)best + d;
            if (j >= 0 && j < LEVEL_ROUTE_FRAMES) used[j] = 1;
        }
        dbgio_printf("%4lu %3lu %2lu %2lu %2lu\n", best, (uint32_t)_sv_q[best], (uint32_t)_sv_wp[best],
                     (uint32_t)_sv_cpu[best] * 477 / 100000, (uint32_t)_sv_vw[best] * 477 / 100000);
    }
    uint32_t over = 0;
    for (uint32_t i = 1; i < LEVEL_ROUTE_FRAMES; i++)
        if ((uint32_t)_sv_cpu[i] * 477 / 100000 > 30) over++;
    dbgio_printf("bounce sweeps/s %lu\n", _sv_sweeps * 60 / (_sv_vb ? _sv_vb : 1));
    dbgio_printf("cpu over 30 ms: %lu frames\n", over);
    dbgio_flush();
}
#endif

/* Candle light arriving at bounce patch p: the average of its 4 samples, each shadowed like the
 * vertex nearest it (slave). */
static void
_bp_direct_light(uint32_t p)
{
    const int16_t *n = &level_bp_n[p * 3];
    const int32_t nd = ((n[0] * _candle[0] + n[1] * _candle[1] + n[2] * _candle[2]) >> 14) - level_bp_d[p];
    int16_t *d = &_bp_direct[p * 3];
    /* the fire: unshadowed, at the patch's middle, out through the opening */
    uint32_t ef = 0;
    if (_fire_on && (level_bp_room[p] & (1u << ROOM_SITTING))) {     /* the sitting-room's patches only */
        const int16_t *c = &level_bp_c[p * 3];
        const int32_t dzo = c[2] - FIRE_Z;
        const int32_t fnd = ((n[0] * FIRE_X + n[1] * FIRE_Y + n[2] * FIRE_Z) >> 14) - level_bp_d[p];
        if (fnd > 0 && (c[0] < FIRE_OPEN_X || (c[0] < FIRE_BACK_X && dzo < FIRE_HALF && dzo > -FIRE_HALF))) {
            const int32_t dx = FIRE_X - c[0], dy = FIRE_Y - c[1], dz = FIRE_Z - c[2];
            const uint32_t idx = (uint32_t)(dx * dx + dy * dy + dz * dz) >> 14;
            if (idx < LEVEL_FALLOFF_SIZE)
                ef = (uint32_t)(((int64_t)((_fire_i8 * fnd) << 9) * (level_falloff[idx] << 1)) >> 32);
        }
    }
    uint32_t eg = 0;
    if (_ghost_on) {
        const int16_t *c = &level_bp_c[p * 3];
        const int32_t dx = _gpos[0] - c[0], dy = _gpos[1] - c[1], dz = _gpos[2] - c[2];
        const int32_t gnd = ((n[0] * _gpos[0] + n[1] * _gpos[1] + n[2] * _gpos[2]) >> 14) - level_bp_d[p];
        if (gnd > 0 && dx < 4096 && dx > -4096 && dz < 4096 && dz > -4096) {
            const uint32_t idx = (uint32_t)(dx * dx + dy * dy + dz * dz) >> 14;
            if (idx < LEVEL_FALLOFF_SIZE)
                eg = (uint32_t)(((int64_t)((_ghost_i8 * gnd) << 9) * (level_falloff[idx] << 1)) >> 32);
        }
    }
    uint32_t acc = 0;
    for (uint32_t k = 0; nd > 0 && k < 4; k++) {
        const uint32_t si = p * 4 + k, v = level_bp_svert[si];
        uint32_t vis = 768;
        if (v != 0xFFFF) {
            if (_bp_vtag[si] != _ctag) {
                const uint32_t c = v >> 5, m = _bit[v & 31];
                uint32_t b = 0;
                for (uint32_t i = 0; i < 8; i++)
                    if (_cbits[i][c] & m) b |= 1u << i;
                _bp_vpk[si] = (uint8_t)b;
                _bp_vtag[si] = _ctag;
            }
            vis = 0;
            if (_vis_layers & 1) vis = _vis_sum[0][_bp_vpk[si] & 15];
            if (_vis_layers & 2) vis += _vis_sum[1][_bp_vpk[si] >> 4];
            if (vis == 0) continue;
        }
        const int16_t *q = &level_bp_samp[si * 3];
        const int32_t dx = _candle[0] - q[0], dy = _candle[1] - q[1], dz = _candle[2] - q[2];
        uint32_t idx = (uint32_t)(dx * dx + dy * dy + dz * dz) >> 14;
        if (idx >= LEVEL_FALLOFF_SIZE) continue;
        const uint32_t e = (uint32_t)(((int64_t)((_candle_i8 * nd) << 9) * (level_falloff[idx] << 1)) >> 32);
        acc += (((e * vis) >> 8) * 85u) >> 8;
    }
    acc >>= 2;
    for (uint32_t k = 0; k < 3; k++) {
        const uint32_t l = ((acc * _candle_col[k]) >> 8) + ((ef * _fire_col[k]) >> 8) + ((eg * _ghost_col[k]) >> 8);
        d[k] = (int16_t)(l > 32767 ? 32767 : l);
    }
}

/* One small step of the bounce (slave): 32 patches' direct light, or the clusters, or 64 patches'
 * gather. A sweep is all three; each adds one more bounce. */
static void
_bounce_step(void)
{
    static uint32_t phase = 0, pos = 0;
#ifdef TEST_SWEEPS
    if (_sh_sweeps >= TEST_SWEEPS) return;  /* test builds: the bounce held after this many sweeps */
#endif
    if (phase == 0) {
        const uint32_t end = pos + 32 < LEVEL_NUM_BP ? pos + 32 : LEVEL_NUM_BP;
        for (; pos < end; pos++) _bp_direct_light(pos);
        if (pos >= LEVEL_NUM_BP) { phase = 1; pos = 0; }
    } else if (phase == 1) {
        lt_update_clusters(&_lt);
        phase = 2;
    } else {
        lt_gather(&_lt, (uint16_t)pos, 64);
        pos += 64;
        if (pos >= LEVEL_NUM_BP) { phase = 0; pos = 0; _sh_sweeps = _sh_sweeps + 1; }
    }
}

/* One slice of the arm's probe (master), every frame: each patch facing you within range, in a room you can see,
 * adds its outgoing light (its cluster's, read uncached: the slave writes it) times the share of
 * your view it fills (area x cos / (pi d^2)), split over the directions it lies in. */
static void
_probe_step(void)
{
    static uint32_t slice = 0;
    const int16_t * const cout = (const int16_t *)(CPU_CACHE_THROUGH | (uintptr_t)_bc_out);
    const int32_t ex = _cam_x >> 4, ey = _cam_y >> 4, ez = _cam_z >> 4;     /* Q6 */
    int32_t (* const acc)[3] = _probe_part[slice];
    for (uint32_t i = 0; i < 6; i++) acc[i][0] = acc[i][1] = acc[i][2] = 0;
    for (uint32_t p = slice; p < LEVEL_NUM_BP; p += PROBE_SLICES) {
        if ((level_bp_room[p] & _rooms_reached) == 0) continue;
        const int16_t *c = &level_bp_c[p * 3];
        const int32_t dx = (c[0] >> 4) - ex, dy = (c[1] >> 4) - ey, dz = (c[2] >> 4) - ez;
        if (dx > PROBE_RANGE || dx < -PROBE_RANGE || dy > PROBE_RANGE || dy < -PROBE_RANGE ||
            dz > PROBE_RANGE || dz < -PROBE_RANGE) continue;
        const int16_t *n = &level_bp_n[p * 3];
        const int32_t nd = -((n[0] * dx + n[1] * dy + n[2] * dz) >> 14);      /* you in front of it, Q6 */
        if (nd <= 0) continue;
        int32_t d2 = dx * dx + dy * dy + dz * dz;                              /* Q12 m^2 */
        if (d2 < 1024) d2 = 1024;                                              /* at least 0.5 m */
        const int32_t t2 = ((int32_t)level_bp_area[p] * nd << 12) / d2;        /* A cos d / d^2, Q14 */
        const int16_t *L = &cout[level_bp_cluster[p] * 3];
        const int32_t dk[3] = { dx, dy, dz };
        for (uint32_t k = 0; k < 3; k++) {
            const int32_t f = ((t2 * (dk[k] < 0 ? -dk[k] : dk[k])) / d2) * 81 / 256;   /* / pi, Q8 */
            int32_t *b = acc[k * 2 + (dk[k] < 0 ? 1 : 0)];
            b[0] += (L[0] * f) >> 8;
            b[1] += (L[1] * f) >> 8;
            b[2] += (L[2] * f) >> 8;
        }
    }
    /* the arm eases towards the sum of the latest slices (a new one every frame), so it follows the
     * light smoothly; a whole gather every frame costs ~10 ms of the master's time */
    if (++slice == PROBE_SLICES) slice = 0;
    for (uint32_t i = 0; i < 6; i++)
        for (uint32_t k = 0; k < 3; k++) {
            int32_t t = 0;
            for (uint32_t j = 0; j < PROBE_SLICES; j++) t += _probe_part[j][i][k];
            _probe[i][k] += (t - _probe[i][k]) >> PROBE_EASE;
        }
}

/* The slave's job, once a frame (libyaul's polling entry: it sleeps until notified). Its cache may
 * hold last frame's camera, candle and visibility: purge it first. */
static void
_slave_job(void)
{
    const uint32_t job = _sh_job;
    if (job == SH_PING) { _sh_done = job; return; }
    cpu_cache_purge();
    _transform(1);
    _sh_end = _build_quads(&_ctx[1]);
    _sh_done = job;
    /* then the bounce, until the next frame's job (the notification waits for us) */
    while (_sh_job == job) _bounce_step();
}

int
main(void)
{
    uint32_t frame = 0, fps_frames = 0, fps = 0, quads = 0;

    for (uint32_t i = 0; i < 2048; i++) {
        const uint32_t l = i << 4;
        _scale_lut[i] = (uint8_t)((31u * l) / (l + EXPOSURE_KNEE));   /* 31 L / (L + knee), knee 3850 = 0.94 */
    }
    for (int32_t m = 0; m < 32; m++)
        for (int32_t sc = 0; sc < 32; sc++) {
            const int32_t v = 16 + (m * (sc - 16)) / 16;          /* mean-aware offset */
            _g_lut[m][sc] = (uint8_t)(v < 0 ? 0 : (v > 31 ? 31 : v));
#ifdef TEST_FLAT
            _g_lut[m][sc] = 16;                                    /* test builds: the textures as stored, unlit */
#endif
        }
    for (uint32_t i = 0; i < NQ * 3; i++) {
        const uint32_t c2 = level_quad_colour[i] * 2u;
        _qcol2[i] = (uint8_t)(c2 > 31 ? 31 : c2);
    }
    /* face bounds from all their vertices (faces may be any parallelogram) */
    for (uint32_t f = 0; f < NF; f++) {
        int32_t lo[3] = { 32767, 32767, 32767 }, hi[3] = { -32768, -32768, -32768 };
        for (uint32_t v = level_face_vert_start[f]; v < level_face_vert_start[f + 1]; v++)
            for (uint32_t k = 0; k < 3; k++) {
                const int32_t p = level_vert_pos[v * 3 + k];
                if (p < lo[k]) lo[k] = p;
                if (p > hi[k]) hi[k] = p;
            }
        for (uint32_t k = 0; k < 3; k++) {
            _face_c[f][k] = (int16_t)((lo[k] + hi[k]) / 2);
            _face_h[f][k] = (int16_t)((hi[k] - lo[k]) / 2 + 2);
        }
    }

#ifdef FRONT
    front_logo_begin();                 /* the logo, while the level and its sound load */
#endif
    bool data_ok = level_face_vert_start[NF] == NV && level_face_quad_start[NF] == NQ && _load_level_dat();
    for (uint32_t f = 0; f < NF; f++)
        if (level_face_nu[f] + 1u > LEVEL_MAX_GRID || level_face_nv[f] + 1u > LEVEL_MAX_GRID) data_ok = false;
    if (data_ok) audio_load((void *)LWRAM(0));   /* no sound if its files are missing; the level still runs */
#ifdef FRONT
    front_logo_end();
    if (data_ok) front_title();         /* the knocker in the wind, then black */
    front_end();
    /* the front door, in the dark: the wind stops as it slams (the game fades up after it) */
    audio_wind_cut(SND_DOOR, SND_DOOR_SLAM);
    audio_bark(SND_DOOR);
#endif
    dbgio_init();
    dbgio_dev_default_init(DBGIO_DEV_VDP2_ASYNC);
    dbgio_dev_font_load();
    /* cleared once: with no HUD printing, its layer would show whatever was left in VRAM (black stripes).
     * The name in brackets is the function itself, past the NO_HUD macro. */
    (dbgio_printf)("\x1b[H\x1b[2J");
    dbgio_flush();
    if (!data_ok) {
        dbgio_printf("level data missing or does not match level_data.h:\nrebuild gen/ and cd/LEVEL.DAT\n");
        dbgio_flush();
        vdp2_sync();
        vdp2_sync_wait();
        while (true) { }
    }

    _init_vdp1();
    _arm_init();
    _lt.num_patches = LEVEL_NUM_BP;
    _lt.num_clusters = LEVEL_NUM_BC;
    _lt.link_start = level_bp_link_start;
    _lt.link_cluster = level_bp_link_cluster;
    _lt.link_weight = level_bp_link_weight;
    _lt.patch_cluster = level_bp_cluster;
    _lt.patch_share = level_bp_share;
    _lt.patch_albedo = level_bp_albedo;
    _lt.direct = _bp_direct;
    _lt.indirect = _bp_indirect;
    _lt.cluster_out = _bc_out;
    _lt.cluster_acc = _bc_acc;
    lt_reset(&_lt);
    _ctx[0].cpu = 0; _ctx[0].base = 0; _ctx[0].end = MAXQ_HALF;
    _ctx[1].cpu = 1; _ctx[1].base = MAXQ_HALF; _ctx[1].end = MAXQ_DRAW;
    for (uint32_t b = 0; b < NBUCKETS; b++) _ctx[0].bucket_head[b] = _ctx[1].bucket_head[b] = 0xFFFF;
    _sh_done = 0;
    _sh_end = MAXQ_HALF;
    cpu_dual_comm_mode_set(CPU_DUAL_ENTRY_POLLING);
    cpu_dual_slave_set(_slave_job);
    _sh_job = SH_PING;
    while (_sh_done != SH_PING) {       /* until the slave is up and answering */
        cpu_dual_slave_notify();
        for (volatile uint32_t i = 0; i < 2000; i++) { }
    }
    cpu_frt_init(CPU_FRT_CLOCK_DIV_128);   /* 1 tick = 4.77 us (26.85 MHz), wraps at 312 ms */
#ifndef TEST_NO_HALF
    _set_double(true);
#endif
    _prompt_init();
    _route_f = 0;
    {   /* start where the route starts, just inside the front door */
        const int16_t *r = &level_route[0];
        _cam_x = r[0]; _cam_z = r[1]; _cam_y = r[2]; _yaw = r[3]; _pitch = r[4]; _wp = (uint32_t)r[6];
        _floor_y = _cam_y - EYE_H;
    }
#ifndef AUTO_WALK
    _manual = true;
#endif

    while (true) {
        smpc_peripheral_process();
        smpc_peripheral_digital_port(1, &_digital);

        static uint32_t last_vb = 0;
        const uint32_t vb_now = _vb_total;
        uint32_t dt = vb_now - last_vb;
        last_vb = vb_now;
        if (dt < 1) dt = 1;
        if (dt > 4) dt = 4;
        _frame_tag++;
        if (_frame_tag == 0) _frame_tag = 1;

#ifdef FRONT
        /* black, and still, till the front door's slammed behind him; then up from black */
        const bool still = front_fade_in();
#else
        const bool still = false;
#endif
#ifdef TEST_CAROL
        if (!still) audio_music(0);      /* test builds: the music box as soon as the game's up */
#endif
        if (!still) {
            _update_camera(dt);
            _footsteps_update();
            _barks_update();
        }
        _scene_update(dt);
#ifdef TEST_SCENE
        {   /* test builds (with TEST_SEATED): call him at once, stand when he points, then go to the
             * window (record with saturn/sndrec.sh) */
            static int32_t tf = 0, pt = 0;
            tf++;
            if (tf == 30) {                     /* (TEST_SEATED sat us without moving the walk polygon) */
                const int32_t k = _wp_locate(4600, -2000, 3379);
                if (k >= 0) _wp = (uint32_t)k;
            }
            if (tf == 60) _prompt_action(PR_IA_PORTRAIT);
            if (_marley_points && _seated && ++pt == 60) { _stand_side = 1; _prompt_action(PR_IA_CHAIR); }
            if (pt >= 60 && !_seated && _cam_z < WINDOW_Z + 300) {
                const int32_t k = _wp_locate(5530, -1000, _floor_y);
                if (k >= 0) { _cam_x = 5530; _cam_z = -1000; _wp = (uint32_t)k; }
            }
        }
#endif
#ifndef TEST_NO_PROMPT                     /* test builds: no prompt panels (clean shots) */
        _prompt_update(dt);
#endif
#ifdef TEST_SND
        {   /* test builds: a step hard left, one hard right, then a line (record with saturn/sndrec.sh) */
            static uint32_t tf = 0;
            tf++;
            if (tf == 240) audio_play(SND_STONE, 256, -15, 1024, 0);
            if (tf == 300) audio_play(SND_STONE + 1, 256, 15, 1024, 0);
            if (tf == 360) audio_play(SND_STONE + 2, 256, 0, 1024, 0);
            if (tf == 420) audio_bark(BARK_HAT_1);
#ifdef TEST_SND_RUN
            /* a run of steps through every slot: pitch (TEST_SND_RUN 1) or slots alone (0) */
            if (tf >= 500 && tf < 1100 && tf % 15 == 0) {
                const uint32_t i = (tf - 500) / 15;
                if (TEST_SND_RUN == 2) audio_play(SND_CREAK + i % SND_CREAK_N, 90, 0, 1024, 0);
                else if (TEST_SND_RUN == 7) { /* see below */ }
                else if (TEST_SND_RUN >= 3) audio_play((TEST_SND_RUN == 5 ? SND_STAIR_DOWN : TEST_SND_RUN == 6 ? SND_BOARD : SND_STAIR_UP) + i % 6, TEST_SND_RUN == 4 ? 90 : 190, 0, 1024, 0);
                else audio_play(SND_STONE + i % 6, 150, (i & 1) ? 1 : -1, TEST_SND_RUN ? 1000 + (int32_t)((i * 7) % 47) : 1024, 0);
            }
            /* 7: boards a stride apart (17 frames), a creak a moment after every other one */
            if (TEST_SND_RUN == 7 && tf >= 500 && tf < 1180 && (tf - 500) % 17 == 0) {
                const uint32_t i = (tf - 500) / 17;
                audio_play(SND_BOARD + i % 6, 150, (i & 1) ? 1 : -1, 1024, 0);
                if ((i & 1) == 0) audio_play(SND_CREAK + (i / 2) % SND_CREAK_N, 101, (i & 1) ? 1 : -1, 1024, 3);
            }
#endif
        }
#endif
        audio_update();
        _prepare_candle();
        const uint16_t t1 = cpu_frt_count_get();
        _frame_setup();
        /* the slave builds its share of the faces while the master builds its own */
        if (++_sh_seq == SH_PING) _sh_seq = 1;
        _sh_job = _sh_seq;
        cpu_dual_slave_notify();
        {   /* the slave writes the patches' bounce: drop this CPU's cached copy (associative purge) */
            const uintptr_t p0 = (uintptr_t)_bp_indirect & 0x07FFFFF0u;
            const uintptr_t p1 = ((uintptr_t)_bp_indirect & 0x07FFFFFFu) + sizeof(_bp_indirect);
            for (uintptr_t a = p0; a < p1; a += 16) *(volatile uint32_t *)(a | 0x40000000u) = 0;
        }
        _transform(0);
        const uint16_t t2 = cpu_frt_count_get();
        const uint32_t e0 = _build_quads(&_ctx[0]);
        _probe_step();
        _arm_update();
        _fx_update();
        const uint16_t t3 = cpu_frt_count_get();
        while (_sh_done != _sh_seq) {
            for (volatile uint32_t i = 0; i < 16; i++) { }
        }
        const uint32_t e1 = _sh_end;
        const uint16_t t3w = cpu_frt_count_get();
        quads = e0 + (e1 - MAXQ_HALF);
        _n_drawn = quads;
        _emit(e0, e1);
        const uint16_t t4 = cpu_frt_count_get();
        _t_xform = (uint16_t)(t2 - t1);
        _t_build = (uint16_t)(t3 - t2);
        _t_swait = (uint16_t)(t3w - t3);
        _t_emit = (uint16_t)(t4 - t3w) - _t_vwait;

        frame++;
        fps_frames++;
#ifdef SURVEY
        {
            static uint32_t prev = 0xFFFFFFFF;
            static bool done = false;
            const uint32_t rf = _route_f >> 4;
            if (prev < LEVEL_ROUTE_FRAMES) _sv_dt[prev] = (uint8_t)dt;   /* the previous frame's time */
            if (!done && rf < LEVEL_ROUTE_FRAMES) {
                _sv_cpu[rf] = (uint16_t)(_t_xform + _t_build + _t_swait + _t_emit);
                _sv_vw[rf] = (uint16_t)_t_vwait;
                _sv_q[rf] = (uint16_t)quads;
                _sv_wp[rf] = (uint8_t)_wp;
            }
            {
                static uint32_t sw0 = 0, vb0 = 0;
                if (prev == 0xFFFFFFFF) { sw0 = _sh_sweeps; vb0 = _vb_total; }
                if (!done && prev != 0xFFFFFFFF && rf < prev) {
                    _sv_sweeps = _sh_sweeps - sw0;
                    _sv_vb = _vb_total - vb0;
                }
            }
            if (!done && prev != 0xFFFFFFFF && rf < prev) { done = true; _survey_report(); }
            prev = rf;
            if (done) { vdp2_sync(); vdp2_sync_wait(); continue; }
        }
#endif
        if (_vblanks >= 60) {
            static uint32_t last_sweeps = 0;
            const uint32_t sw = _sh_sweeps;
            _sweeps_per_s = (sw - last_sweeps) * 60 / _vblanks;
            last_sweeps = sw;
            fps = fps_frames * 60 / _vblanks;
            fps_frames = 0;
            _vblanks = 0;
#ifdef SHOW_HUD
            dbgio_printf("\x1b[H\x1b[2J");
            /* one line: fps, quads, the master's build and the VDP1 wait (ms), walk polygon, state */
            dbgio_printf("%lufps q%lu %lu/%lums wp%lu%s%s%s%s\n", fps, quads, _t_build * 477 / 100000,
                         _t_vwait * 477 / 100000, _wp, _manual ? "" : " route", _seated ? " seat" : "",
                         _fire_lit ? " fire" : "", (const char *[]){ "", " M1", " M2" }[_mphase]);
#ifdef FX_DEBUG
            dbgio_printf("fx %lu cam %ld %ld cand %ld %ld %ld\n", _n_fx, _cam_x, _cam_z, _candle[0], _candle[1], _candle[2]);
#endif
#ifdef BOUNCE_DEBUG
            {   /* the strongest patch light: direct, bounce (Q12, green), and how many patches are lit */
                const int16_t *dd = (const int16_t *)(CPU_CACHE_THROUGH | (uintptr_t)_bp_direct);
                const int16_t *ii = (const int16_t *)(CPU_CACHE_THROUGH | (uintptr_t)_bp_indirect);
                uint32_t md = 0, mi = 0, nlit = 0, si = 0;
                for (uint32_t p = 0; p < LEVEL_NUM_BP; p++) {
                    if ((uint32_t)dd[p * 3 + 1] > md) md = (uint32_t)dd[p * 3 + 1];
                    if ((uint32_t)ii[p * 3 + 1] > mi) mi = (uint32_t)ii[p * 3 + 1];
                    if (dd[p * 3 + 1] > 0) nlit++;
                    si += (uint32_t)ii[p * 3 + 1];
                }
                dbgio_printf("patch max direct %lu bounce %lu\nlit %lu of %u, mean bounce %lu\n", md, mi, nlit,
                             LEVEL_NUM_BP, si / LEVEL_NUM_BP);
            }
#endif
            dbgio_flush();
#endif
        }

        const uint16_t tw = cpu_frt_count_get();
        vdp2_sync();
        vdp2_sync_wait();
        _t_wait = (uint16_t)(cpu_frt_count_get() - tw);
    }
    return 0;
}

void
user_init(void)
{
    audio_hw_init();                     /* halts the sound CPU: before any INTBACK */
    smpc_peripheral_init();
    vdp2_tvmd_display_res_set(VDP2_TVMD_INTERLACE_NONE, VDP2_TVMD_HORZ_NORMAL_A, VDP2_TVMD_VERT_224);
    vdp2_scrn_back_color_set(VDP2_VRAM_ADDR(3, 0x01FFFE), RGB1555(1, 0, 0, 0));
    vdp2_sprite_priority_set(0, 6);
    vdp2_sprite_priority_set(1, 7);
    vdp_sync_vblank_in_set(_vblank_in_handler, NULL);
    vdp_sync_vblank_out_set(_vblank_out_handler, NULL);
    vdp2_tvmd_display_set();
    vdp2_sync();
    vdp2_sync_wait();
}

/* ---------------------------------------------------------------- arm, candle, flame */
#define ARM_MAXV ARM_NV
#define ARM_MAXQ ARM_NQ
#define FLAME_LAYERS 3
#define FLAME_CRAM 0x100

/* Two poses, held low and raised (C), with the same vertices and quads (tools/level/arm_model.py);
 * each frame blends them by the eased raise. Quads facing away are culled per frame and the rest
 * drawn far to near (which faces show, and their order, change with the pose). */
static int32_t _armb[ARM_MAXV][3];            /* body-frame position this frame, Q10 (right, up, forward) */
static int32_t _armn[ARM_MAXV][3];            /* body-frame normal this frame, Q12 */
static int32_t _armb_p[2][ARM_MAXV][3];       /* the two poses */
static int32_t _armn_p[2][ARM_MAXV][3];
static int32_t _armqn_p[2][ARM_MAXQ][3];      /* each quad's face normal in the two poses, Q12 */
static uint32_t _arm_nv, _arm_nq;
static uint32_t _arme_p[2][ARM_MAXV];         /* flame's direct light at intensity 1.0 (i8 = 256), Q12 */

typedef struct {
    int16_vec2_t pts[4];
    uint16_t g[4];
    uint16_t colour;
    uint8_t gouraud;     /* 0: flat palette colour, 1: gouraud, 2: a flame sprite (colour bank) */
    uint16_t srca, size;
} extra_t;

/* depth-sorted flame sprites (the grate's fire, the candle's reflections in the windows): linked
 * into the depth buckets with the level's quads, in slots after the slave's */
typedef struct {
    int16_vec2_t pts[4];
    uint16_t srca, size, colr, bucket;
    uint8_t mesh;                  /* 1: the ghost, half-transparent through its VDP1 palette; 2: a
                                    * billboard, the level's palette and a gouraud colour (grd) */
    uint16_t grd;
} fx_t;
static fx_t _fx[FX_MAX];
static uint32_t _fl_srca0;         /* cmd_srca of the flame's frames */

static extra_t _extra[ARM_MAXQ + FLAME_LAYERS];
static uint32_t _n_extra;

static void
_arm_init(void)
{
    for (int p = 0; p < 2; p++) {
        const int32_t y = p ? CANDLE_H_HI : CANDLE_H_LO, f = p ? ARM_FLAME_F_HI : ARM_FLAME_F_LO;
        const int32_t r = p ? ARM_FLAME_R_HI : ARM_FLAME_R_LO;
        (void)y; (void)f; (void)r;
        _arm_nv = ARM_NV;
        _arm_nq = ARM_NQ;
        for (uint32_t i = 0; i < ARM_NV; i++)
            for (uint32_t k = 0; k < 3; k++) {
                _armb[i][k] = _armb_p[p][i][k] = arm_pos[(p * ARM_NV + i) * 3 + k];
                _armn[i][k] = _armn_p[p][i][k] = arm_nrm[(p * ARM_NV + i) * 3 + k];
            }
        for (uint32_t q = 0; q < ARM_NQ; q++)
            for (uint32_t k = 0; k < 3; k++) _armqn_p[p][q][k] = arm_qnrm[(p * ARM_NQ + q) * 3 + k];
        const int32_t fb[3] = { r, y - EYE_H, f };      /* the flame, body frame */
        for (uint32_t i = 0; i < _arm_nv; i++) {
            const int32_t *b = _armb[i], *n = _armn[i];
            const int32_t vx = fb[0] - b[0], vy = fb[1] - b[1], vz = fb[2] - b[2];
            const int32_t ndotv = (n[0] * vx + n[1] * vy + n[2] * vz) / 4096;
            uint32_t e = 0;
            if (ndotv > 0) {
                uint32_t idx = (uint32_t)(vx * vx + vy * vy + vz * vz) >> 14;
                if (idx >= LEVEL_FALLOFF_SIZE) idx = LEVEL_FALLOFF_SIZE - 1;
                e = (uint32_t)(((int64_t)((256 * ndotv) << 9) * (level_falloff[idx] << 1)) >> 32);
            }
            _arme_p[p][i] = e;
        }
    }
    volatile uint16_t * const cram = (volatile uint16_t *)VDP2_CRAM_ADDR(FLAME_CRAM);
    for (uint32_t i = 0; i < 16; i++) {
        cram[FL_CB - FLAME_CRAM + i] = fl_cram_fire[i];
        cram[FL_CB_DIM - FLAME_CRAM + i] = fl_cram_fire_dim[i];
        cram[FL_CB_CANDLE - FLAME_CRAM + i] = fl_cram_candle[i];
        cram[FL_CB_CANDLE_DIM - FLAME_CRAM + i] = fl_cram_candle_dim[i];
        cram[FL_CB_GHOST - FLAME_CRAM + i] = fl_cram_ghost[i];
        cram[FL_CB_ORB - FLAME_CRAM + i] = fl_cram_orb[i];
        cram[FL_CB_PHANTOM - FLAME_CRAM + i] = fl_cram_phantom[i];
        cram[FL_CB_WOMAN - FLAME_CRAM + i] = fl_cram_woman[i];
    }
    cram[0] = RGB1555(1, 31, 12, 2).raw;
    cram[1] = RGB1555(1, 31, 24, 6).raw;
    cram[2] = RGB1555(1, 31, 31, 22).raw;
}

static bool
_project_world(const int32_t *w, int16_t *sx, int16_t *sy, int32_t *zout)
{
    const int32_t dx = w[0] - _cam_x, dy = w[1] - _cam_y, dz = w[2] - _cam_z;
    const int32_t x = (_m[0][0] * dx + _m[0][2] * dz) >> 16;
    const int32_t y = (_m[1][0] * dx + _m[1][1] * dy + _m[1][2] * dz) >> 16;
    const int32_t z = (_m[2][0] * dx + _m[2][1] * dy + _m[2][2] * dz) >> 16;
    *zout = z;
    if (z < NEAR_Z) return false;
    cpu_divu_32_32_set(FOCAL << 16, (uint32_t)z);
    const int32_t inv = (int32_t)cpu_divu_quotient_get();
    *sx = _clampc((x * inv) >> 16);
    *sy = _clampc(-((y * inv) >> 16));
    return true;
}

/* Light, project and queue the arm, candle and flame (drawn after the level, always in front).
 * The arm turns with the eye; in view space it depends on the pose and the pitch. */
__attribute__((noinline)) static void
_arm_update(void)
{
    const int32_t rs = _rs;
    static int16_t sx[ARM_MAXV], sy[ARM_MAXV];
    static uint8_t sc[ARM_MAXV][3];
    static bool ok[ARM_MAXV];

    /* positions: the raise poses, then the B / Z / X offset (the hand and candle follow it fully,
     * the sleeve less towards the elbow: arm_follow) */
    static int32_t vz[ARM_MAXV];
    static uint8_t need[ARM_MAXV];
    for (uint32_t i = 0; i < _arm_nv; i++) {
        const int32_t fw = arm_follow[i];
        for (uint32_t k = 0; k < 3; k++)
            _armb[i][k] = _armb_p[0][i][k] + (((_armb_p[1][i][k] - _armb_p[0][i][k]) * rs) >> 8) + ((_toff[k] * fw) >> 8);
        need[i] = 0;
    }
    /* the quads facing the eye (the body origin): only their vertices are lit and projected */
    static uint16_t vis[ARM_MAXQ];
    uint32_t nvis = 0;
    for (uint32_t q = 0; q < _arm_nq; q++) {
        const uint8_t *qv = &arm_quads[q * 4];
        int32_t n[3];
        for (uint32_t k = 0; k < 3; k++)
            n[k] = _armqn_p[0][q][k] + (((_armqn_p[1][q][k] - _armqn_p[0][q][k]) * rs) >> 8);
        const int32_t *b0 = _armb[qv[0]];
        if (n[0] * b0[0] + n[1] * b0[1] + n[2] * b0[2] >= 0) continue;
        vis[nvis++] = (uint16_t)q;
        need[qv[0]] = need[qv[1]] = need[qv[2]] = need[qv[3]] = 1;
    }
    const int32_t pc = ARM_PITCH_COS, ps = ARM_PITCH_SIN;   /* held still in view */
    const uint32_t i8 = (uint32_t)_candle_i8;
    const int32_t s16 = _sin(_yaw) * 4, c16 = _cos(_yaw) * 4;      /* right (c, 0, s), forward (s, 0, -c) */
    for (uint32_t i = 0; i < _arm_nv; i++) {
        if (!need[i]) { ok[i] = false; continue; }
        for (uint32_t k = 0; k < 3; k++)
            _armn[i][k] = _armn_p[0][i][k] + (((_armn_p[1][i][k] - _armn_p[0][i][k]) * rs) >> 8);
        const int32_t *b = _armb[i];
        const int32_t x = b[0];
        const int32_t y = (int32_t)(((int64_t)b[1] * pc - (int64_t)b[2] * ps) >> 16);
        const int32_t z = (int32_t)(((int64_t)b[1] * ps + (int64_t)b[2] * pc) >> 16);
        vz[i] = z;
        ok[i] = z >= NEAR_Z;
        if (!ok[i]) continue;
        cpu_divu_32_32_set(FOCAL << 16, (uint32_t)z);
        const int32_t inv = (int32_t)cpu_divu_quotient_get();
        sx[i] = _clampc((x * inv) >> 16);
        sy[i] = _clampc(-((y * inv) >> 16));
        const uint32_t e0 = _arme_p[0][i] + (uint32_t)((((int32_t)_arme_p[1][i] - (int32_t)_arme_p[0][i]) * rs) >> 8);
        const uint32_t e = (((e0 * i8) >> 8) * arm_direct[i]) >> 8;   /* (the pan's top mostly shaded) */
        /* bounce from the probe: the normal in world space (body frame: right, up, forward; Q12),
         * then the ambient cube's directions weighted by n^2 */
        int32_t bl[3] = { 0, 0, 0 };
        {
            const int32_t *nb = _armn[i];
            const int32_t wx = (nb[0] * c16 + nb[2] * s16) >> 16;
            const int32_t wy = nb[1];
            const int32_t wz = (nb[0] * s16 - nb[2] * c16) >> 16;
            const int32_t w[3] = { wx, wy, wz };
            for (uint32_t a = 0; a < 3; a++) {
                const int32_t w2 = (w[a] * w[a]) >> 12;                          /* Q12 */
                const int32_t *pb = _probe[a * 2 + (w[a] < 0 ? 1 : 0)];
                for (uint32_t k = 0; k < 3; k++) bl[k] += (pb[k] * w2) >> 12;
            }
        }
        for (uint32_t k = 0; k < 3; k++) {
            uint32_t l = ((e * _candle_col[k]) >> 8) + _ambient[k] + (uint32_t)((bl[k] * BOUNCE_GAIN) >> 8);
            if (l > 32767) l = 32767;
            sc[i][k] = _scale_lut[l >> 4];
            /* the wax's top, lit from within by the flame: past the exposure curve, up to the
             * gouraud's ceiling (31: as white as it goes), flickering with the flame */
            if (arm_glow[i]) {
                const uint32_t g = (arm_glow[i] * (i8 > CANDLE_I8 ? CANDLE_I8 : i8)) / CANDLE_I8;   /* 0..255 */
                sc[i][k] = (uint8_t)(sc[i][k] + (((31u - sc[i][k]) * g) >> 8));
            }
        }
    }
    _n_extra = 0;
    /* far to near */
    static uint16_t order[ARM_MAXQ];
    static int32_t depth[ARM_MAXQ];
    uint32_t nshow = 0;
    for (uint32_t vi = 0; vi < nvis; vi++) {
        const uint32_t q = vis[vi];
        const uint8_t *qv = &arm_quads[q * 4];
        if (!ok[qv[0]] || !ok[qv[1]] || !ok[qv[2]] || !ok[qv[3]]) continue;
        const int32_t d = vz[qv[0]] + vz[qv[1]] + vz[qv[2]] + vz[qv[3]];
        uint32_t j = nshow++;
        while (j > 0 && depth[j - 1] < d) { depth[j] = depth[j - 1]; order[j] = order[j - 1]; j--; }
        depth[j] = d;
        order[j] = (uint16_t)q;
    }
    for (uint32_t oi = 0; oi < nshow; oi++) {
        const uint32_t q = order[oi];
        const uint8_t *qv = &arm_quads[q * 4];
        const uint8_t *qc = &arm_cols[q * 3];
        extra_t *x = &_extra[_n_extra++];
        uint8_t m2[3];
        for (uint32_t k = 0; k < 3; k++) m2[k] = (uint8_t)(qc[k] * 2 > 31 ? 31 : qc[k] * 2);
        for (uint32_t i = 0; i < 4; i++) {
            x->pts[i].x = sx[qv[i]];
            x->pts[i].y = sy[qv[i]];
            x->g[i] = _gouraud_colour(sc[qv[i]], m2);
        }
        x->colour = (uint16_t)(0x8000 | (m2[2] << 10) | (m2[1] << 5) | m2[0]);
        x->gouraud = 1;
    }

    /* the candle's flame: the animated flame sprite, in palette colours (escapes the VDP2 halving) */
    int16_t fx, fy;
    int32_t fz;
    if (!_candle_out && _project_world(_candle, &fx, &fy, &fz)) {
        static uint32_t seed = 777;
        seed = seed * 1103515245u + 12345u;
        const int32_t flick = 225 + (int32_t)((seed >> 16) % 62);          /* 0.88..1.12, Q8 */
        /* the flame trails: its motion this frame (world, seen in view space) springs a lean that
         * sways its tip against the motion and stretches it with speed */
        static int32_t prev[3], lean_x, lean_y, lv_x, lv_y;
        static bool have_prev = false;
        int32_t vxs = 0, vys = 0;
        if (have_prev) {
            const int32_t dx = _candle[0] - prev[0], dy = _candle[1] - prev[1], dz = _candle[2] - prev[2];
            vxs = (int32_t)(((int64_t)_m[0][0] * dx + (int64_t)_m[0][2] * dz) >> 16);                 /* right */
            vys = (int32_t)(((int64_t)_m[1][0] * dx + (int64_t)_m[1][1] * dy + (int64_t)_m[1][2] * dz) >> 16);   /* up */
        }
        prev[0] = _candle[0]; prev[1] = _candle[1]; prev[2] = _candle[2];
        have_prev = true;
        /* a damped spring towards -velocity x 6 (Q10 m), so it overshoots a little and settles */
        lv_x += ((-vxs * 3 / 2 - lean_x) >> 2) - (lv_x >> 2);
        lv_y += ((-vys * 3 / 2 - lean_y) >> 2) - (lv_y >> 2);
        lean_x += lv_x; lean_y += lv_y;
        if (lean_x > 160) lean_x = 160; else if (lean_x < -160) lean_x = -160;
        if (lean_y > 160) lean_y = 160; else if (lean_y < -160) lean_y = -160;
        _flean_x = lean_x; _flean_y = lean_y;
        const int32_t stretch = 256 + ((lean_x < 0 ? -lean_x : lean_x) + (lean_y > 0 ? lean_y : -lean_y)) / 2;   /* Q8 */
        const int32_t H = (((FOCAL * 64 / fz) * flick / 256) * stretch) >> 8, Wd = FOCAL * 26 / fz + 2;
        const int32_t tipx = (lean_x * FOCAL) / fz, tipy = -(lean_y * FOCAL) / (2 * fz);
        const uint32_t frame = (_vb_total / 5 + (seed >> 20) % 2) % FL_FRAMES;
        extra_t *x = &_extra[_n_extra++];
        const int16_t top = (int16_t)(fy - H * 3 / 4), bot = (int16_t)(fy + H / 4);
        x->pts[0].x = (int16_t)(fx - Wd / 2 + tipx); x->pts[0].y = (int16_t)(top + tipy);
        x->pts[1].x = (int16_t)(fx + Wd - Wd / 2 + tipx); x->pts[1].y = (int16_t)(top + tipy);
        x->pts[2].x = (int16_t)(fx + Wd - Wd / 2); x->pts[2].y = bot;
        x->pts[3].x = (int16_t)(fx - Wd / 2); x->pts[3].y = bot;
        x->colour = (uint16_t)((1u << 14) | FL_CB_CANDLE);   /* sprite register 1 (priority 7) */
        x->gouraud = 2;
        x->srca = (uint16_t)(_fl_srca0 + (FL_OFF_CANDLE + frame * FL_FRAME_BYTES) / 8);
        x->size = (uint16_t)(((FL_W / 8) << 8) | FL_H);
    }
}

/* A flame sprite standing at a world point (its foot), h x w metres (Q10) as seen at depth zs (for
 * a reflection: the mirrored flame's), sorted at its own depth less bias buckets. */
static void
_fx_flame(const int32_t *w, int32_t zs, int32_t h, int32_t wd, int32_t sway, uint32_t frame, uint16_t cb,
          int32_t bias, uint32_t base)
{
    if (_n_fx >= FX_MAX) return;
    int16_t sx, sy;
    int32_t z;
    if (!_project_world(w, &sx, &sy, &z)) return;
    if (zs < NEAR_Z) zs = z;
    int32_t hp = (h * FOCAL) / zs, wp = (wd * FOCAL) / zs + 1;
    if (hp < 4) { hp = 4; wp = 2; }            /* a far flame: still a glint */
    int32_t bk = (z >> BUCKET_SHIFT) - bias;
    if (bk < 0) bk = 0; else if (bk >= NBUCKETS) bk = NBUCKETS - 1;
    /* far to near: keep the list in bucket order, highest first */
    uint32_t j = _n_fx++;
    while (j > 0 && _fx[j - 1].bucket < bk) { _fx[j] = _fx[j - 1]; j--; }
    fx_t *f = &_fx[j];
    const int32_t sw = (sway * hp) / 256;
    f->pts[0].x = (int16_t)(sx - wp / 2 + sw); f->pts[0].y = (int16_t)(sy - hp);
    f->pts[1].x = (int16_t)(sx + wp - wp / 2 + sw); f->pts[1].y = (int16_t)(sy - hp);
    f->pts[2].x = (int16_t)(sx + wp - wp / 2); f->pts[2].y = sy;
    f->pts[3].x = (int16_t)(sx - wp / 2); f->pts[3].y = sy;
    f->srca = (uint16_t)(_fl_srca0 + (base + (frame % FL_FRAMES) * FL_FRAME_BYTES) / 8);
    f->size = (uint16_t)(((FL_W / 8) << 8) | FL_H);
    f->colr = (uint16_t)((1u << 14) | cb);
    f->bucket = (uint16_t)bk;
    f->mesh = 0;
}

/* a sprite on a quad in the world (corners: the picture's top left, top right, bottom right, bottom
 * left; game Q10), sorted at its middle's depth */
static fx_t *
_fx_quad(const int32_t c[4][3], int32_t off, uint32_t w, uint32_t h, uint16_t cb)
{
    if (_n_fx >= FX_MAX) return NULL;
    int16_t sx[4], sy[4];
    int32_t zs = 0, z;
    for (uint32_t k = 0; k < 4; k++) {
        if (!_project_world(c[k], &sx[k], &sy[k], &z)) return NULL;
        zs += z;
    }
    int32_t bk = (zs / 4 - _fx_bias) >> BUCKET_SHIFT;
    if (bk < 0) bk = 0; else if (bk >= NBUCKETS) bk = NBUCKETS - 1;
    uint32_t j = _n_fx++;
    while (j > 0 && _fx[j - 1].bucket < bk) { _fx[j] = _fx[j - 1]; j--; }
    fx_t *f = &_fx[j];
    for (uint32_t k = 0; k < 4; k++) { f->pts[k].x = sx[k]; f->pts[k].y = sy[k]; }
    f->srca = (uint16_t)((int32_t)_fl_srca0 + off / 8);     /* (off: from fl_tex; Marley's lie before it) */
    f->size = (uint16_t)(((w / 8) << 8) | h);
    f->colr = (uint16_t)((1u << 14) | cb);
    f->bucket = (uint16_t)bk;
    f->mesh = 0;
    return f;
}

static uint32_t
_isqrt(uint32_t v)
{
    uint32_t r = 0, b = 1u << 30;
    while (b > v) b >>= 2;
    while (b) {
        if (v >= r + b) { v -= r + b; r = (r >> 1) + b; } else r >>= 1;
        b >>= 2;
    }
    return r;
}

/* Marley's path (game Q10: x, z): in at the heavy door, across the lobby, through the sitting-room
 * door, to the chair by the bedroom door (map 6.85, 4.45: he rests just in front of it); then he
 * settles there, facing Scrooge's chair */
static const int16_t _gpath[][2] = {
    { 1587, -3994 }, { 2509, -4035 }, { 3891, -3789 }, { 6349, -3686 }, { 6981, -4461 } };
static const int32_t _scrooge[2] = { 6016, -1741 };          /* his chair (map 5.875, 1.70) */
#define GPATH_N 5
#define EV_BELL 90                  /* vblanks: the bell's glow gathers */
#define EV_ORB 150                  /* ... the orb flies to the door; then he comes */
static const int32_t _bell[3] = { 7839, 5755, -4250 };      /* the disused bell (map 7.655, 4.15, 5.62) */
static const int32_t _door[3] = { 2509, 4506, -3942 };      /* the sitting-room door (map 2.45, 3.85, 4.40) */
#define GHOST_SPEED 10              /* Q10 per vblank: 0.6 m/s */
/* the heading (1024ths, as the camera's yaw: forward is (sin, -cos)) of a direction (x, z) */
static int32_t
_angle_of(int32_t dx, int32_t dz)
{
    int32_t best = 0, bd = -0x7FFFFFFF;
    for (int32_t y = 0; y < 1024; y += 4) {
        const int32_t d = (dx * _sin(y) - dz * _cos(y)) >> 4;
        if (d > bd) { bd = d; best = y; }
    }
    return best;
}


/* Marley's scene, once he's in the doorway: each line after the one before it (and its gap); some
 * wait for something (him sat; you at the window, after he's gone), some set something going (he
 * sits; he screams, his jaw drops and he points). The next line is read off the disc while one plays. */
static void
_scene_update(uint32_t dt)
{
    if (_point_t >= 0) _point_t += (int32_t)dt;
    if (!SCENE_ON) return;
    const uint16_t *st = scene_step[_sc];
    if (_sc_said) {
        /* the scream: jaw and arm, with the cry itself (after his reverb's swell into it) */
        if (st[3] == 2 && _point_t < 0 && audio_bark_at() >= SND_SCREAM_AT) _point_t = 0;
        if (audio_bark_busy()) return;
        if (st[3] == 1) _m_may_sit = true;                                     /* "I can." */
        _sc++;
        _sc_said = false;
        _sc_wait = 0;
        if (_sc == SCENE_N) audio_music(CAROL_DELAY);       /* his last word: the music box, softly */
        return;
    }
    audio_prefetch(st[0]);
    if (st[2] == 1 && !_m_sat) return;
    if (st[2] == 2 && !(_mphase == MP_GONE && level_wp_room[_wp] == ROOM_SITTING && _cam_z > WINDOW_Z)) return;
    if (audio_bark_busy()) return;
    _sc_wait += (int32_t)dt;
    if (_sc_wait < (int32_t)st[1]) return;
    audio_bark(st[0]);
    _sc_said = true;
    if (_sc + 1 < SCENE_N) audio_prefetch(scene_step[_sc + 1][0]);
}

static void
_ghost_update(void)
{
    _ghost_on = false;
#ifdef TEST_GHOST_T
    _ghost_t = TEST_GHOST_T;               /* test builds: held at this point of the event */
#endif
    {   /* the bell rocks on its spring as the orb gathers, then dies away */
        /* softly at first, then wildly, to the bang: then still, all at once (the bells all stop together) */
        int32_t a = 0;
        if (_ghost_t >= 0 && _ghost_t < EV_ORB) {
            const int32_t env = 6 + (_ghost_t * _ghost_t * 44) / (EV_ORB * EV_ORB);
            a = (_sin((_ghost_t * 14) & 1023) * env) >> 14;
        }
        _bell_swing = a;
    }
    if (_ghost_t < 0) return;
    /* his sprites are in VDP1 VRAM while he's about and you're in the sitting-room; leave it and he's
     * gone (the textures you'd see out there come back) */
    if (_mphase != MP_GONE && level_wp_room[_wp] != ROOM_SITTING) { _mphase = MP_GONE; _fire_lit = true; _candle_out = false; }
#ifdef TEST_MPHASE
    _marley_load(true);
#else
    _marley_load(_mphase != MP_GONE);
#endif
    if (_ghost_t < EV_ORB) {
        /* the bell's orb: it gathers at the bell, then shoots to the door, carrying the light */
        int32_t p[3];
        int32_t size = 60 + _ghost_t;                                   /* grows as it gathers (Q10 m) */
        if (_ghost_t < EV_BELL) {
            p[0] = _bell[0]; p[1] = _bell[1]; p[2] = _bell[2];
            _ghost_i8 = 8 * _ghost_t;
        } else {
            const int32_t f = ((_ghost_t - EV_BELL) * 256) / (EV_ORB - EV_BELL);   /* Q8 */
            const int32_t e = (f * f * (768 - 2 * f)) >> 16;                     /* smoothstep */
            for (uint32_t k = 0; k < 3; k++) p[k] = _bell[k] + (((_door[k] - _bell[k]) * e) >> 8);
            p[1] += (_sin(f * 2) * 300) >> 14;                                    /* an arc */
            size = 150;
            _ghost_i8 = 720;
        }
        _gpos[0] = p[0]; _gpos[1] = p[1]; _gpos[2] = p[2];
        _ghost_on = true;
        const int32_t rx = _m[0][0], rz = _m[0][2];
        const int32_t ox = (int32_t)(((int64_t)rx * size) >> 16), oz = (int32_t)(((int64_t)rz * size) >> 16);
        const int32_t c[4][3] = { { p[0] - ox, p[1] + size, p[2] - oz }, { p[0] + ox, p[1] + size, p[2] + oz },
                                  { p[0] + ox, p[1] - size, p[2] + oz }, { p[0] - ox, p[1] - size, p[2] - oz } };
        _fx_quad(c, FL_OFF_ORB, 16, 16, FL_CB_ORB);
        return;
    }
    /* where along the path, from the time since he came (a glide) */
    int32_t dist = (_ghost_t - EV_ORB) * GHOST_SPEED, gx = _gpath[GPATH_N - 1][0], gz = _gpath[GPATH_N - 1][1];
    int32_t fdx = 0, fdz = 0;                           /* the way he faces: where he's going */
    bool seated = true;
    for (uint32_t i = 0; i + 1 < GPATH_N; i++) {
        const int32_t dx = _gpath[i + 1][0] - _gpath[i][0], dz = _gpath[i + 1][1] - _gpath[i][1];
        const int32_t len = (int32_t)_isqrt((uint32_t)(dx * dx + dz * dz));
        if (dist < len) {
            gx = _gpath[i][0] + (dx * dist) / len;
            gz = _gpath[i][1] + (dz * dist) / len;
            fdx = dx; fdz = dz;
            seated = false;
            break;
        }
        dist -= len;
    }
    /* at the chair: he turns to Scrooge and settles, lower, nearly still, as if resting on it */
    static int32_t rest = 0;
    if (seated) { fdx = _scrooge[0] - gx; fdz = _scrooge[1] - gz; if (_m_may_sit) rest += 2; } else rest = 0;
    _m_sat = rest >= 60;
    if (_sc < 0) { _sc = 0; _sc_said = false; _sc_wait = 0; }      /* he's here: the scene begins */
    const int32_t sf = (rest > 60 ? 60 : rest) * 256 / 60;
    const int32_t se = (sf * sf * (768 - 2 * sf)) >> 16;                   /* smoothstep, Q8 */
    const int32_t drop = (300 * se) >> 8, amp = 25 - ((22 * se) >> 8);    /* 30 cm; bob 2.5 cm -> 3 mm */
    /* the fire leaps up as he comes into the room */
    static bool leapt = false;
    if (!leapt && gx > 2560) { leapt = true; _leap = 70; }
    const int32_t bob = (_sin((int32_t)(_ghost_t * 6) & 1023) * amp) >> 14;
    const int32_t floor_y = 3379;                       /* the first floor */
    _gpos[0] = gx; _gpos[1] = floor_y + 1150 - drop; _gpos[2] = gz;
    _ghost_i8 = 900 + ((_sin((int32_t)(_ghost_t * 3) & 1023) * 160) >> 14);   /* a slow pulse */
    _ghost_on = true;
    /* with his scream (_scene_update) he points, past you, at the window, and the phantoms begin
     * outside; his jaw drops (the book: "its lower jaw dropped down upon its breast"). He stays until you
     * stand up (only to your right, towards the window, while he's there): then he's gone and the fire
     * lights itself (_prompt_action). */
    if (_mphase == MP_NONE) _mphase = MP_ARRIVE;
#ifdef TEST_MPHASE
    _mphase = TEST_MPHASE;
#endif
    const bool pointing = _point_t >= 0;      /* from his scream */
    _marley_points = pointing;
    if (pointing && _proc_t < 0) _proc_t = 0;
    if (_mphase == MP_GONE) { _ghost_on = false; return; }
    uint32_t spr = 0;                                   /* fl_gs: front, turned 30, 60, 90, pointing, jaw dropped,
                                                           jaw half open; front .. 90 talking */
    int32_t view = 0;
    if (pointing) {
        /* with his scream the jaw drops through its half-open frame (a fifth of a second). Before
         * that it's bound up in his kerchief (the book), so it doesn't move while he speaks */
        spr = _point_t >= 12 ? 5 : _point_t >= 6 ? 6 : 4;
#ifdef TEST_SPR
        spr = TEST_SPR;                                 /* test builds: hold one of his pictures */
#endif
    } else {
        /* Doom's rule: he has a heading of his own (where he's going; at the chair, towards Scrooge),
         * turned to smoothly (at most ~4 degrees a frame), and the view is the angle between it and
         * the way from him to you: his body turned 0, 30, 60 or 90 degrees (past 90, still 90; only
         * his head always to you), mirrored when he heads to your left. (The thresholds lean
         * towards the profile: the 30 and 60 degree drawings are turned less than they say.) */
        static int32_t face = -1;
        const int32_t want = _angle_of(fdx, fdz);
        if (face < 0) face = want;
        int32_t turn = ((want - face + 512) & 1023) - 512;
        if (turn > 12) turn = 12; else if (turn < -12) turn = -12;
        face = (face + turn) & 1023;
        const int32_t d = ((_angle_of(_cam_x - gx, _cam_z - gz) - face + 512) & 1023) - 512;
        const int32_t ad = d < 0 ? -d : d;
        view = ad < 28 ? 0 : ad < 71 ? 1 : ad < 128 ? 2 : 3;                   /* 10, 25, 45 degrees */
        if (d < 0) view = -view;                     /* (the drawings face your right: mirrored to face your left) */
        spr = (uint32_t)(view < 0 ? -view : view);
        /* his jaw works as he speaks: half open on each syllable (gen/sound.h snd_mouth, from the
         * dry take), the same view with its mouth open (fl_gs 7..10). The kerchief bound round his
         * chin (the book) gives that much */
        if (SCENE_ON && _sc_said && scene_mouth[_sc][1]) {
            const int32_t at = audio_bark_at();
            const uint32_t f = (uint32_t)at / 2, b = scene_mouth[_sc][0] + f;     /* (30 a second) */
            if (at >= 0 && f < scene_mouth[_sc][1] && ((snd_mouth[b >> 3] >> (b & 7)) & 1)) spr += 7;
        }
#ifdef TEST_TALK
        if ((_ghost_t / 6) % 2) spr = (uint32_t)(view < 0 ? -view : view) + 7;   /* test builds: the jaw works */
#endif
    }
    /* the sprite: upright, facing you (the view's right across, up the world's up); 1.8 m from his
     * head to the chain's end; the head (fl_gs[.][3] across) over his place; mirrored by swapping
     * its sides */
    const int32_t wid = (int32_t)fl_gs[spr][2] * 1843 / FL_GHOST_H, h = 1843;
    const int32_t base = floor_y + 30 + bob - drop;
    const int32_t wl = (wid * (int32_t)fl_gs[spr][3]) >> 8, wr = wid - wl;
    const int32_t rx = view < 0 ? -_m[0][0] : _m[0][0], rz = view < 0 ? -_m[0][2] : _m[0][2];   /* right, Q16 */
    const int32_t lx = (int32_t)(((int64_t)rx * wl) >> 16), lz = (int32_t)(((int64_t)rz * wl) >> 16);
    const int32_t qx = (int32_t)(((int64_t)rx * wr) >> 16), qz = (int32_t)(((int64_t)rz * wr) >> 16);
    const int32_t c[4][3] = { { gx - lx, base + h, gz - lz }, { gx + qx, base + h, gz + qz },
                              { gx + qx, base, gz + qz }, { gx - lx, base, gz - lz } };
    /* a Pepper's ghost: the dark is clear (index 0); the whole figure half-transparent through his
     * VDP1 palette; then its highlights again, opaque and unhalved (a colour bank), in the same depth
     * slot just after it */
    fx_t *f = _fx_quad(c, MARLEY_OFF(fl_gs[spr][0]), fl_gs[spr][2], FL_GHOST_H, FL_CB_GHOST);
    if (f) {
        f->mesh = 1;
        f->colr = (uint16_t)(_clut_colr0 + LEVEL_NUM_PAL * 4);
        _fx_quad(c, MARLEY_OFF(fl_gs[spr][1]), fl_gs[spr][2], FL_GHOST_H, FL_CB_GHOST);
    }
}

/* Billboards (level_bill, from tools/level/level.json): pictures standing upright, turned to face
 * you, in the rooms you can see, lit as the arm is: the candle (unshadowed), the fire, Marley and the
 * night's ambient at their middle, one gouraud colour for the whole picture */
static uint32_t
_point_light(int32_t i8, const int32_t *src, const int32_t *p)
{
    const int32_t dx = src[0] - p[0], dy = src[1] - p[1], dz = src[2] - p[2];
    const uint32_t d2 = (uint32_t)(dx * dx + dy * dy + dz * dz);
    const uint32_t idx = d2 >> 14;
    if (idx >= LEVEL_FALLOFF_SIZE || i8 <= 0) return 0;
    const int32_t nd = (int32_t)_isqrt(d2);                          /* (facing the light) */
    return (uint32_t)(((int64_t)((i8 * nd) << 9) * (level_falloff[idx] << 1)) >> 32);
}

static void
_props_update(void)
{
    static const int32_t fire[3] = { FIRE_X, FIRE_Y, FIRE_Z };
    const int32_t crx = _m[0][0], crz = _m[0][2];
    for (uint32_t i = 0; i < LEVEL_NUM_BILL; i++) {
        const int32_t *b = &level_bill[i * 12];
        if (((uint32_t)b[8] & _rooms_reached) == 0) continue;
        const int32_t mid[3] = { b[0], b[1] + b[4] / 2, b[2] };
        const uint32_t e = _point_light(_candle_i8, _candle, mid);
        const uint32_t ef = _fire_on ? _point_light(_fire_i8, fire, mid) : 0;
        const uint32_t eg = _ghost_on ? _point_light(_ghost_i8, _gpos, mid) : 0;
        uint8_t sc[3], m[3];
        for (uint32_t k = 0; k < 3; k++) {
            uint32_t l = ((e * _candle_col[k]) >> 8) + _ambient[k] * 2 + ((ef * _fire_col[k]) >> 8) + ((eg * _ghost_col[k]) >> 8);
            if (l > 32767) l = 32767;
            sc[k] = _scale_lut[l >> 4];
            m[k] = (uint8_t)(((uint32_t)b[7] >> (5 * k)) & 31);
        }
        int32_t c[4][3];
        if (b[9] == 0 && b[10] == 0) {
            /* turned to face you (about the upright) */
            const int32_t ox = (int32_t)(((int64_t)crx * b[3]) >> 16), oz = (int32_t)(((int64_t)crz * b[3]) >> 16);
            const int32_t cc[4][3] = { { b[0] - ox, b[1] + b[4], b[2] - oz }, { b[0] + ox, b[1] + b[4], b[2] + oz },
                                       { b[0] + ox, b[1], b[2] + oz }, { b[0] - ox, b[1], b[2] - oz } };
            memcpy(c, cc, sizeof(c));
        } else {
            /* flat to its wall (right: b[9], b[10], Q14); a swinging one rocks about its top middle */
            const int32_t a = (b[11] & 1) ? _bell_swing : 0;
            const int32_t sn = _sin(a & 1023), cs = _cos(a & 1023);        /* Q14 */
            const int32_t top = b[1] + b[4];
            static const int32_t cu[4] = { -1, 1, 1, -1 }, cv[4] = { 0, 0, -1, -1 };
            for (uint32_t k = 0; k < 4; k++) {
                const int32_t u = cu[k] * b[3], v = cv[k] * b[4];      /* across, up from the pivot */
                const int32_t ur = (u * cs - v * sn) >> 14, vr = (u * sn + v * cs) >> 14;
                c[k][0] = b[0] + ((ur * b[9]) >> 14);
                c[k][1] = top + vr;
                c[k][2] = b[2] + ((ur * b[10]) >> 14);
            }
        }
        /* sorted half a metre nearer than its middle: standing by a wall or on a floor, it turns into
         * them as you walk round it (by their middles the wall's quads would come out nearer) */
        _fx_bias = 512;
        fx_t *f = _fx_quad(c, 0, 8, 1, 0);
        _fx_bias = 0;
        if (!f) continue;
        f->mesh = 2;
        f->srca = (uint16_t)(_tex_srca0 + ((uint32_t)b[5] >> 16));
        f->size = (uint16_t)b[5];
        f->colr = (uint16_t)(_clut_colr0 + (b[6] & 0x7F) * 4);
        f->grd = _gouraud_colour(sc, m);
    }
}

/* The phantoms beyond the sitting-room windows: a line of them drifting west across the night, 8 m
 * out (well beyond the candle's reflections), each a few metres apart at one depth so they never
 * cross; and below, across the street, the woman and her infant on a doorstep. Opaque, dim blue. */
#define PH_LINE 9                   /* in the line at once */
#define PH_SPAN 18432               /* the line's length (Q10 m): from map x 14 to -4 */
static void
_phantoms_update(void)
{
#ifdef TEST_PROC
    if (_proc_t < 0) _proc_t = TEST_PROC;  /* test builds: the phantoms passing, this far in */
#endif
    if (_proc_t < 0) return;
    _proc_t += 2;
    _hide_glass = 1;
    const int32_t rx = _m[0][0], rz = _m[0][2];          /* the view's right, Q16 */
    for (int32_t i = 0; i <= PH_LINE; i++) {
        /* (fl_ph: five phantoms, then the woman under her lamp) */
        const uint32_t k = i < PH_LINE ? (uint32_t)i % (FL_PH_N - 1) : (uint32_t)(FL_PH_N - 1);
        uint16_t cb = FL_CB_PHANTOM;
        int32_t x, y, z;
        if (i == PH_LINE) {                                /* the woman on the doorstep across the street */
            x = 5530; y = 0; z = 9420; cb = FL_CB_WOMAN;
        } else {
            /* all drift at 0.45 m/s, spaced evenly (one speed, so they never close up), and wrap */
            x = 14336 - (int32_t)(((uint32_t)(_proc_t * 8) + (uint32_t)i * (PH_SPAN / PH_LINE)) % PH_SPAN);
            /* each at its own height, and slowly rising and sinking (2026-12-17: they lined up on the
             * sash's meeting rail; spread both ways, so some still pass the fanlight over the front
             * door), with a little bob */
            y = 3900 + ((i * 397) % 1400) + ((_sin((int32_t)((_proc_t / 3 + i * 307) & 1023)) * 520) >> 14)
                + ((_sin((int32_t)((_proc_t * 5 + i * 211) & 1023)) * 90) >> 14);
            z = 8192;
        }
        const int32_t hh = (int32_t)fl_ph[k][3], hw = (hh * (int32_t)fl_ph[k][1]) / (int32_t)fl_ph[k][2] / 2;
        const int32_t ox = (int32_t)(((int64_t)rx * hw) >> 16), oz = (int32_t)(((int64_t)rz * hw) >> 16);
        const int32_t c[4][3] = { { x - ox, y + hh, z - oz }, { x + ox, y + hh, z + oz },
                                  { x + ox, y, z + oz }, { x - ox, y, z - oz } };
        _fx_quad(c, fl_ph[k][0], fl_ph[k][1], fl_ph[k][2], cb);
    }
}

/* This frame's fire (its light and flames) and the candle's reflections in the windows. */
static void
_fx_update(void)
{
    _n_fx = 0;
    /* (vblanks: 30 fps). The bell's line sets the pace: the orb waits for it to sound (a moment, if
     * it's still coming off the disc), so the bang lands as he appears */
    {
        static int32_t held = 0;
        if (_ghost_t > 0 || (_ghost_t == 0 && (audio_bark_sounding() || (held += 2) > 90))) _ghost_t += 2;
    }
    if (_leap > 0) _leap -= 2;
    /* the fire: lit or embers, flickering (a random walk), wherever the sitting-room is in view */
    const bool room = (_rooms_reached & (1u << ROOM_SITTING)) != 0;
    _fire_on = room && _fire_lit;
#ifdef NO_FIRE
    _fire_on = false;                       /* test builds: measure without the fire */
#endif
    {
        static uint32_t seed = 4242;
        static int32_t walk = 0;
        seed = seed * 1103515245u + 12345u;
        walk += (int32_t)((seed >> 16) % 41) - 20;
        if (walk > 60) walk = 60; else if (walk < -60) walk = -60;
        if (_fire_lit) {
            _fire_i8 = FIRE_I8_LIT + walk * 2 + (_leap > 0 ? FIRE_I8_LIT * _leap / 70 : 0);   /* (it leaps) */
            _fire_col[0] = 256; _fire_col[1] = 104; _fire_col[2] = 24;
        } else {
            _fire_i8 = FIRE_I8_EMBERS + walk / 4;
            _fire_col[0] = 256; _fire_col[1] = 52; _fire_col[2] = 8;
        }
    }
    /* the coal and the grate's colours: cold, or towards their lit colours with the fire's flicker */
    {
        const int32_t g = _fire_lit ? 150 + (_fire_i8 - FIRE_I8_LIT) / 2 : 0;     /* Q8: the coal, ~60% */
        volatile uint16_t * const cram = (volatile uint16_t *)VDP2_CRAM_ADDR(FLAME_CRAM);
        for (uint32_t i = 0; i < 16; i++) {
            for (uint32_t k = 0; k < 2; k++) {
                const uint16_t c0 = k ? fl_cram_coal_cold[i] : fl_cram_grate_cold[i];
                const uint16_t c1 = k ? fl_cram_coal_lit[i] : fl_cram_grate_lit[i];
                const int32_t gk = k ? g : g / 2;                                    /* the grate's sheen half that */
                uint16_t out = 0;
                for (uint32_t sh = 0; sh < 15; sh += 5) {
                    const int32_t a0 = (c0 >> sh) & 31, a1 = (c1 >> sh) & 31;
                    out |= (uint16_t)((a0 + (((a1 - a0) * gk) >> 8)) << sh);
                }
                cram[(k ? FL_CB_COAL : FL_CB_GRATE) - FLAME_CRAM + i] = out;
            }
        }
    }
    if (room) {
        /* the coal heap, then the grate's front before it (map: grate x 7.36, coal 7.47; across
         * y 2.16..2.94 and 2.22..2.88; up from the hearth) */
        static const int32_t coal[4][3] = { { 7649, 3653, -2949 }, { 7649, 3653, -2273 }, { 7649, 3389, -2273 }, { 7649, 3389, -2949 } };
        static const int32_t grate[4][3] = { { 7537, 3830, -3011 }, { 7537, 3830, -2212 }, { 7537, 3381, -2212 }, { 7537, 3381, -3011 } };
        _fx_quad(coal, FL_OFF_COAL, FL_COAL_W, FL_COAL_H, FL_CB_COAL);
        if (_fire_lit) {
            /* five tongues along the coal, each its own size, speed and phase */
            static const int16_t ty[5] = { -2400, -2505, -2611, -2716, -2822 };   /* game z, across the grate */
            static const uint8_t ph[5] = { 0, 3, 6, 1, 4 }, rate[5] = { 4, 3, 5, 3, 4 };
            static const int16_t hb[5] = { 130, 190, 280, 210, 140 }, wb[5] = { 70, 85, 110, 90, 75 };
            for (uint32_t i = 0; i < 5; i++) {
                const uint32_t t = _vb_total / rate[i] + ph[i] * 7;
                const int32_t h = (hb[i] + (int32_t)((t * 37 + i * 53) % 90) - 45) * (256 + (_leap > 0 ? _leap * 3 : 0)) / 256;
                const int32_t w[3] = { FIRE_X - 10, 3615, ty[i] };
                _fx_flame(w, 0, h, wb[i], (int32_t)((t * 13 + i * 29) % 61) - 30, t + ph[i], FL_CB, 0, FL_OFF_FIRE);
            }
        }
        _fx_quad(grate, FL_OFF_GRATE, FL_GRATE_W, FL_GRATE_H, FL_CB_GRATE);
    }
    _ghost_update();
    _phantoms_update();
    _props_update();
    /* the candle in each window pane: mirrored across the glass; drawn where the eye's line to the
     * mirrored flame crosses the pane (if it does), one bucket nearer than the glass, dim */
    for (uint32_t i = 0; i < LEVEL_NUM_WIN && !_candle_out; i++) {
        const int16_t *wn = &level_win[i * 6];
        const int32_t gz = wn[0], s = wn[5];
        if ((_cam_z - gz) * s <= 0 || (_candle[2] - gz) * s <= 0) continue;
        const int32_t mz = 2 * gz - _candle[2];
        const int32_t den = mz - _cam_z;
        if (den == 0) continue;
        const int32_t tq = ((gz - _cam_z) << 12) / den;                  /* Q12 */
        const int32_t px = _cam_x + (((_candle[0] - _cam_x) * tq) >> 12);
        const int32_t py = _cam_y + (((_candle[1] - _cam_y) * tq) >> 12);
        if (px < wn[1] + 40 || px > wn[2] - 40 || py < wn[3] + 40 || py > wn[4] - 40) continue;
        const int32_t dx = _candle[0] - _cam_x, dy = _candle[1] - _cam_y, dzm = mz - _cam_z;
        if (dx > 16384 || dx < -16384 || dzm > 16384 || dzm < -16384) continue;        /* 16 m */
        const int32_t zm = (int32_t)(((int64_t)_m[2][0] * dx + (int64_t)_m[2][1] * dy + (int64_t)_m[2][2] * dzm) >> 16);
        if (zm < NEAR_Z) continue;
        const int32_t w[3] = { px, py - 16, gz };
        const int32_t st = 256 + ((_flean_x < 0 ? -_flean_x : _flean_x) + (_flean_y < 0 ? -_flean_y : _flean_y)) / 2;
        _fx_flame(w, zm, (76 * st) >> 8, 28, _flean_x * 4, _vb_total / 5, FL_CB_CANDLE_DIM, 1, FL_OFF_CANDLE);   /* a touch bigger */
    }
}

/* ---------------------------------------------------------------- VDP1 */
static inline int16_t
_clampc(int32_t v)
{
    return (int16_t)(v > COORD_LIMIT ? COORD_LIMIT : (v < -COORD_LIMIT ? -COORD_LIMIT : v));
}

static inline uint16_t
_gouraud_colour(const uint8_t *scale, const uint8_t *m)
{
    return (uint16_t)(0x8000 | (_g_lut[m[2]][scale[2]] << 10) | (_g_lut[m[1]][scale[1]] << 5) |
                      _g_lut[m[0]][scale[0]]);
}

/* Quads that survived the cull this frame: index | QV_NEAR if a corner is behind the near plane */
static void
_emit(uint32_t e0, uint32_t e1)
{
    static const vdp1_cmdt_draw_mode_t mode = { .cc_mode = 4 };   /* gouraud */
    vdp1_cmdt_t * const cmdts = &_cmdt_list->cmdts[0];

    /* depth order: chain the quad commands far to near with jump links, each bucket's master quads
     * then its slave quads (what the slave wrote is read uncached: this CPU's cache may hold old
     * copies). Slots between the master's end and the slave's start are never linked. */
    const uint16_t * const bh0 = _ctx[0].bucket_head;
    const uint16_t * const bh1 = (const uint16_t *)(CPU_CACHE_THROUGH | (uintptr_t)_ctx[1].bucket_head);
    const uint16_t * const qn = (const uint16_t *)(CPU_CACHE_THROUGH | (uintptr_t)_qnext);
    uint16_t *link = &cmdts[ORDER_LOCAL].cmd_link;
    const uint32_t first = _link0 + ORDER_FIRST_QUAD * 4;   /* links count 8-byte units */
    uint32_t fi = 0;
    for (int32_t b = NBUCKETS - 1; b >= 0; b--) {
        for (uint32_t i = bh0[b]; i != 0xFFFF; i = _qnext[i]) {
            *link = (uint16_t)(first + i * 4);
            link = &cmdts[ORDER_FIRST_QUAD + i].cmd_link;
        }
        for (uint32_t i = bh1[b]; i != 0xFFFF; i = qn[i]) {
            *link = (uint16_t)(first + i * 4);
            link = &cmdts[ORDER_FIRST_QUAD + i].cmd_link;
        }
        while (fi < _n_fx && _fx[fi].bucket == (uint32_t)b) {    /* flame sprites at this depth */
            *link = (uint16_t)(first + (e1 + fi) * 4);
            link = &cmdts[ORDER_FIRST_QUAD + e1 + fi].cmd_link;
            fi++;
        }
    }
    *link = (uint16_t)(first + (e1 + _n_fx) * 4);   /* then the arm, candle and flame, in order */

    static const vdp1_cmdt_draw_mode_t fl_mode = {
        .cc_mode = 0, .color_mode = VDP1_CMDT_CM_CB_16, .trans_pixel_disable = 0, .end_code_disable = 1
    };
    static const vdp1_cmdt_draw_mode_t bill_mode = {
        .cc_mode = 4, .color_mode = VDP1_CMDT_CM_CLUT_16, .trans_pixel_disable = 0, .end_code_disable = 1
    };
    static const vdp1_cmdt_draw_mode_t ghost_mode = {
        .cc_mode = VDP1_CMDT_CC_HALF_TRANSPARENT, .color_mode = VDP1_CMDT_CM_CLUT_16,
        .trans_pixel_disable = 0, .end_code_disable = 1
    };
    for (uint32_t i = 0; i < _n_fx; i++) {
        const fx_t *f = &_fx[i];
        vdp1_cmdt_t *c = &cmdts[ORDER_FIRST_QUAD + e1 + i];
        const uint16_t keep = c->cmd_link;
        memset(c, 0, sizeof(*c));
        vdp1_cmdt_distorted_sprite_set(c);
        vdp1_cmdt_draw_mode_set(c, f->mesh == 2 ? bill_mode : (f->mesh ? ghost_mode : fl_mode));
        if (f->mesh == 2) {                     /* a billboard: lit by a gouraud table of one colour */
            c->cmd_grda = (uint16_t)(_grda0 + e1 + i);
            for (uint32_t k = 0; k < 4; k++) _gouraud[e1 + i].colors[k].raw = f->grd;
        }
        c->cmd_colr = f->colr;
        c->cmd_srca = f->srca;
        c->cmd_size = f->size;
        vdp1_cmdt_vtx_set(c, f->pts);
        vdp1_cmdt_link_type_set(c, VDP1_CMDT_LINK_TYPE_JUMP_ASSIGN);
        c->cmd_link = keep;
    }

    /* the arm, candle and flame: always in front, after the slave's slots */
    static const vdp1_cmdt_draw_mode_t flame_mode = { .cc_mode = 0 };
    uint32_t slot = e1 + _n_fx;
    for (uint32_t i = 0; i < _n_extra; i++) {
        const extra_t *x = &_extra[i];
        vdp1_cmdt_t *c = &cmdts[ORDER_FIRST_QUAD + slot];
        memset(c, 0, sizeof(*c));
        if (x->gouraud == 2) {                                   /* the candle's flame sprite */
            vdp1_cmdt_distorted_sprite_set(c);
            vdp1_cmdt_draw_mode_set(c, fl_mode);
            c->cmd_colr = x->colour;
            c->cmd_srca = x->srca;
            c->cmd_size = x->size;
            vdp1_cmdt_vtx_set(c, x->pts);
            slot++;
            continue;
        }
        vdp1_cmdt_polygon_set(c);
        vdp1_cmdt_color_set(c, (rgb1555_t) { .raw = x->colour });
        vdp1_cmdt_vtx_set(c, x->pts);
        if (x->gouraud) {
            vdp1_cmdt_draw_mode_set(c, mode);
            c->cmd_grda = (uint16_t)(_grda0 + slot);
            for (uint32_t k = 0; k < 4; k++) _gouraud[slot].colors[k].raw = x->g[k];
        } else {
            vdp1_cmdt_draw_mode_set(c, flame_mode);
        }
        slot++;
    }
    vdp1_cmdt_end_set(&cmdts[ORDER_FIRST_QUAD + slot]);
    _cmdt_list->count = ORDER_FIRST_QUAD + slot + 1;

    /* The command list is uploaded (and may start plotting) immediately, while the DMA queue
     * only runs at VBLANK-IN, so queued gouraud tables could land after the VDP1 has used
     * them. Instead: wait for the previous frame's VDP1 work, write the tables, then upload. */
    const uint16_t tvw = cpu_frt_count_get();
    vdp1_sync_wait();
    _t_vwait = (uint16_t)(cpu_frt_count_get() - tvw);
    {   /* the master's tables, then the slave's and the arm's (read uncached) */
        volatile uint32_t *dst = (volatile uint32_t *)&_vram.gouraud_base[_gouraud_half ? 1024 : 0];
        const uint32_t *src = (const uint32_t *)_gouraud;
        for (uint32_t i = 0; i < e0 * 2; i++) dst[i] = src[i];
        const uint32_t *src1 = (const uint32_t *)(CPU_CACHE_THROUGH | (uintptr_t)_gouraud);
        for (uint32_t i = MAXQ_HALF * 2; i < slot * 2; i++) dst[i] = src1[i];
    }
    vdp1_sync_cmdt_list_put(_cmdt_list, 0);
    vdp1_sync_render();
    vdp1_sync();
}

/* The level's textures into VDP1 VRAM from low work RAM: the strips seen from the sitting-room, their
 * column copies, then the swappable strips (none seen from there) and theirs. swap_only: just those
 * (after Marley's sprites were over them). */
static void
_tex_upload(bool swap_only)
{
    uint8_t * const vb = (uint8_t *)_vram.texture_base;
    if (!swap_only) memcpy(vb, level_tex, LEVEL_TEX_SPLIT);
    memcpy(vb + LEVEL_SWAP_VRAM, (const uint8_t *)level_tex + LEVEL_TEX_SPLIT, LEVEL_TEX_BYTES - LEVEL_TEX_SPLIT);
    /* column copies of the strips (8 texels wide, one after another), for splitting near quads */
    for (uint32_t k = 0; k < LEVEL_NUM_COLSTRIPS; k++) {
        /* (source in level_tex, row words, rows, copy in VRAM, column words), in 16-bit words */
        const uint32_t *cs = &level_colstrip[k * 5];
        if (swap_only && cs[3] * 2 < LEVEL_SWAP_VRAM) continue;
        const uint16_t *src = &level_tex[cs[0]];
        const uint32_t w = cs[1], rows = cs[2], cwds = cs[4];
        volatile uint16_t *dst = (volatile uint16_t *)_vram.texture_base + cs[3];
        for (uint32_t c = 0; c < w / cwds; c++)
            for (uint32_t r = 0; r < rows; r++)
                for (uint32_t x = 0; x < cwds; x++)
                    *dst++ = src[r * w + c * cwds + x];
    }
}

/* Marley's sprites go over the swappable textures while he's about (none can be seen from the
 * sitting-room, where you are), and those come back from work RAM when he's gone */
_Static_assert(FL_MARLEY_BYTES <= LEVEL_SWAP_BYTES, "Marley's sprites exceed the swappable textures");
static bool _marley_in;

static void
_marley_load(bool in)
{
    if (in == _marley_in) return;
    if (in) memcpy((uint8_t *)_vram.texture_base + LEVEL_SWAP_VRAM, fl_marley, FL_MARLEY_BYTES);
    else _tex_upload(true);
    _marley_in = in;
}

static void
_init_vdp1(void)
{
    static const int16_vec2_t system_clip = INT16_VEC2_INITIALIZER(SCREEN_W - 1, SCREEN_H - 1);
    static const int16_vec2_t local = INT16_VEC2_INITIALIZER(SCREEN_W / 2, SCREEN_H / 2);

    vdp1_env_t env;
    vdp1_env_default_init(&env);
    env.erase_color = RGB1555(1, 0, 0, 0);
    env.color_mode = VDP1_ENV_COLOR_MODE_RGB_PALETTE;   /* RGB pixels and palette pixels mixed */
    vdp1_env_set(&env);

    /* command tables for every quad, two halves of 1024 gouraud tables, small texture area */
    /* command tables, a big texture area for the per-quad textures, two halves of 1024
     * gouraud tables, CLUT space */
    /* (rounded to 32 bytes: the colour tables follow the gouraud tables, and the VDP1 ignores the
     * low bits of a table's address: a table 16 bytes off read half its neighbour's colours) */
    vdp1_vram_partitions_set(CMDT_COUNT + 8, (LEVEL_TEX_AREA + FL_TEX_BYTES + 31) & ~31, 2048, 256);

    /* Variable frame rate, capped at 30 Hz: frame buffers only swap once plotting has finished.
     * libyaul's default (auto) swaps every field regardless, which cut the end off the draw list
     * (always the nearest quads) whenever a frame took more than 1/60 s: the flickering holes. */
    vdp1_sync_interval_set(-2);
    vdp1_vram_partitions_get(&_vram);

    /* upload every quad's texture (and the swappable ones again after Marley: see _tex_upload) */
    _Static_assert(LEVEL_TEX_TOTAL <= LEVEL_TEX_AREA, "textures exceed the VDP1 texture area");
    _tex_upload(false);
    _tex_srca0 = (((uintptr_t)_vram.texture_base) >> 3) & 0xFFFF;
    /* the flame's frames, after the level's textures */
    memcpy((uint8_t *)_vram.texture_base + LEVEL_TEX_AREA, fl_tex, sizeof(fl_tex));
    _fl_srca0 = _tex_srca0 + LEVEL_TEX_AREA / 8;
    /* the materials' palettes (16 colours each) */
    _Static_assert(LEVEL_NUM_PAL <= 256, "more palettes than the colour-table area holds");
    memcpy(_vram.clut_base, level_clut, LEVEL_NUM_PAL * 32);
    memcpy(&_vram.clut_base[LEVEL_NUM_PAL], fl_lut_ghost, 32);    /* Marley's (half-transparent) */
    _clut_colr0 = (((uintptr_t)_vram.clut_base) >> 3) & 0xFFFF;
    assert((((uintptr_t)_vram.clut_base) & 31) == 0);

    /* our own list: libyaul's allocator draws from a small fixed pool */
    static vdp1_cmdt_t cmdt_buf[CMDT_COUNT] __aligned(32);
    static vdp1_cmdt_list_t cmdt_list;
    cmdt_list.cmdts = cmdt_buf;
    cmdt_list.count = 0;
    _cmdt_list = &cmdt_list;
    memset(&_cmdt_list->cmdts[0], 0, sizeof(vdp1_cmdt_t) * CMDT_COUNT);
    vdp1_cmdt_t *cmdts = &_cmdt_list->cmdts[0];
    vdp1_cmdt_system_clip_coord_set(&cmdts[ORDER_SYSTEM_CLIP]);
    vdp1_cmdt_vtx_system_clip_coord_set(&cmdts[ORDER_SYSTEM_CLIP], system_clip);
    vdp1_cmdt_local_coord_set(&cmdts[ORDER_LOCAL]);
    vdp1_cmdt_vtx_local_coord_set(&cmdts[ORDER_LOCAL], local);
    vdp1_cmdt_end_set(&cmdts[ORDER_FIRST_QUAD]);
    _cmdt_list->count = ORDER_FIRST_QUAD + 1;

    /* the local-coordinates command jumps to the farthest quad (link set each frame) */
    vdp1_cmdt_link_type_set(&cmdts[ORDER_LOCAL], VDP1_CMDT_LINK_TYPE_JUMP_ASSIGN);
    /* vdp1_sync_cmdt_list_put(list, 0) uploads to the start of VDP1 VRAM (not _vram.cmdt_base,
     * which libyaul reports as VRAM + 0x20): links count from there */
    _link0 = (uint16_t)(((uintptr_t)VDP1_VRAM(0) >> 3) & 0xFFFF);

    /* command words for quads, from libyaul's own setters */
    {
        static const vdp1_cmdt_draw_mode_t mode = { .cc_mode = 4 };   /* gouraud */
        /* textured: RGB texels + gouraud; texels have the MSB set, except a sprite's clear
         * texels (0x0000), which the VDP1 leaves undrawn (transparent pixels enabled) */
        static const vdp1_cmdt_draw_mode_t tex_mode = {
            .cc_mode = 4, .color_mode = VDP1_CMDT_CM_RGB_32768,
            .trans_pixel_disable = 0, .end_code_disable = 1
        };
        vdp1_cmdt_t t;
        memset(&t, 0, sizeof(t));
        vdp1_cmdt_distorted_sprite_set(&t);
        vdp1_cmdt_draw_mode_set(&t, tex_mode);
        _w_tex_ctrl = t.cmd_ctrl;
        _w_tex_pmod = t.cmd_pmod;
        /* 4-bit through a palette + gouraud: every index is a colour (no transparent 0, no end codes) */
        static const vdp1_cmdt_draw_mode_t lut_mode = {
            .cc_mode = 4, .color_mode = VDP1_CMDT_CM_CLUT_16,
            .trans_pixel_disable = 1, .end_code_disable = 1
        };
        memset(&t, 0, sizeof(t));
        vdp1_cmdt_distorted_sprite_set(&t);
        vdp1_cmdt_draw_mode_set(&t, lut_mode);
        _w_lut_pmod = t.cmd_pmod;
        /* ... and for sprites, index 0 clear (the VDP1 leaves it undrawn) */
        static const vdp1_cmdt_draw_mode_t lutc_mode = {
            .cc_mode = 4, .color_mode = VDP1_CMDT_CM_CLUT_16,
            .trans_pixel_disable = 0, .end_code_disable = 1
        };
        memset(&t, 0, sizeof(t));
        vdp1_cmdt_distorted_sprite_set(&t);
        vdp1_cmdt_draw_mode_set(&t, lutc_mode);
        _w_lutc_pmod = t.cmd_pmod;
        memset(&t, 0, sizeof(t));
        vdp1_cmdt_polygon_set(&t);
        vdp1_cmdt_draw_mode_set(&t, mode);
        _w_poly_ctrl = t.cmd_ctrl;
        _w_poly_pmod = t.cmd_pmod;
    }
}

static void
_set_double(bool on)
{
    vdp2_ioregs_t * const r = vdp2_regs_get();   /* shadow registers, committed by vdp2_sync() */
    _double = on;
    if (on) {
        /* sprite colour calc: condition "priority <= 7" (always), ratio 16/32 against the
         * back screen, which is black */
        r->spctl = (r->spctl & ~0x3700) | (0 << 12) | (6 << 8);   /* calc when priority <= 6 */
        r->ccrsa = (r->ccrsa & ~0x001F) | 16;
        r->ccctl |= 0x0040;   /* SPCCEN */
    } else {
        r->ccctl &= ~0x0040;
    }
}

static void
_vblank_in_handler(void *work __unused)
{
    _vblanks++;
    _vb_total++;
    audio_vblank();
}

static void
_vblank_out_handler(void *work __unused)
{
    smpc_peripheral_intback_issue();
}
