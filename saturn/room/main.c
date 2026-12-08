/*
 * Scrooge's room, first person, lit by the candle you carry.
 *
 * Master, per frame:
 *   1. camera + candle position
 *   2. candle light for a quarter of the vertices (round robin), and the matching patches'
 *      direct light for the slave. The slave only sweeps ~20x a second, so it doesn't need
 *      every vertex refreshed every frame.
 *   3. transform/project the vertices of front-facing faces (geometry only)
 *   4. build quads: near-plane fix-up and screen cull FIRST, then light only the vertices
 *      of quads that survive (fresh candle light + the slave's bounce + ambient)
 *   5. bucket depth sort and VDP1 gouraud polygons with mean-aware offsets
 * Slave, as fast as it can: lt_sweep(), then average the bounce light onto vertices.
 *
 * SH-2 note: there is no barrel shifter. Signed ">> n" becomes a call to a one-bit-at-a-time
 * helper. Cheap forms: unsigned shifts (built from shlr2/shlr8/shlr16), signed ">> 16"
 * (swap + sign extend), and the high word of a 32x32->64 multiply. Hot code sticks to those.
 *
 * Controls: D-pad up/down walk, left/right turn, L/R strafe. Hold C to raise the candle.
 * X/Y: debug views. START: back to the demo walk (or toggle the HUD while in it).
 * With no input it walks a loop by itself.
 */
#include <yaul.h>

#include <stdio.h>
#include <string.h>

#include "lighting.h"
#include "room_data.h"

#define SCREEN_W 320
#define SCREEN_H 224
#define FOCAL 197                  /* pixels: ~78 degree horizontal FOV */
#define NEAR_Z 154                 /* 0.15 m, Q10 */
#define COORD_LIMIT 1000           /* VDP1 vertex coordinates are 11-bit signed */
#define EYE_Y 1638                 /* 1.6 m */
#define PITCH_SIN (-9121)          /* -8 degrees, Q16 */
#define PITCH_COS 64898

#define NV ROOM_NUM_VERTS
#define NQ ROOM_NUM_QUADS
#define NP ROOM_NUM_PATCHES

#define ORDER_SYSTEM_CLIP 0
#define ORDER_LOCAL 1
#define ORDER_FIRST_QUAD 2
#define CMDT_COUNT (NQ + 3 + 16 + 3)   /* room quads + arm + flame */

#define NBUCKETS 256
#define BUCKET_SHIFT 5             /* Q10 z >> 5 -> 1/32 m buckets, 8 m deep */
#define SLICES 4                   /* candle light for the slave: 1/SLICES of vertices per frame */

#define ARM_FLAME_R_LO 174       /* body frame, Q10: 0.17 m right, held low */
#define ARM_FLAME_R_HI 246       /* 0.24 m right when raised: up and out */
#define ARM_FLAME_F_LO 430       /* 0.42 m forward, held low (height ROOM_CANDLE_Y_LO) */
#define ARM_FLAME_F_HI 512       /* 0.50 m forward, raised with C (height ROOM_CANDLE_Y_HI) */
#define RAISE_RATE 17            /* per vblank, of 256: ~0.25 s to raise or lower */
#define CANDLE_I8 435              /* intensity 1.7, Q8 */
static const uint32_t _candle_col[3] = { 256, 159, 77 };  /* warm, Q8 */
static const uint32_t _ambient[3] = { 102, 123, 184 };    /* faint night blue, Q12 */

/* ---------------------------------------------------------------- shared with the slave */
static int16_t _direct[NP * 3] __uncached;     /* master -> slave */
static int16_t _indirect[NP * 3] __uncached;   /* slave's patch bounce */
static uint16_t _vind[NV * 3] __uncached;      /* slave -> master: bounce per vertex */
static volatile uint32_t _sweeps __uncached;
static int16_t _cl_shared[ROOM_NUM_CLUSTERS * 3] __uncached;   /* slave -> master: cluster radiosity */
static int16_t _cluster_out[ROOM_NUM_CLUSTERS * 3];
static int32_t _cluster_acc[ROOM_NUM_CLUSTERS * 3];
static lt_system _sys;

/* ---------------------------------------------------------------- master state */
typedef struct {                   /* one 16-byte cache line per vertex */
    int32_t z;                     /* view depth, Q10; < NEAR_Z: behind the near plane, not projected */
    union {
        struct { int16_t sx, sy; };   /* screen */
        uint32_t sxy;              /* both in one store */
    };
    uint8_t scale[3];              /* light scale 0..31, valid when lit == frame tag */
    uint8_t pad;
    uint16_t lit;                  /* frame tag: scale[] is fresh (set when a drawn quad needs it) */
    uint16_t etag;                 /* frame tag: _vdirect is fresh (the slice lit it this frame) */
} vtx_t;
_Static_assert(sizeof(vtx_t) == 16, "vtx_t should be one cache line");

static vtx_t _v[NV] __aligned(16);
static uint32_t _vdirect[NV][3];   /* Q12 candle light per vertex */
static uint8_t _face_front[ROOM_NUM_FACES];
static int16_t _face_c[ROOM_NUM_FACES][3];   /* face bounds: centre, half extents (Q10) */
static int16_t _face_h[ROOM_NUM_FACES][3];
static uint8_t _scale_lut[2048];
static uint8_t _g_lut[32][32];     /* [mean texel][light scale] -> gouraud value */
static uint16_t _frame_tag = 1;

/* Drawn quads are written straight into their VDP1 commands (slot ORDER_FIRST_QUAD + n) and
 * gouraud tables (n), in cull order; depth order comes from the commands' jump links, set by
 * _emit from the buckets. */
static uint16_t _qnext[NQ];        /* bucket chains */
static uint32_t _n_drawn;          /* quads written this frame */
static uint16_t _bucket_head[NBUCKETS];
static vdp1_gouraud_table_t _gouraud[NQ + 32] __aligned(16);
static uint32_t _gouraud_half;
static uint32_t _grda0;            /* cmd_grda of gouraud table 0 in this frame's half */
static uint32_t _q_srca_size[NQ];  /* per quad: cmd_srca << 16 | cmd_size (its texture) */
static uint32_t _w_tex_ctrl, _w_tex_pmod, _w_poly_ctrl, _w_poly_pmod;   /* command words */
static uint16_t _link0;            /* cmd_link of command slot 0 in VDP1 VRAM */

static vdp1_cmdt_list_t *_cmdt_list;
static vdp1_vram_partitions_t _vram;
static smpc_peripheral_digital_t _digital;
static volatile uint32_t _vblanks;
static volatile uint32_t _vb_total;   /* never reset: movement is scaled by vblanks per frame */

/* Experiment (A button): draw at double brightness, then halve with VDP2 colour calculation
 * (sprite layer blended 50/50 with the black back screen). Doubles the gouraud steps
 * available to dark materials; whether the halving keeps the extra precision depends on
 * VDP2 blending at more than 5 bits per channel. */
static bool _double;

/* Debug views (X cycles). The flat ones colour each quad by an id so you can see the geometry. */
enum { VIEW_NORMAL, VIEW_FLAT, VIEW_QUADS, VIEW_CLUSTERS, VIEW_FACES, VIEW_DIRECT, VIEW_BOUNCE, VIEW_COUNT };
static const char *const _view_names[VIEW_COUNT] = {
    "textured", "flat colour", "quads (=patches)", "clusters (senders)", "faces", "direct only", "bounce only"
};
static uint32_t _view = VIEW_NORMAL;
static uint8_t _qcol2[ROOM_NUM_QUADS * 3];
static uint32_t _t_light, _t_xform, _t_build, _t_emit, _t_wait;   /* FRT ticks at clock/128 */
static uint32_t _t_arm, _t_vwait;   /* _t_vwait: inside emit, waiting for the VDP1 to finish the last frame */

/* BENCH builds: the camera holds each of BENCH_POSES fixed views around the room for BENCH_HOLD
 * frames, then the HUD shows a table of average stage times per view (0.1 ms units). */
#ifdef BENCH
#define BENCH_POSES 8
#define BENCH_HOLD 24
#define BENCH_SKIP 8               /* frames per view not counted (slave bounce settling, caches) */
#ifndef BENCH_TAG
#define BENCH_TAG ""
#endif
enum { B_LIGHT, B_XFORM, B_BUILD, B_LIT, B_ARM, B_EMIT, B_QUADS, B_NLIT, B_NXF, B_NQIT, B_CULL, B_VWAIT, B_VMISS, B_N };
static uint32_t _bench_frame;
static uint32_t _bench_acc[BENCH_POSES][B_N];
static uint32_t _n_lit, _t_lit, _n_xf, _n_qit, _t_cull, _n_vmiss;

#endif

/* camera, Q10 metres, yaw 0..1023 (0 = facing the fireplace, -z) */
static int32_t _cam_x = 2560, _cam_z = 3900;
static int32_t _yaw = 0;
static int32_t _m[3][3];           /* view rotation rows, Q16 */
static int32_t _candle[3];
static int32_t _candle_i8 = CANDLE_I8;
static int32_t _raise;             /* 0 = held low .. 256 = raised (C held), linear */
static int32_t _rs;                /* the same, eased (smoothstep), Q8: drives pose, height, shadows */

/* Candle visibility: the 4 grid samples around the flame, at both heights (low, raised), and
 * their weights for this frame (bilinear x the raise blend; a layer's weights are 0 when the
 * candle is fully at the other height). Each vertex caches its 8 values (2 bits each, packed
 * into 2 bytes) tagged with the grid cell they came from, so a lookup is one 2-byte read until
 * the flame crosses into another 0.5 m cell. */
static const uint8_t *_vis_cell[2][4];
static uint32_t _vis_w[2][4];
static uint32_t _vis_layers;       /* bit 0: low layer weighted, bit 1: raised layer weighted */
static uint8_t _vis_cell_id;       /* 1 + cell index: the tag for the cache below */
static uint8_t _vpk[NV][2];        /* per vertex: packed samples, low and raised layers */
static uint16_t _vis_sum[2][256];  /* per layer: packed byte -> weighted sum of its 4 samples */
static uint8_t _vpk_tag[NV];
static int32_t _face_nd[ROOM_NUM_FACES];   /* per face this frame: n . (flame - face), Q10 */

static void _slave_entry(void);
static void _vblank_in_handler(void *work);
static void _vblank_out_handler(void *work);
static void _init_vdp1(void);
static void _update_camera(bool *manual, uint32_t dt, uint32_t vb_total);
static void _set_double(bool on);
static void _prepare_candle(void);
static void _light_slice(uint32_t slice);
static void _transform(void);
static uint32_t _build_quads(void);
static void _emit(void);

static inline int32_t _sin(int32_t a) { return room_sin[a & 1023]; }
static inline int32_t _cos(int32_t a) { return room_sin[(a + 256) & 1023]; }
static inline uint16_t _gouraud_colour(const uint8_t *scale, const uint8_t *m);
static inline int16_t _clampc(int32_t v);
static void _arm_init(void);
static void _arm_update(void);

int
main(void)
{
    uint32_t frame = 0, fps_frames = 0, fps = 0, last_sweeps = 0, sweep_rate = 0, quads = 0;
    bool manual = false;
    bool hud = true;

    for (uint32_t i = 0; i < 2048; i++) {
        const uint32_t l = i << 4;
        _scale_lut[i] = (uint8_t)((31u * l) / (l + 3850u));   /* 31 L / (L + 0.94) */
    }
    for (int32_t m = 0; m < 32; m++) {
        for (int32_t sc = 0; sc < 32; sc++) {
            const int32_t v = 16 + (m * (sc - 16)) / 16;          /* mean-aware offset */
            _g_lut[m][sc] = (uint8_t)(v < 0 ? 0 : (v > 31 ? 31 : v));
        }
    }

    /* the generated data must match the header main.c was compiled with (a stale room_data.o
     * from another data set overruns every per-vertex and per-quad array) */
    bool data_ok = room_face_vert_start[ROOM_NUM_FACES] == NV && room_face_quad_start[ROOM_NUM_FACES] == NQ;
    for (uint32_t f = 0; f < ROOM_NUM_FACES; f++)
        if (room_face_nu[f] + 1u > ROOM_MAX_GRID || room_face_nv[f] + 1u > ROOM_MAX_GRID) data_ok = false;
    if (!data_ok) {
        dbgio_init();
        dbgio_dev_default_init(DBGIO_DEV_VDP2_ASYNC);
        dbgio_dev_font_load();
        dbgio_printf("room data does not match room_data.h:\nrebuild gen/room_data.c\n");
        dbgio_flush();
        vdp2_sync();
        vdp2_sync_wait();
        while (true) { }
    }

    for (uint32_t f = 0; f < ROOM_NUM_FACES; f++) {
        /* a face's first and last vertices are opposite corners */
        const int16_t *p0 = &room_vert_pos[room_face_vert_start[f] * 3];
        const int16_t *p1 = &room_vert_pos[(room_face_vert_start[f + 1] - 1) * 3];
        for (uint32_t k = 0; k < 3; k++) {
            _face_c[f][k] = (int16_t)((p0[k] + p1[k]) / 2);
            const int32_t h = p1[k] > p0[k] ? p1[k] - p0[k] : p0[k] - p1[k];
            _face_h[f][k] = (int16_t)(h / 2 + 2);   /* + rounding margin */
        }
    }

    for (uint32_t i = 0; i < ROOM_NUM_QUADS * 3; i++) {
        const uint32_t c2 = room_quad_colour[i] * 2u;
        _qcol2[i] = (uint8_t)(c2 > 31 ? 31 : c2);
    }

    _sys = (lt_system) {
        .num_patches = NP, .num_clusters = ROOM_NUM_CLUSTERS,
        .link_start = room_link_start, .link_cluster = room_link_cluster,
        .link_weight = room_link_weight, .patch_cluster = room_patch_cluster,
        .patch_share = room_patch_share, .patch_albedo = room_patch_albedo,
        .direct = _direct, .indirect = _indirect,
        .cluster_out = _cluster_out, .cluster_acc = _cluster_acc,
    };
    memset(_direct, 0, sizeof(_direct));
    memset(_vind, 0, sizeof(_vind));
    lt_reset(&_sys);
    _sweeps = 0;

    dbgio_init();
    dbgio_dev_default_init(DBGIO_DEV_VDP2_ASYNC);
    dbgio_dev_font_load();

    _init_vdp1();
    _arm_init();

    cpu_frt_init(CPU_FRT_CLOCK_DIV_128);   /* 1 tick = 4.77 us (26.85 MHz), wraps at 312 ms */
    cpu_dual_comm_mode_set(CPU_DUAL_ENTRY_ICI);
    cpu_dual_slave_set(_slave_entry);
#ifdef VIEW_AT_START
    _view = VIEW_AT_START;
#endif
    _set_double(true);   /* double brightness on VDP1, halved by VDP2: more gouraud steps */

    while (true) {
        smpc_peripheral_process();
        smpc_peripheral_digital_port(1, &_digital);
#ifndef NO_SLAVE
        if (_sweeps == 0) cpu_dual_slave_notify();   /* until the slave reports in */
#endif
        if ((_digital.held.raw & PERIPHERAL_DIGITAL_START) != 0) {
            if (manual) manual = false; else hud = !hud;
        }
        bool hud_dirty = false;
        if ((_digital.held.raw & PERIPHERAL_DIGITAL_X) != 0) { _view = (_view + 1) % VIEW_COUNT; hud_dirty = true; }
        if ((_digital.held.raw & PERIPHERAL_DIGITAL_Y) != 0) { _view = (_view + VIEW_COUNT - 1) % VIEW_COUNT; hud_dirty = true; }

        static uint32_t last_vb = 0;
        const uint32_t vb_now = _vb_total;
        uint32_t dt = vb_now - last_vb;
        last_vb = vb_now;
        if (dt < 1) dt = 1;
        if (dt > 4) dt = 4;

        _frame_tag++;
        if (_frame_tag == 0) _frame_tag = 1;

        _update_camera(&manual, dt, vb_now);
#ifdef BENCH
        _n_lit = 0; _t_lit = 0; _n_xf = 0; _n_qit = 0; _n_vmiss = 0;
#endif
        const uint16_t t0 = cpu_frt_count_get();
        _prepare_candle();
        _light_slice(frame % SLICES);
        const uint16_t t1 = cpu_frt_count_get();
        _transform();
        const uint16_t t2 = cpu_frt_count_get();
        quads = _build_quads();
        _n_drawn = quads;
        const uint16_t t3a = cpu_frt_count_get();
        _arm_update();
        const uint16_t t3 = cpu_frt_count_get();
        _emit();
        const uint16_t t4 = cpu_frt_count_get();
        _t_light = (uint16_t)(t1 - t0); _t_xform = (uint16_t)(t2 - t1);
        _t_build = (uint16_t)(t3a - t2); _t_arm = (uint16_t)(t3 - t3a); _t_emit = (uint16_t)(t4 - t3);
#ifdef BENCH
        if (_bench_frame < BENCH_POSES * BENCH_HOLD) {
            const uint32_t p = _bench_frame / BENCH_HOLD;
            if (_bench_frame % BENCH_HOLD >= BENCH_SKIP) {
                uint32_t *a = _bench_acc[p];
                a[B_LIGHT] += _t_light; a[B_XFORM] += _t_xform; a[B_BUILD] += _t_build - _t_lit;
                a[B_LIT] += _t_lit; a[B_ARM] += _t_arm; a[B_EMIT] += _t_emit - _t_vwait; a[B_VWAIT] += _t_vwait; a[B_VMISS] += _n_vmiss;
                a[B_QUADS] += quads; a[B_NLIT] += _n_lit; a[B_NXF] += _n_xf; a[B_NQIT] += _n_qit; a[B_CULL] += _t_cull;
            }
            _bench_frame++;
            if (_bench_frame == BENCH_POSES * BENCH_HOLD) hud_dirty = true;
        }
#endif

        frame++;
        fps_frames++;
        if (_vblanks >= 60) {
            fps = fps_frames * 60 / _vblanks;
            const uint32_t s = _sweeps;
            sweep_rate = (s - last_sweeps) * 60 / _vblanks;
            last_sweeps = s;
            fps_frames = 0;
            _vblanks = 0;
            hud_dirty = true;
        }
        if (hud_dirty) {
            dbgio_printf("\x1b[H\x1b[2J");
#ifdef BENCH
            if (_bench_frame >= BENCH_POSES * BENCH_HOLD) {
                /* ticks of 4.77 us (26.85 MHz / 128 in 320-wide modes): x477/10000/n = 0.1 ms per frame */
                const uint32_t n = BENCH_HOLD - BENCH_SKIP, nn = n * BENCH_POSES;
                uint32_t tot[B_N] = { 0 };
                dbgio_printf("bench (0.1 ms) %s\n v quad vlit  lt  xf bld lit arm emt TOT\n", BENCH_TAG);
                for (uint32_t p = 0; p < BENCH_POSES; p++) {
                    const uint32_t *a = _bench_acc[p];
                    uint32_t t = 0, ms[6];
                    for (uint32_t k = 0; k < 6; k++) { ms[k] = a[k] * 477 / (10000 * n); t += ms[k]; }
                    for (uint32_t k = 0; k < B_N; k++) tot[k] += a[k];
                    dbgio_printf("%2lu %4lu %4lu %3lu %3lu %3lu %3lu %3lu %3lu %3lu\n", p, a[B_QUADS] / n, a[B_NLIT] / n,
                                 ms[0], ms[1], ms[2], ms[3], ms[4], ms[5], t);
                }
                uint32_t t = 0, ms[6];
                for (uint32_t k = 0; k < 6; k++) { ms[k] = tot[k] * 477 / (10000 * nn); t += ms[k]; }
                dbgio_printf("av %4lu %4lu %3lu %3lu %3lu %3lu %3lu %3lu %3lu\n", tot[B_QUADS] / nn,
                             tot[B_NLIT] / nn, ms[0], ms[1], ms[2], ms[3], ms[4], ms[5], t);
                dbgio_printf("xf verts %lu, quads seen %lu, cull %lu\nvdp1 wait %lu (not in TOT)\n",
                             tot[B_NXF] / nn, tot[B_NQIT] / nn, tot[B_CULL] * 477 / (10000 * nn),
                             tot[B_VWAIT] * 477 / (10000 * nn));
                dbgio_printf("vis cache misses %lu /frame\n", tot[B_VMISS] / nn);
            } else
#endif
            if (hud) {
                dbgio_printf("fps %lu bounce/s %lu quads %lu%s\n"
                             "ms: light %lu xform %lu quads %lu emit %lu wait %lu\n"
                             "view: %s  (X next, Y back)\n"
                             "candle %s (hold C)\n",
                    fps, sweep_rate, quads, manual ? "" : " demo",
                    _t_light * 477 / 100000, _t_xform * 477 / 100000, _t_build * 477 / 100000,
                    _t_emit * 477 / 100000, _t_wait * 477 / 100000,
                    _view_names[_view], _raise == 0 ? "low" : (_raise == 256 ? "raised" : "moving"));
            }
            dbgio_flush();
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
    smpc_peripheral_init();
    vdp2_tvmd_display_res_set(VDP2_TVMD_INTERLACE_NONE, VDP2_TVMD_HORZ_NORMAL_A, VDP2_TVMD_VERT_224);
    vdp2_scrn_back_color_set(VDP2_VRAM_ADDR(3, 0x01FFFE), RGB1555(1, 0, 0, 0));
    vdp2_sprite_priority_set(0, 6);   /* room, arm: colour-calculated (halved) */
    vdp2_sprite_priority_set(1, 7);   /* flame (palette pixels, PR=1): not halved */
    vdp_sync_vblank_in_set(_vblank_in_handler, NULL);
    vdp_sync_vblank_out_set(_vblank_out_handler, NULL);
    vdp2_tvmd_display_set();
    vdp2_sync();
    vdp2_sync_wait();
}

/* ---------------------------------------------------------------- slave */

static void
_slave_entry(void)
{
    while (true) {
        lt_sweep(&_sys);
        for (uint32_t i = 0; i < ROOM_NUM_CLUSTERS * 3; i++) _cl_shared[i] = _cluster_out[i];

        /* average each vertex's surrounding patches, so the master reads 3 values per vertex */
        for (uint32_t v = 0; v < NV; v++) {
            const uint16_t *adj = &room_vert_patches[v * 4];
            for (uint32_t k = 0; k < 3; k++) {
                uint32_t sum = 0, n = 0;
                for (uint32_t a = 0; a < 4 && adj[a] != 0xFFFF; a++) {
                    sum += (uint16_t)_indirect[adj[a] * 3 + k];
                    n++;
                }
                if (n == 4) sum >>= 2; else if (n == 2) sum >>= 1;   /* 1, 2 or 4 on a grid */
                _vind[v * 3 + k] = (uint16_t)sum;
            }
        }
        _sweeps++;
    }
}

/* ---------------------------------------------------------------- camera */

static bool
_blocked(int32_t x, int32_t z)
{
    if (x < ROOM_PLAYER_RADIUS || z < ROOM_PLAYER_RADIUS ||
        x > ROOM_W - ROOM_PLAYER_RADIUS || z > ROOM_D - ROOM_PLAYER_RADIUS) return true;
    for (int32_t i = 0; i < ROOM_NUM_OBSTACLES; i++) {
        const int16_t *o = &room_obstacles[i * 4];
        if (x > o[0] && z > o[1] && x < o[2] && z < o[3]) return true;
    }
    return false;
}

static void
_update_camera(bool *manual, uint32_t dt, uint32_t vb_total)
{
    uint16_t held = _digital.pressed.raw;   /* libyaul: "pressed" = down now, "held" = went down this frame */
    const uint16_t moves = PERIPHERAL_DIGITAL_UP | PERIPHERAL_DIGITAL_DOWN | PERIPHERAL_DIGITAL_LEFT |
                           PERIPHERAL_DIGITAL_RIGHT | PERIPHERAL_DIGITAL_L | PERIPHERAL_DIGITAL_R;
    if ((held & moves) != 0) *manual = true;

#ifdef BENCH
    if (_bench_frame < BENCH_POSES * BENCH_HOLD) {
        /* fixed views on the demo ellipse, each turned a little off the centre line */
        const uint32_t p = _bench_frame / BENCH_HOLD;
        const int32_t t = (int32_t)(p * 128 + 40);
        _cam_x = 2560 + (1450 * _cos(t)) / 16384;
        _cam_z = 2560 + (1150 * _sin(t)) / 16384;
        _yaw = t - 256 + ((p & 1) ? 90 : -60);
        *manual = true;
        held = 0;
    } else
#endif
    if (*manual) {
        int32_t fwd = 0, side = 0;
        if (held & PERIPHERAL_DIGITAL_LEFT) _yaw -= 4 * (int32_t)dt;
        if (held & PERIPHERAL_DIGITAL_RIGHT) _yaw += 4 * (int32_t)dt;
        if (held & PERIPHERAL_DIGITAL_UP) fwd += 20 * (int32_t)dt;     /* 1.2 m/s */
        if (held & PERIPHERAL_DIGITAL_DOWN) fwd -= 20 * (int32_t)dt;
        if (held & PERIPHERAL_DIGITAL_L) side -= 15 * (int32_t)dt;
        if (held & PERIPHERAL_DIGITAL_R) side += 15 * (int32_t)dt;
        const int32_t s = _sin(_yaw), c = _cos(_yaw);
        /* forward = (s, -c), right = (c, s); once per frame, so plain division is fine */
        const int32_t nx = _cam_x + (fwd * s + side * c) / 16384;
        const int32_t nz = _cam_z + (-fwd * c + side * s) / 16384;
        if (!_blocked(nx, _cam_z)) _cam_x = nx;   /* slide along obstacles */
        if (!_blocked(_cam_x, nz)) _cam_z = nz;
    } else {
        /* demo walk: an ellipse around the room, looking in towards the middle */
        const int32_t t = (int32_t)((vb_total * 3) >> 1);
        _cam_x = 2560 + (1450 * _cos(t)) / 16384;
        _cam_z = 2560 + (1150 * _sin(t)) / 16384;
        _yaw = t - 256;
    }
#ifdef HOLD_POSE
    {   /* test builds: hold one of the bench views */
        const int32_t tp = HOLD_POSE * 128 + 40;
        _cam_x = 2560 + (1450 * _cos(tp)) / 16384;
        _cam_z = 2560 + (1150 * _sin(tp)) / 16384;
        _yaw = tp - 256 + ((HOLD_POSE & 1) ? 90 : -60);
    }
#endif
    _yaw &= 1023;

    const int32_t s16 = _sin(_yaw) * 4, c16 = _cos(_yaw) * 4;   /* Q16 */
    /* rows (Q16): right, up (pitched), forward (pitched) */
    _m[0][0] = c16;  _m[0][1] = 0;  _m[0][2] = s16;
    _m[1][0] = (int32_t)(-((int64_t)s16 * PITCH_SIN) / 65536);
    _m[1][1] = PITCH_COS;
    _m[1][2] = (int32_t)(((int64_t)c16 * PITCH_SIN) / 65536);
    _m[2][0] = (int32_t)(((int64_t)s16 * PITCH_COS) / 65536);
    _m[2][1] = PITCH_SIN;
    _m[2][2] = (int32_t)(-((int64_t)c16 * PITCH_COS) / 65536);

    /* hold C to raise the candle; it eases up and down over about a quarter of a second */
#ifdef RAISE_AT_START
    const bool up = true;              /* test builds: candle raised from the start */
#else
    const bool up = (held & PERIPHERAL_DIGITAL_C) != 0;
#endif
    _raise += (up ? RAISE_RATE : -RAISE_RATE) * (int32_t)dt;
    if (_raise < 0) _raise = 0; else if (_raise > 256) _raise = 256;
    _rs = (_raise * _raise * (768 - 2 * _raise)) >> 16;          /* smoothstep, Q8 */

    /* the candle is held in front, a little to the right; low by default, raised with C */
    const int32_t s = _sin(_yaw), c = _cos(_yaw);
    const int32_t ff = ARM_FLAME_F_LO + ((ARM_FLAME_F_HI - ARM_FLAME_F_LO) * _rs) / 256;
    const int32_t fr = ARM_FLAME_R_LO + ((ARM_FLAME_R_HI - ARM_FLAME_R_LO) * _rs) / 256;
    _candle[0] = _cam_x + (ff * s + fr * c) / 16384;   /* the flame */
    _candle[1] = ROOM_CANDLE_Y_LO + ((ROOM_CANDLE_Y_HI - ROOM_CANDLE_Y_LO) * _rs) / 256;
    _candle[2] = _cam_z + (-ff * c + fr * s) / 16384;

    static uint32_t seed = 12345;   /* flicker */
    seed = seed * 1103515245u + 12345u;
    _candle_i8 = CANDLE_I8 - 20 + (int32_t)((seed >> 16) % 40);
}

/* ---------------------------------------------------------------- candle light */

static void
_prepare_candle(void)
{
    const int32_t step = ROOM_GRID_STEP;
    const int32_t nx = ROOM_GRID_NX, nz = ROOM_GRID_NZ;
    int32_t gx = _candle[0] - ROOM_GRID_X0, gz = _candle[2] - ROOM_GRID_Z0;
    if (gx < 0) gx = 0;
    if (gz < 0) gz = 0;
    int32_t ix = gx / step, iz = gz / step;
    if (ix > nx - 2) ix = nx - 2;
    if (iz > nz - 2) iz = nz - 2;
    int32_t fx = ((gx - ix * step) * 256) / step;
    int32_t fz = ((gz - iz * step) * 256) / step;
    if (fx > 256) fx = 256;
    if (fz > 256) fz = 256;
    const uint32_t w[4] = {
        (uint32_t)((256 - fx) * (256 - fz)) >> 8, (uint32_t)(fx * (256 - fz)) >> 8,
        (uint32_t)((256 - fx) * fz) >> 8, (uint32_t)(fx * fz) >> 8 };
    const uint8_t *c0 = &room_candle_vis[(iz * ROOM_GRID_NX + ix) * ROOM_VIS_STRIDE];
    const uint8_t *cell[4] = { c0, c0 + ROOM_VIS_STRIDE, c0 + ROOM_GRID_NX * ROOM_VIS_STRIDE,
                               c0 + ROOM_GRID_NX * ROOM_VIS_STRIDE + ROOM_VIS_STRIDE };
    /* layers: low, raised. Blend them by the eased raise; only one when the candle is still */
    const uint32_t layer = ROOM_GRID_NX * ROOM_GRID_NZ * ROOM_VIS_STRIDE;
    const uint32_t wh = (uint32_t)_rs, wl = 256 - wh;
    for (uint32_t i = 0; i < 4; i++) {
        _vis_cell[0][i] = cell[i];
        _vis_cell[1][i] = cell[i] + layer;
        _vis_w[0][i] = (w[i] * wl) >> 8;
        _vis_w[1][i] = (w[i] * wh) >> 8;
    }
    _vis_layers = (wl != 0 ? 1u : 0u) | (wh != 0 ? 2u : 0u);
    /* the weighted sum for every possible packed byte: a vertex's visibility is then 1 lookup */
    for (uint32_t l = 0; l < 2; l++) {
        if ((_vis_layers & (1u << l)) == 0) continue;
        const uint32_t *wv = _vis_w[l];
        uint16_t lo16[16], hi16[16];
        for (uint32_t b = 0; b < 16; b++) {
            lo16[b] = (uint16_t)(wv[0] * (b & 3) + wv[1] * (b >> 2));
            hi16[b] = (uint16_t)(wv[2] * (b & 3) + wv[3] * (b >> 2));
        }
        uint16_t *t = _vis_sum[l];
        for (uint32_t b = 0; b < 256; b++) t[b] = (uint16_t)(lo16[b & 15] + hi16[b >> 4]);
    }
    _Static_assert(ROOM_GRID_NX * ROOM_GRID_NZ < 255, "cell tag is a byte");
    /* every vertex of an axis-aligned face is the same distance from the flame along its normal */
    for (uint32_t f = 0; f < ROOM_NUM_FACES; f++) {
        const int32_t d = _candle[room_face_axis[f]] - room_face_coord[f];
        _face_nd[f] = room_face_sign[f] > 0 ? d : -d;
    }
    _vis_cell_id = (uint8_t)(1 + iz * ROOM_GRID_NX + ix);
}

static inline uint32_t
_vis2(const uint8_t *cell, uint32_t v)
{
    uint32_t b = cell[v >> 2];   /* 4 vertices per byte; fixed shifts only */
    if (v & 2) b >>= 4;
    if (v & 1) b >>= 2;
    return b & 3;
}

/* The flame moved into another grid cell since vertex v last looked: refetch its 8 samples. */
static __attribute__((noinline)) void
_vpk_fill(uint32_t v)
{
#ifdef BENCH
    _n_vmiss++;
#endif
    const uint8_t *const *lo = _vis_cell[0], *const *hi = _vis_cell[1];
    _vpk[v][0] = (uint8_t)(_vis2(lo[0], v) | (_vis2(lo[1], v) << 2) | (_vis2(lo[2], v) << 4) | (_vis2(lo[3], v) << 6));
    _vpk[v][1] = (uint8_t)(_vis2(hi[0], v) | (_vis2(hi[1], v) << 2) | (_vis2(hi[2], v) << 4) | (_vis2(hi[3], v) << 6));
    _vpk_tag[v] = _vis_cell_id;
}

/* Candle light arriving at vertex v (Q12, before colour). The cheap test comes first: a vertex
 * facing away from the flame skips the visibility lookups. */
static inline __attribute__((always_inline)) uint32_t
_candle_at(uint32_t v)
{
    const int32_t ndotv = _face_nd[room_vert_face[v]];
    if (ndotv <= 0) return 0;
    const int16_t *p = &room_vert_pos[v * 3];
    const int32_t dx = _candle[0] - p[0], dy = _candle[1] - p[1], dz = _candle[2] - p[2];
    if (_vpk_tag[v] != _vis_cell_id) _vpk_fill(v);
    uint32_t vis = 0;
    if (_vis_layers & 1) vis = _vis_sum[0][_vpk[v][0]];
    if (_vis_layers & 2) vis += _vis_sum[1][_vpk[v][1]];
    if (vis == 0) return 0;
    uint32_t idx = (uint32_t)(dx * dx + dy * dy + dz * dz) >> 14;
    if (idx >= ROOM_FALLOFF_SIZE) idx = ROOM_FALLOFF_SIZE - 1;
    /* (a << 9) * (lut << 1) >> 32 == a * lut >> 22; ">> 32" is just the high word */
    const uint32_t e = (uint32_t)(((int64_t)((_candle_i8 * ndotv) << 9) *
                                   (room_candle_falloff[idx] << 1)) >> 32);
    return (((e * vis) >> 8) * 85u) >> 8;   /* x vis/768 */
}

static inline void
_store_direct(uint32_t v, uint32_t e)
{
    _vdirect[v][0] = (e * _candle_col[0]) >> 8;
    _vdirect[v][1] = (e * _candle_col[1]) >> 8;
    _vdirect[v][2] = (e * _candle_col[2]) >> 8;
}

/* Refresh 1/SLICES of the vertices, then the patches whose light the slave reads. */
__attribute__((noinline)) static void
_light_slice(uint32_t slice)
{
    const uint32_t v0 = (NV * slice) / SLICES, v1 = (NV * (slice + 1)) / SLICES;
    const uint16_t tag = _frame_tag;
    for (uint32_t v = v0; v < v1; v++) {
        _store_direct(v, _candle_at(v));
        _v[v].etag = tag;
    }

    const uint32_t q0 = (NQ * slice) / SLICES, q1 = (NQ * (slice + 1)) / SLICES;
    for (uint32_t q = q0; q < q1; q++) {
        const uint16_t *qv = &room_quad_verts[q * 4];
        for (uint32_t k = 0; k < 3; k++) {
            uint32_t s = (_vdirect[qv[0]][k] + _vdirect[qv[1]][k] + _vdirect[qv[2]][k] + _vdirect[qv[3]][k]) >> 2;
            _direct[q * 3 + k] = (int16_t)(s > 32767 ? 32767 : s);
        }
    }
}

/* The vertices of this frame's drawn quads, gathered by _build_quads, lit in one tight pass:
 * fresh candle light (unless the slice already did it this frame) + the slave's bounce + ambient. */
static uint16_t _need[NV];
static uint32_t _n_need;

__attribute__((noinline)) static void
_light_needed(void)
{
    const uint16_t tag = _frame_tag;
    const uint32_t c0 = _candle_col[0], c1 = _candle_col[1], c2 = _candle_col[2];
    const uint32_t a0 = _ambient[0], a1 = _ambient[1], a2 = _ambient[2];
    const bool normal = _view != VIEW_DIRECT && _view != VIEW_BOUNCE;
    /* The slave writes _vind through its uncached alias. Read it through the cached one (3
     * uncached reads per vertex cost ~30 cycles), after purging its lines from this CPU's cache
     * so they're refetched fresh: an associative purge is a write to address | 0x40000000. */
    {
        const uintptr_t p0 = ((uintptr_t)_vind & 0x07FFFFF0u), p1 = ((uintptr_t)_vind & 0x07FFFFFFu) + sizeof(_vind);
        for (uintptr_t a = p0; a < p1; a += 16) *(volatile uint32_t *)(a | 0x40000000u) = 0;
    }
    const uint16_t * const vind = (const uint16_t *)((uintptr_t)_vind & ~0x20000000u);
    for (uint32_t n = 0; n < _n_need; n++) {
        const uint32_t v = _need[n];
        vtx_t * const t = &_v[v];
        uint32_t *d = _vdirect[v];
        if (t->etag != tag) {
            const uint32_t e = _candle_at(v);
            d[0] = (e * c0) >> 8;
            d[1] = (e * c1) >> 8;
            d[2] = (e * c2) >> 8;
        }
        const uint16_t *bi = &vind[v * 3];
        uint32_t l0, l1, l2;
        if (normal) {
            l0 = d[0] + a0 + bi[0];
            l1 = d[1] + a1 + bi[1];
            l2 = d[2] + a2 + bi[2];
        } else if (_view == VIEW_DIRECT) {
            l0 = d[0]; l1 = d[1]; l2 = d[2];
        } else {
            l0 = bi[0]; l1 = bi[1]; l2 = bi[2];
        }
        if (l0 > 32767) l0 = 32767;
        if (l1 > 32767) l1 = 32767;
        if (l2 > 32767) l2 = 32767;
        t->scale[0] = _scale_lut[l0 >> 4];
        t->scale[1] = _scale_lut[l1 >> 4];
        t->scale[2] = _scale_lut[l2 >> 4];
    }
}

/* ---------------------------------------------------------------- Scrooge's arm + candle flame
 *
 * A lit moving object test. The arm lives in the "body frame" (right, up, forward from the eye,
 * turning with yaw, not pitch) and is lit by the flame directly, by the room's bounce light via
 * an "ambient cube" probe (the slave's cluster radiosity gathered into six directional buckets
 * at the forearm each frame), and by the ambient term. The flame is drawn with palette colours
 * at a higher VDP2 sprite priority so it escapes the x2/VDP2 halving: full brightness.
 */
#define ARM_MAXV 64
#define ARM_MAXQ 16
#define FLAME_LAYERS 3
#define FLAME_CRAM 0x100

static int32_t _probe[6][3];                  /* ambient cube (+x,-x,+y,-y,+z,-z), Q12 light */
/* Two poses, held low and raised (C), with the same vertices and quads; each frame blends them
 * by the eased raise. Box faces are culled per frame (which faces show changes with the pose). */
static int32_t _armb[ARM_MAXV][3];            /* body-frame position this frame, Q10 (right, up, forward) */
static int32_t _armn[ARM_MAXV][3];            /* body-frame normal this frame, Q12 */
static int32_t _armb_p[2][ARM_MAXV][3];       /* the two poses */
static int32_t _armn_p[2][ARM_MAXV][3];
static uint8_t _armq[ARM_MAXQ][4];
static uint8_t _armc[ARM_MAXQ][3];            /* colour, x1 5-bit */
static int8_t _armqn[ARM_MAXQ][3];            /* box faces: axis normal (body frame); 0,0,0 = always drawn */
static uint32_t _arm_nv, _arm_nq;
static int32_t _arm_probe_b[3];               /* probe point this frame, body frame Q10 */
static int32_t _arm_probe_p[2][3];
/* The arm turns with the eye, so in view space it only depends on the pose (the pitch is fixed):
 * view positions and the flame's direct light are baked per pose at init and blended. Only the
 * room's bounce light (from world directions) needs work every frame. */
static int32_t _armv_p[2][ARM_MAXV][3];       /* view space, Q10 */
static uint32_t _arme_p[2][ARM_MAXV];         /* flame's direct light at intensity 1.0 (i8 = 256), Q12 */
static int32_t _arm_rs_done = -1;             /* pose the screen positions below were made for */

typedef struct {
    int16_vec2_t pts[4];
    uint16_t g[4];
    uint16_t colour;
    uint8_t gouraud;     /* 0: flame (palette, no gouraud) */
} extra_t;

static extra_t _extra[ARM_MAXQ + FLAME_LAYERS];
static uint32_t _n_extra;

static uint32_t
_arm_vert(double r, double u, double f, double nr, double nu, double nf)
{
    const uint32_t i = _arm_nv++;
    _armb[i][0] = (int32_t)(r * 1024.0); _armb[i][1] = (int32_t)(u * 1024.0); _armb[i][2] = (int32_t)(f * 1024.0);
    _armn[i][0] = (int32_t)(nr * 4096.0); _armn[i][1] = (int32_t)(nu * 4096.0); _armn[i][2] = (int32_t)(nf * 4096.0);
    return i;
}

static void
_arm_quad(uint32_t a, uint32_t b, uint32_t c, uint32_t d, const uint8_t *col)
{
    const uint32_t q = _arm_nq++;
    _armq[q][0] = (uint8_t)a; _armq[q][1] = (uint8_t)b; _armq[q][2] = (uint8_t)c; _armq[q][3] = (uint8_t)d;
    _armc[q][0] = col[0]; _armc[q][1] = col[1]; _armc[q][2] = col[2];
    _armqn[q][0] = _armqn[q][1] = _armqn[q][2] = 0;
}

/* Axis-aligned box in the body frame, all six faces; _arm_update culls the ones facing away. */
static void
_arm_box(double cx, double cy, double cz, double hx, double hy, double hz, const uint8_t *col)
{
    const double c[3] = { cx, cy, cz }, h[3] = { hx, hy, hz };
    for (int k = 0; k < 3; k++) {
        for (int sgn = -1; sgn <= 1; sgn += 2) {
            const int u = (k + 1) % 3, v = (k + 2) % 3;
            const double plane = c[k] + sgn * h[k];
            uint32_t idx[4];
            const int su[4] = { -1, 1, 1, -1 }, sv[4] = { -1, -1, 1, 1 };
            for (int i = 0; i < 4; i++) {
                double p[3], n[3] = { 0, 0, 0 };
                p[k] = plane;
                p[u] = c[u] + su[i] * h[u];
                p[v] = c[v] + sv[i] * h[v];
                n[k] = sgn;
                idx[i] = _arm_vert(p[0], p[1], p[2], n[0], n[1], n[2]);
            }
            _arm_quad(idx[0], idx[1], idx[2], idx[3], col);
            _armqn[_arm_nq - 1][k] = (int8_t)sgn;
        }
    }
}

/* init-time only (no libm sqrt here) */
static double
_sqrt_init(double x)
{
    double r = x > 1.0 ? x : 1.0;
    for (int i = 0; i < 40; i++) r = 0.5 * (r + x / r);
    return r;
}

/* Build one pose: fx = flame distance right, fy = height relative to the eye, ff = distance
 * forward (metres). */
static void
_arm_build(double fx, double fy, double ff)
{
    /* Base colours stay <= 8 here (<= 16 once doubled for x2/VDP2): above that the add-only
     * gouraud can't darken them fully, and in dim light all three channels clamp to the same
     * grey, losing any colour bleed. White reads as light grey in neutral light and brightens
     * towards full near the flame. */
    static const uint8_t sleeve[3] = { 8, 8, 8 }, flesh[3] = { 8, 6, 4 }, tallow[3] = { 8, 8, 6 };
    _arm_nv = 0;
    _arm_nq = 0;

    /* forearm: diamond cross-section, only the top two faces (all that's ever seen). The wrist
     * follows the candle; the elbow rises less, so raising pivots the forearm up. */
    const double E[3] = { fx + 0.19, -0.36 + 0.4 * (fy + 0.10), ff - 0.23 }, Wr[3] = { fx + 0.01, fy - 0.11, ff - 0.05 };
    double a[3] = { Wr[0] - E[0], Wr[1] - E[1], Wr[2] - E[2] };
    double al = _sqrt_init(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
    a[0] /= al; a[1] /= al; a[2] /= al;
    double left[3] = { -a[2], 0.0, a[0] };                       /* cross(a, up) */
    double ll = _sqrt_init(left[0] * left[0] + left[2] * left[2]);
    left[0] /= ll; left[2] /= ll;
    const double right[3] = { -left[0], 0.0, -left[2] };
    double top[3] = { a[1] * right[2] - a[2] * right[1], a[2] * right[0] - a[0] * right[2],
                      a[0] * right[1] - a[1] * right[0] };           /* cross(a, right) */
    double tl = _sqrt_init(top[0] * top[0] + top[1] * top[1] + top[2] * top[2]);
    top[0] /= tl; top[1] /= tl; top[2] /= tl;
    const double re = 0.06, rw = 0.042;   /* a baggy sleeve */
    const uint32_t et = _arm_vert(E[0] + top[0] * re, E[1] + top[1] * re, E[2] + top[2] * re, top[0], top[1], top[2]);
    const uint32_t el = _arm_vert(E[0] + left[0] * re, E[1], E[2] + left[2] * re, left[0], 0, left[2]);
    const uint32_t er = _arm_vert(E[0] + right[0] * re, E[1], E[2] + right[2] * re, right[0], 0, right[2]);
    const uint32_t wt = _arm_vert(Wr[0] + top[0] * rw, Wr[1] + top[1] * rw, Wr[2] + top[2] * rw, top[0], top[1], top[2]);
    const uint32_t wl = _arm_vert(Wr[0] + left[0] * rw, Wr[1], Wr[2] + left[2] * rw, left[0], 0, left[2]);
    const uint32_t wr = _arm_vert(Wr[0] + right[0] * rw, Wr[1], Wr[2] + right[2] * rw, right[0], 0, right[2]);
    _arm_quad(et, wt, wl, el, sleeve);
    _arm_quad(et, er, wr, wt, sleeve);

    /* hand: a flesh cube; candle: a tallow stick rising from it to the flame */
    _arm_box(fx, fy - 0.095, ff - 0.005, 0.035, 0.035, 0.035, flesh);
    _arm_box(fx, fy - 0.035, ff, 0.010, 0.025, 0.010, tallow);

    _arm_probe_b[0] = (int32_t)((E[0] + Wr[0]) * 512.0);        /* mid-forearm */
    _arm_probe_b[1] = (int32_t)((E[1] + Wr[1]) * 512.0);
    _arm_probe_b[2] = (int32_t)((E[2] + Wr[2]) * 512.0);
}

static void
_arm_init(void)
{
    for (int p = 0; p < 2; p++) {
        const int32_t y = p ? ROOM_CANDLE_Y_HI : ROOM_CANDLE_Y_LO, f = p ? ARM_FLAME_F_HI : ARM_FLAME_F_LO;
        const int32_t r = p ? ARM_FLAME_R_HI : ARM_FLAME_R_LO;
        _arm_build(r / 1024.0, (y - EYE_Y) / 1024.0, f / 1024.0);
        memcpy(_armb_p[p], _armb, sizeof(_armb));
        memcpy(_armn_p[p], _armn, sizeof(_armn));
        memcpy(_arm_probe_p[p], _arm_probe_b, sizeof(_arm_probe_b));
        /* candle flame in the body frame for this pose */
        const int32_t fb[3] = { r, y - EYE_Y, f };
        for (uint32_t i = 0; i < _arm_nv; i++) {
            const int32_t *b = _armb[i], *n = _armn[i];
            /* view = (right, up cos - fwd sin, up sin + fwd cos); pitch rows of _m at yaw 0 */
            _armv_p[p][i][0] = b[0];
            _armv_p[p][i][1] = (int32_t)(((int64_t)b[1] * PITCH_COS - (int64_t)b[2] * PITCH_SIN) / 65536);
            _armv_p[p][i][2] = (int32_t)(((int64_t)b[1] * PITCH_SIN + (int64_t)b[2] * PITCH_COS) / 65536);
            const int32_t vx = fb[0] - b[0], vy = fb[1] - b[1], vz = fb[2] - b[2];
            const int32_t ndotv = (n[0] * vx + n[1] * vy + n[2] * vz) / 4096;
            uint32_t e = 0;
            if (ndotv > 0) {
                uint32_t idx = (uint32_t)(vx * vx + vy * vy + vz * vz) >> 14;
                if (idx >= ROOM_FALLOFF_SIZE) idx = ROOM_FALLOFF_SIZE - 1;
                e = (uint32_t)(((int64_t)((256 * ndotv) << 9) * (room_candle_falloff[idx] << 1)) >> 32);
            }
            _arme_p[p][i] = e;
        }
    }

    /* flame colours: outer orange, yellow, near-white core */
    volatile uint16_t * const cram = (volatile uint16_t *)VDP2_CRAM_ADDR(FLAME_CRAM);
    cram[0] = RGB1555(1, 31, 12, 2).raw;
    cram[1] = RGB1555(1, 31, 24, 6).raw;
    cram[2] = RGB1555(1, 31, 31, 22).raw;
}

static inline void
_body_to_world(const int32_t *b, int32_t s, int32_t c, int32_t *w)
{
    w[0] = _cam_x + (b[0] * c + b[2] * s) / 16384;
    w[1] = EYE_Y + b[1];
    w[2] = _cam_z + (b[0] * s - b[2] * c) / 16384;
}

/* Gather the room's bounce light at a point into the six-direction ambient cube. The slave only
 * refreshes the bounce ~30x a second, so this spreads the clusters over PROBE_SLICES frames and
 * publishes the cube when a pass completes (a full refresh every ~130 ms). */
#ifndef PROBE_SLICES
#define PROBE_SLICES 4
#endif
static void
_arm_probe(const int32_t *p)
{
    static uint32_t acc[6][3];
    static uint32_t next;
    const uint32_t c0 = next, c1 = c0 + (ROOM_NUM_CLUSTERS + PROBE_SLICES - 1) / PROBE_SLICES;
    const uint32_t end = c1 < ROOM_NUM_CLUSTERS ? c1 : ROOM_NUM_CLUSTERS;
    for (uint32_t c = c0; c < end; c++) {
        const int16_t *cp = &room_cluster_pos[c * 3];
        const int32_t v[3] = { cp[0] - p[0], cp[1] - p[1], cp[2] - p[2] };   /* probe -> cluster */
        const int32_t comp = v[room_cluster_axis[c]];
        const int32_t ndot = room_cluster_sign[c] > 0 ? -comp : comp;      /* cluster faces the probe? */
        if (ndot <= 0) continue;
        uint32_t idx = (uint32_t)(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) >> 14;
        if (idx >= ROOM_FALLOFF_SIZE) idx = ROOM_FALLOFF_SIZE - 1;
        /* A * cos_c / (pi d^2), Q18 (one 64-bit product per cluster) */
        const uint32_t g = (uint32_t)(((uint64_t)((uint32_t)room_cluster_area[c] * (uint32_t)ndot) *
                                       (uint32_t)room_probe_lut[idx]) >> 20);
        const uint16_t *cl = (const uint16_t *)&_cl_shared[c * 3];
        const uint32_t r = cl[0], gr = cl[1], b = cl[2];
        for (uint32_t j = 0; j < 3; j++) {
            const int32_t vj = v[j];
            const uint32_t bucket = j * 2 + (vj < 0);
            /* g x direction cosine, Q10 (the Q18 weight >> 8): light x weight stays in 32 bits */
            const uint32_t avj = (uint32_t)(vj < 0 ? -vj : vj) & 0x1FFF;   /* < 8 m */
            const uint32_t gj = (uint32_t)(((uint64_t)g * (avj << 14)) >> 32);   /* high word: (g x |vj|) >> 18 */
            acc[bucket][0] += (r * gj) >> 10;
            acc[bucket][1] += (gr * gj) >> 10;
            acc[bucket][2] += (b * gj) >> 10;
        }
    }
    next = end;
    if (end == ROOM_NUM_CLUSTERS) {
        next = 0;
        for (uint32_t b = 0; b < 6; b++)
            for (uint32_t k = 0; k < 3; k++) {
                _probe[b][k] = (int32_t)(acc[b][k] > 32767 ? 32767 : acc[b][k]);
                acc[b][k] = 0;
            }
    }
}

static bool
_project_world(const int32_t *w, int16_t *sx, int16_t *sy, int32_t *zout)
{
    const int32_t dx = w[0] - _cam_x, dy = w[1] - EYE_Y, dz = w[2] - _cam_z;
    const int32_t x = (_m[0][0] * dx + _m[0][2] * dz) >> 16;
    const int32_t y = (_m[1][0] * dx + _m[1][1] * dy + _m[1][2] * dz) >> 16;
    const int32_t z = (_m[2][0] * dx + _m[2][1] * dy + _m[2][2] * dz) >> 16;
    *zout = z;
    if (z < NEAR_Z) return false;
    cpu_divu_32_32_set(FOCAL << 16, (uint32_t)z);
    const int32_t inv = (int32_t)cpu_divu_quotient_get();
    int32_t px = (x * inv) >> 16, py = -((y * inv) >> 16);
    if (px > COORD_LIMIT) px = COORD_LIMIT; else if (px < -COORD_LIMIT) px = -COORD_LIMIT;
    if (py > COORD_LIMIT) py = COORD_LIMIT; else if (py < -COORD_LIMIT) py = -COORD_LIMIT;
    *sx = (int16_t)px;
    *sy = (int16_t)py;
    return true;
}

/* Light, project and queue the arm, candle and flame (drawn after the room, always in front). */
__attribute__((noinline)) static void
_arm_update(void)
{
    const int32_t s = _sin(_yaw), c = _cos(_yaw);
    const int32_t rs = _rs;
    static int16_t sx[ARM_MAXV], sy[ARM_MAXV];
    static uint8_t sc[ARM_MAXV][3];
    static bool ok[ARM_MAXV];

    /* the probe point follows the pose */
    for (uint32_t k = 0; k < 3; k++)
        _arm_probe_b[k] = _arm_probe_p[0][k] + ((_arm_probe_p[1][k] - _arm_probe_p[0][k]) * rs) / 256;
    int32_t w[3];
    _body_to_world(_arm_probe_b, s, c, w);
    _arm_probe(w);

    if (rs != _arm_rs_done) {
        /* the candle is moving (or first frame): blend the poses, re-project */
        _arm_rs_done = rs;
        for (uint32_t i = 0; i < _arm_nv; i++) {
            for (uint32_t k = 0; k < 3; k++) {
                _armb[i][k] = _armb_p[0][i][k] + ((_armb_p[1][i][k] - _armb_p[0][i][k]) * rs) / 256;
                _armn[i][k] = _armn_p[0][i][k] + ((_armn_p[1][i][k] - _armn_p[0][i][k]) * rs) / 256;
            }
            const int32_t x = _armv_p[0][i][0] + ((_armv_p[1][i][0] - _armv_p[0][i][0]) * rs) / 256;
            const int32_t y = _armv_p[0][i][1] + ((_armv_p[1][i][1] - _armv_p[0][i][1]) * rs) / 256;
            const int32_t z = _armv_p[0][i][2] + ((_armv_p[1][i][2] - _armv_p[0][i][2]) * rs) / 256;
            ok[i] = z >= NEAR_Z;
            if (!ok[i]) continue;
            cpu_divu_32_32_set(FOCAL << 16, (uint32_t)z);
            const int32_t inv = (int32_t)cpu_divu_quotient_get();
            sx[i] = _clampc((x * inv) >> 16);
            sy[i] = _clampc(-((y * inv) >> 16));
        }
    }

    /* light: baked direct (x flicker) + ambient cube by world normal + ambient */
    const uint32_t i8 = (uint32_t)_candle_i8;
    for (uint32_t i = 0; i < _arm_nv; i++) {
        const int32_t *bn = _armn[i];
        /* world normal, Q12: rotate the body normal by yaw (sin/cos are Q14) */
        const int32_t nx = (int32_t)(((int64_t)(bn[0] * c + bn[2] * s) << 18) >> 32);
        const int32_t nz = (int32_t)(((int64_t)(bn[0] * s - bn[2] * c) << 18) >> 32);
        const int32_t ny = bn[1];
        const uint32_t e0 = _arme_p[0][i] + (uint32_t)((((int32_t)_arme_p[1][i] - (int32_t)_arme_p[0][i]) * rs) / 256);
        const uint32_t e = (e0 * i8) >> 8;
        const uint32_t wx = (uint32_t)(nx * nx) >> 12, wy = (uint32_t)(ny * ny) >> 12, wz = (uint32_t)(nz * nz) >> 12;
        const uint32_t bx = nx > 0 ? 0 : 1, by = ny > 0 ? 2 : 3, bz = nz > 0 ? 4 : 5;
        for (uint32_t k = 0; k < 3; k++) {
            const uint32_t direct = (e * _candle_col[k]) >> 8;
            const uint32_t bounce = (wx * (uint32_t)_probe[bx][k] + wy * (uint32_t)_probe[by][k] +
                                     wz * (uint32_t)_probe[bz][k]) >> 12;
            uint32_t l = _view == VIEW_DIRECT ? direct : _view == VIEW_BOUNCE ? bounce
                       : direct + bounce + _ambient[k];
            if (l > 32767) l = 32767;
            sc[i][k] = _scale_lut[l >> 4];
        }
    }

    _n_extra = 0;
    for (uint32_t q = 0; q < _arm_nq; q++) {
        const uint8_t *qv = _armq[q];
        if (!ok[qv[0]] || !ok[qv[1]] || !ok[qv[2]] || !ok[qv[3]]) continue;
        /* box faces: draw only if the eye (body origin) is in front of the face */
        const int8_t *qn = _armqn[q];
        if ((qn[0] | qn[1] | qn[2]) != 0) {
            const int32_t *b0 = _armb[qv[0]];
            if (qn[0] * b0[0] + qn[1] * b0[1] + qn[2] * b0[2] >= 0) continue;
        }
        extra_t *x = &_extra[_n_extra++];
        uint8_t m2[3];
        for (uint32_t k = 0; k < 3; k++) m2[k] = (uint8_t)(_armc[q][k] * 2 > 31 ? 31 : _armc[q][k] * 2);
        for (uint32_t i = 0; i < 4; i++) {
            x->pts[i].x = sx[qv[i]];
            x->pts[i].y = sy[qv[i]];
            x->g[i] = _gouraud_colour(sc[qv[i]], m2);
        }
        x->colour = (uint16_t)(0x8000 | (m2[2] << 10) | (m2[1] << 5) | m2[0]);
        x->gouraud = 1;
    }

    /* flame: three nested flickering diamonds, palette colours (escape the VDP2 halving) */
    int16_t fx, fy;
    int32_t fz;
    if (_project_world(_candle, &fx, &fy, &fz)) {
        static uint32_t seed = 777;
        seed = seed * 1103515245u + 12345u;
        const int32_t flick = 220 + (int32_t)((seed >> 16) % 72);          /* 0.86..1.14, Q8 */
        const int32_t H = (FOCAL * 58 / fz) * flick / 256, Wd = FOCAL * 22 / fz;
        static const int32_t layer[FLAME_LAYERS] = { 256, 174, 97 };      /* Q8 scales */
        for (uint32_t k = 0; k < FLAME_LAYERS; k++) {
            extra_t *x = &_extra[_n_extra++];
            const int32_t h = H * layer[k] / 256, wd = Wd * layer[k] / 256 + 1;
            x->pts[0].x = fx;      x->pts[0].y = (int16_t)(fy - h * 3 / 4);
            x->pts[1].x = (int16_t)(fx + wd); x->pts[1].y = fy;
            x->pts[2].x = fx;      x->pts[2].y = (int16_t)(fy + h / 4);
            x->pts[3].x = (int16_t)(fx - wd); x->pts[3].y = fy;
            x->colour = (uint16_t)((1u << 14) | (FLAME_CRAM + k));   /* sprite register 1 (priority 7) */
            x->gouraud = 0;
        }
    }
}

/* ---------------------------------------------------------------- geometry */

__attribute__((noinline)) static void
_transform(void)
{
    const int32_t cx = _cam_x, cy = EYE_Y, cz = _cam_z;
    const int32_t m00 = _m[0][0], m02 = _m[0][2];
    const int32_t m10 = _m[1][0], m11 = _m[1][1], m12 = _m[1][2];
    const int32_t m20 = _m[2][0], m21 = _m[2][1], m22 = _m[2][2];

    /* Frustum planes in world space, from the view rows (Q16): near, left, right, top, bottom.
     * Each is n0..2, |n0..2|, threshold. Side normals are scaled down (/2048) so that n.d fits
     * in 32 bits for d up to ~16 m; the near plane uses the forward row in Q10. */
    int32_t planes[5][8];   /* [6]: out if n.c + |n|.h below it; [7]: wholly inside if n.c - |n|.h at least it */
    {
        const int32_t r[3] = { m00, 0, m02 }, u[3] = { m10, m11, m12 }, w[3] = { m20, m21, m22 };
        for (uint32_t k = 0; k < 3; k++) {
            planes[0][k] = w[k] / 64;
            planes[1][k] = (FOCAL * r[k] + (SCREEN_W / 2) * w[k]) / 2048;
            planes[2][k] = (-FOCAL * r[k] + (SCREEN_W / 2) * w[k]) / 2048;
            planes[3][k] = (-FOCAL * u[k] + (SCREEN_H / 2) * w[k]) / 2048;
            planes[4][k] = (FOCAL * u[k] + (SCREEN_H / 2) * w[k]) / 2048;
        }
        for (uint32_t pl = 0; pl < 5; pl++) {
            for (uint32_t k = 0; k < 3; k++) planes[pl][3 + k] = planes[pl][k] < 0 ? -planes[pl][k] : planes[pl][k];
            planes[pl][6] = 0;
            planes[pl][7] = 0;
        }
        planes[0][6] = NEAR_Z * 1024;
        planes[0][7] = (NEAR_Z + 64) * 1024;   /* margin: the grid transform rounds a little */
    }

    for (uint32_t f = 0; f < ROOM_NUM_FACES; f++) {
        const uint32_t axis = room_face_axis[f];
        const int32_t camc = axis == 0 ? cx : (axis == 1 ? cy : cz);
        const int32_t side = camc - room_face_coord[f];
        _face_front[f] = room_face_sign[f] > 0 ? side > 0 : side < 0;
        if (!_face_front[f]) continue;

        /* Whole-face view cull: the face is a flat axis-aligned box (centre, half extents). It's
         * out if it lies wholly on the outside of any frustum plane: n.c + |n|.h < threshold. */
        {
            const int16_t *fc = _face_c[f], *fh = _face_h[f];
            const int32_t dx = fc[0] - cx, dy = fc[1] - cy, dz = fc[2] - cz;
            const int32_t hx = fh[0], hy = fh[1], hz = fh[2];
            bool out = false, inside = true;
            for (uint32_t k = 0; k < 5; k++) {
                const int32_t *pl = planes[k];
                const int32_t nd = pl[0] * dx + pl[1] * dy + pl[2] * dz, nh = pl[3] * hx + pl[4] * hy + pl[5] * hz;
                if (nd + nh < pl[6]) {
                    out = true;
                    break;
                }
                if (nd - nh < pl[7]) inside = false;
            }
            if (out) {
                _face_front[f] = 0;
                continue;
            }
            /* 2: wholly inside the view (all its vertices project, every quad is drawn) */
            if (inside) _face_front[f] = 2;
        }

        const uint32_t v0 = room_face_vert_start[f];
        const uint32_t nu1 = room_face_nu[f] + 1u, nv1 = room_face_nv[f] + 1u;
#ifdef BENCH
        _n_xf += nu1 * nv1;
#endif
        int32_t rx[ROOM_MAX_GRID], ry[ROOM_MAX_GRID], rz[ROOM_MAX_GRID];
        const int16_t *p = &room_vert_pos[v0 * 3];
        for (uint32_t iu = 0; iu < nu1; iu++, p += 3) {
            const int32_t dx = p[0] - cx, dy = p[1] - cy, dz = p[2] - cz;
            rx[iu] = (m00 * dx + m02 * dz) >> 16;
            ry[iu] = (m10 * dx + m11 * dy + m12 * dz) >> 16;
            rz[iu] = (m20 * dx + m21 * dy + m22 * dz) >> 16;
        }
        vtx_t *t = &_v[v0];
        int32_t ox = 0, oy = 0, oz = 0;
        for (uint32_t iv = 0; iv < nv1; iv++) {
            if (iv != 0) {
                const int16_t *q = &room_vert_pos[(v0 + iv * nu1) * 3];
                const int32_t dx = q[0] - cx, dy = q[1] - cy, dz = q[2] - cz;
                ox = ((m00 * dx + m02 * dz) >> 16) - rx[0];
                oy = ((m10 * dx + m11 * dy + m12 * dz) >> 16) - ry[0];
                oz = ((m20 * dx + m21 * dy + m22 * dz) >> 16) - rz[0];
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

/* View-space x, y of a vertex (only the rare near-plane fix-up needs them). */
static void
_view_xy(uint32_t v, int32_t *x, int32_t *y)
{
    const int16_t *p = &room_vert_pos[v * 3];
    const int32_t dx = p[0] - _cam_x, dy = p[1] - EYE_Y, dz = p[2] - _cam_z;
    *x = (_m[0][0] * dx + _m[0][2] * dz) >> 16;
    *y = (_m[1][0] * dx + _m[1][1] * dy + _m[1][2] * dz) >> 16;
}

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
#define QV_NEAR 0x8000
static uint16_t _vq[NQ];
static uint16_t _vq_face[NQ];

__attribute__((noinline)) static uint32_t
_build_quads(void)
{
    const uint16_t tag = _frame_tag;
    uint32_t nq = 0, nn = 0;
#ifdef BENCH
    const uint16_t tb0 = cpu_frt_count_get();
#endif

    /* 1. cull, and gather the vertices the surviving quads need */
    for (uint32_t f = 0; f < ROOM_NUM_FACES; f++) {
        if (!_face_front[f]) continue;
        if (_face_front[f] == 2) {
            /* wholly in view: every quad is drawn and every vertex (a face's own) is needed */
            for (uint32_t q = room_face_quad_start[f]; q < room_face_quad_start[f + 1]; q++) {
                _vq[nq] = (uint16_t)q;
                _vq_face[nq++] = (uint16_t)f;
            }
            for (uint32_t v = room_face_vert_start[f]; v < room_face_vert_start[f + 1]; v++) {
                _v[v].lit = tag;
                _need[nn++] = (uint16_t)v;
            }
#ifdef BENCH
            _n_qit += room_face_quad_start[f + 1] - room_face_quad_start[f];
#endif
            continue;
        }
        const uint16_t *qv = &room_quad_verts[room_face_quad_start[f] * 4];
        for (uint32_t q = room_face_quad_start[f]; q < room_face_quad_start[f + 1]; q++, qv += 4) {
#ifdef BENCH
            _n_qit++;
#endif
            vtx_t * const a = &_v[qv[0]], * const b = &_v[qv[1]], * const c = &_v[qv[2]], * const d = &_v[qv[3]];
            const uint32_t behind = (a->z < NEAR_Z) + (b->z < NEAR_Z) + (c->z < NEAR_Z) + (d->z < NEAR_Z);
            if (behind == 4) continue;
            if (behind == 0) {
                /* cheap screen cull when all four corners are projected */
                if ((a->sx < -SCREEN_W / 2 && b->sx < -SCREEN_W / 2 && c->sx < -SCREEN_W / 2 && d->sx < -SCREEN_W / 2) ||
                    (a->sx > SCREEN_W / 2 && b->sx > SCREEN_W / 2 && c->sx > SCREEN_W / 2 && d->sx > SCREEN_W / 2) ||
                    (a->sy < -SCREEN_H / 2 && b->sy < -SCREEN_H / 2 && c->sy < -SCREEN_H / 2 && d->sy < -SCREEN_H / 2) ||
                    (a->sy > SCREEN_H / 2 && b->sy > SCREEN_H / 2 && c->sy > SCREEN_H / 2 && d->sy > SCREEN_H / 2))
                    continue;
                _vq[nq] = (uint16_t)q;
            } else {
                _vq[nq] = (uint16_t)(q | QV_NEAR);
            }
            _vq_face[nq++] = (uint16_t)f;
            if (a->lit != tag) { a->lit = tag; _need[nn++] = qv[0]; }
            if (b->lit != tag) { b->lit = tag; _need[nn++] = qv[1]; }
            if (c->lit != tag) { c->lit = tag; _need[nn++] = qv[2]; }
            if (d->lit != tag) { d->lit = tag; _need[nn++] = qv[3]; }
        }
    }

    /* 2. light the gathered vertices */
    _n_need = nn;
#ifdef BENCH
    const uint16_t tl = cpu_frt_count_get();
    _t_cull = (uint16_t)(tl - tb0);
#endif
    _light_needed();
#ifdef BENCH
    _t_lit += (uint16_t)(cpu_frt_count_get() - tl);
    _n_lit += nn;
#endif

    /* 3. VDP1 commands + gouraud tables, straight into their slots; depth buckets */
    for (uint32_t b = 0; b < NBUCKETS; b++) _bucket_head[b] = 0xFFFF;
    _gouraud_half ^= 1;
    _grda0 = ((((uintptr_t)_vram.gouraud_base) >> 3) & 0xFFFF) + (_gouraud_half ? 1024 : 0);
    const uint8_t * const colours = _double ? _qcol2 : room_quad_colour;
    const bool debug_colours = _view == VIEW_QUADS || _view == VIEW_CLUSTERS || _view == VIEW_FACES;
    const bool textured = _view == VIEW_NORMAL || _view == VIEW_DIRECT || _view == VIEW_BOUNCE;
    const uint32_t ctrl = (textured ? _w_tex_ctrl : _w_poly_ctrl) | VDP1_CMDT_LINK_TYPE_JUMP_ASSIGN;
    const uint32_t pmod = textured ? _w_tex_pmod : _w_poly_pmod;
    uint32_t *cw = (uint32_t *)&_cmdt_list->cmdts[ORDER_FIRST_QUAD];
    uint32_t *gw = (uint32_t *)_gouraud;
    for (uint32_t n = 0; n < nq; n++, cw += 8, gw += 2) {
        const uint32_t q = _vq[n] & ~QV_NEAR;
        const uint16_t *qv = &room_quad_verts[q * 4];
        const uint8_t *m = &colours[q * 3];
        const uint8_t *g0 = _g_lut[m[0]], *g1 = _g_lut[m[1]], *g2 = _g_lut[m[2]];
        uint32_t colour = 0x8000 | (m[2] << 10) | (m[1] << 5) | m[0];
        uint32_t zsum;
        cw[0] = ctrl << 16;                               /* link set by _emit */
        cw[2] = textured ? _q_srca_size[q] : 0;
        cw[7] = (_grda0 + n) << 16;
        if ((_vq[n] & QV_NEAR) == 0) {
            const vtx_t *a = &_v[qv[0]], *b = &_v[qv[1]], *c = &_v[qv[2]], *d = &_v[qv[3]];
            cw[3] = a->sxy; cw[4] = b->sxy; cw[5] = c->sxy; cw[6] = d->sxy;
#define GC(t) (0x8000u | ((uint32_t)g2[(t)->scale[2]] << 10) | ((uint32_t)g1[(t)->scale[1]] << 5) | g0[(t)->scale[0]])
            gw[0] = (GC(a) << 16) | GC(b);
            gw[1] = (GC(c) << 16) | GC(d);
#undef GC
            zsum = (uint32_t)(a->z + b->z + c->z + d->z);
        } else {
            uint16_t g[4];
            int16_t *pts = (int16_t *)&cw[3];
            zsum = 0;
            for (uint32_t i = 0; i < 4; i++) {
                const vtx_t *t = &_v[qv[i]];
                if (t->z >= NEAR_Z) {
                    pts[i * 2] = t->sx;
                    pts[i * 2 + 1] = t->sy;
                    g[i] = _gouraud_colour(t->scale, m);
                    zsum += (uint32_t)t->z;
                } else {
                    /* behind the near plane: slide it along an edge towards a vertex in front */
                    uint32_t wi = qv[(i + 1) & 3];
                    if (_v[wi].z < NEAR_Z) wi = qv[(i + 3) & 3];
                    if (_v[wi].z < NEAR_Z) wi = qv[(i + 2) & 3];
                    const vtx_t *w = &_v[wi];
                    int32_t tx, ty, wx, wy;
                    _view_xy(qv[i], &tx, &ty);
                    _view_xy(wi, &wx, &wy);
                    const int32_t tq = ((NEAR_Z - t->z) * 4096) / (w->z - t->z);   /* Q12, rare */
                    const int32_t x = tx + ((wx - tx) * tq) / 4096;
                    const int32_t y = ty + ((wy - ty) * tq) / 4096;
                    pts[i * 2] = _clampc((x * FOCAL) / NEAR_Z);
                    pts[i * 2 + 1] = _clampc(-(y * FOCAL) / NEAR_Z);
                    uint8_t s3[3];
                    for (uint32_t k = 0; k < 3; k++)
                        s3[k] = (uint8_t)(t->scale[k] + (((int32_t)w->scale[k] - t->scale[k]) * tq) / 4096);
                    g[i] = _gouraud_colour(s3, m);
                    zsum += NEAR_Z;
                }
            }
            gw[0] = ((uint32_t)g[0] << 16) | g[1];
            gw[1] = ((uint32_t)g[2] << 16) | g[3];
        }
        if (debug_colours) {
            const uint32_t f = _vq_face[n];
            const uint32_t id = _view == VIEW_QUADS ? q : (_view == VIEW_CLUSTERS ? room_patch_cluster[q] : f);
            const uint32_t h = (id + 1) * 2654435761u;
            colour = 0x8000 | ((8 + ((h >> 27) & 15)) << 10) | ((8 + ((h >> 22) & 15)) << 5) | (8 + ((h >> 17) & 15));
            const uint32_t flat = 0x8000 | (16 << 10) | (16 << 5) | 16;
            gw[0] = gw[1] = (flat << 16) | flat;
        }
        cw[1] = (pmod << 16) | colour;
        uint32_t bk = zsum >> (2 + BUCKET_SHIFT);
        if (bk >= NBUCKETS) bk = NBUCKETS - 1;
        _qnext[n] = _bucket_head[bk];
        _bucket_head[bk] = (uint16_t)n;
    }
    return nq;
}

static void
_emit(void)
{
    static const vdp1_cmdt_draw_mode_t mode = { .cc_mode = 4 };   /* gouraud */
    vdp1_cmdt_t * const cmdts = &_cmdt_list->cmdts[0];
    const uint32_t nq = _n_drawn;

    /* depth order: chain the quad commands far to near with jump links */
    uint16_t *link = &cmdts[ORDER_LOCAL].cmd_link;
    const uint32_t first = _link0 + ORDER_FIRST_QUAD * 4;   /* links count 8-byte units */
    for (int32_t b = NBUCKETS - 1; b >= 0; b--) {
        for (uint32_t i = _bucket_head[b]; i != 0xFFFF; i = _qnext[i]) {
            *link = (uint16_t)(first + i * 4);
            link = &cmdts[ORDER_FIRST_QUAD + i].cmd_link;
        }
    }
    *link = (uint16_t)(first + nq * 4);   /* then the arm, candle and flame, in order */

    /* the arm, candle and flame: always in front */
    static const vdp1_cmdt_draw_mode_t flame_mode = { .cc_mode = 0 };
    uint32_t slot = nq;
    for (uint32_t i = 0; i < _n_extra; i++) {
        const extra_t *x = &_extra[i];
        vdp1_cmdt_t *c = &cmdts[ORDER_FIRST_QUAD + slot];
        memset(c, 0, sizeof(*c));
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
    if (slot != 0) {
        volatile uint32_t *dst = (volatile uint32_t *)&_vram.gouraud_base[_gouraud_half ? 1024 : 0];
        const uint32_t *src = (const uint32_t *)_gouraud;
        for (uint32_t i = 0; i < slot * 2; i++) dst[i] = src[i];
    }
    vdp1_sync_cmdt_list_put(_cmdt_list, 0);
    vdp1_sync_render();
    vdp1_sync();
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
    vdp1_vram_partitions_set(CMDT_COUNT + 8, 0x60000, 2048, 256);

    /* Variable frame rate, capped at 30 Hz: frame buffers only swap once plotting has finished.
     * libyaul's default (auto) swaps every field regardless, which cut the end off the draw list
     * (always the nearest quads) whenever a frame took more than 1/60 s: the flickering holes. */
    vdp1_sync_interval_set(-2);
    vdp1_vram_partitions_get(&_vram);

    /* upload every quad's texture once; they never change */
    _Static_assert(ROOM_TEX_BYTES <= 0x60000, "quad textures exceed the VDP1 texture area");
    memcpy(_vram.texture_base, room_tex, ROOM_TEX_BYTES);

    _cmdt_list = vdp1_cmdt_list_alloc(CMDT_COUNT);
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
        /* textured: RGB texels + gouraud; texels all have the MSB set, so nothing is transparent */
        static const vdp1_cmdt_draw_mode_t tex_mode = {
            .cc_mode = 4, .color_mode = VDP1_CMDT_CM_RGB_32768,
            .trans_pixel_disable = 1, .end_code_disable = 1
        };
        vdp1_cmdt_t t;
        memset(&t, 0, sizeof(t));
        vdp1_cmdt_distorted_sprite_set(&t);
        vdp1_cmdt_draw_mode_set(&t, tex_mode);
        _w_tex_ctrl = t.cmd_ctrl;
        _w_tex_pmod = t.cmd_pmod;
        memset(&t, 0, sizeof(t));
        vdp1_cmdt_polygon_set(&t);
        vdp1_cmdt_draw_mode_set(&t, mode);
        _w_poly_ctrl = t.cmd_ctrl;
        _w_poly_pmod = t.cmd_pmod;
        for (uint32_t q = 0; q < NQ; q++) {
            memset(&t, 0, sizeof(t));
            vdp1_cmdt_char_base_set(&t, (vdp1_vram_t)((uintptr_t)_vram.texture_base + room_quad_tex_off[q] * 2u));
            vdp1_cmdt_char_size_set(&t, room_quad_tex_w[q], room_quad_tex_h[q]);
            _q_srca_size[q] = ((uint32_t)t.cmd_srca << 16) | t.cmd_size;
        }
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
}

static void
_vblank_out_handler(void *work __unused)
{
    smpc_peripheral_intback_issue();
}
