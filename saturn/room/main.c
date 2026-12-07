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
 * Controls: D-pad up/down walk, left/right turn, L/R strafe. START: back to the demo walk
 * (or toggle the HUD while in it). With no input it walks a loop by itself.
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
#define CMDT_COUNT (NQ + 3)

#define NBUCKETS 256
#define BUCKET_SHIFT 5             /* Q10 z >> 5 -> 1/32 m buckets, 8 m deep */
#define SLICES 4                   /* candle light for the slave: 1/SLICES of vertices per frame */

#define CANDLE_I8 435              /* intensity 1.7, Q8 */
static const uint32_t _candle_col[3] = { 256, 159, 77 };  /* warm, Q8 */
static const uint32_t _ambient[3] = { 102, 123, 184 };    /* faint night blue, Q12 */

/* ---------------------------------------------------------------- shared with the slave */
static int16_t _direct[NP * 3] __uncached;     /* master -> slave */
static int16_t _indirect[NP * 3] __uncached;   /* slave's patch bounce */
static uint16_t _vind[NV * 3] __uncached;      /* slave -> master: bounce per vertex */
static volatile uint32_t _sweeps __uncached;
static int16_t _cluster_out[ROOM_NUM_CLUSTERS * 3];
static int32_t _cluster_acc[ROOM_NUM_CLUSTERS * 3];
static lt_system _sys;

/* ---------------------------------------------------------------- master state */
typedef struct {                   /* one cache line per vertex */
    int32_t x, y, z;               /* view space, Q10 */
    int16_t sx, sy;                /* screen */
    uint8_t state;                 /* 1 projected, 2 behind the near plane */
    uint8_t scale[3];              /* light scale 0..31, valid when lit == frame tag */
    uint16_t lit;
    uint16_t pad;
} vtx_t;

static vtx_t _v[NV];
static uint32_t _vdirect[NV][3];   /* Q12 candle light per vertex */
static uint8_t _face_front[ROOM_NUM_FACES];
static uint8_t _scale_lut[2048];
static uint8_t _g_lut[32][32];     /* [mean texel][light scale] -> gouraud value */
static uint16_t _frame_tag = 1;

typedef struct {
    int16_vec2_t pts[4];
    uint16_t g[4];
    uint16_t colour;
    uint16_t quad;                 /* source quad, for its texture */
    uint16_t next;
} quad_out_t;

static quad_out_t _quads[NQ];
static uint16_t _bucket_head[NBUCKETS];
static vdp1_gouraud_table_t _gouraud[NQ] __aligned(16);
static uint32_t _gouraud_half;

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

/* camera, Q10 metres, yaw 0..1023 (0 = facing the fireplace, -z) */
static int32_t _cam_x = 2560, _cam_z = 3900;
static int32_t _yaw = 0;
static int32_t _m[3][3];           /* view rotation rows, Q16 */
static int32_t _candle[3];
static int32_t _candle_i8 = CANDLE_I8;

/* candle visibility grid cell + bilinear weights for this frame */
static const uint8_t *_vis_cell[4];
static uint32_t _vis_w[4];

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

    cpu_frt_init(CPU_FRT_CLOCK_DIV_128);   /* 1 tick = 4.47 us, wraps at 293 ms */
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
        const uint16_t t0 = cpu_frt_count_get();
        _prepare_candle();
        _light_slice(frame % SLICES);
        const uint16_t t1 = cpu_frt_count_get();
        _transform();
        const uint16_t t2 = cpu_frt_count_get();
        quads = _build_quads();
        const uint16_t t3 = cpu_frt_count_get();
        _emit();
        const uint16_t t4 = cpu_frt_count_get();
        _t_light = (uint16_t)(t1 - t0); _t_xform = (uint16_t)(t2 - t1);
        _t_build = (uint16_t)(t3 - t2); _t_emit = (uint16_t)(t4 - t3);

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
            if (hud) {
                dbgio_printf("fps %lu bounce/s %lu quads %lu%s\n"
                             "ms: light %lu xform %lu quads %lu emit %lu wait %lu\n"
                             "view: %s  (X next, Y back)\n",
                    fps, sweep_rate, quads, manual ? "" : " demo",
                    _t_light * 447 / 100000, _t_xform * 447 / 100000, _t_build * 447 / 100000,
                    _t_emit * 447 / 100000, _t_wait * 447 / 100000,
                    _view_names[_view]);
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
    vdp2_sprite_priority_set(0, 6);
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
    const uint16_t held = _digital.pressed.raw;   /* libyaul: "pressed" = down now, "held" = went down this frame */
    const uint16_t moves = PERIPHERAL_DIGITAL_UP | PERIPHERAL_DIGITAL_DOWN | PERIPHERAL_DIGITAL_LEFT |
                           PERIPHERAL_DIGITAL_RIGHT | PERIPHERAL_DIGITAL_L | PERIPHERAL_DIGITAL_R;
    if ((held & moves) != 0) *manual = true;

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

    /* the candle is held in front, a little to the right and below the eye */
    const int32_t s = _sin(_yaw), c = _cos(_yaw);
    _candle[0] = _cam_x + (360 * s + 190 * c) / 16384;
    _candle[1] = ROOM_CANDLE_Y;
    _candle[2] = _cam_z + (-360 * c + 190 * s) / 16384;

    static uint32_t seed = 12345;   /* flicker */
    seed = seed * 1103515245u + 12345u;
    _candle_i8 = CANDLE_I8 - 20 + (int32_t)((seed >> 16) % 40);
}

/* ---------------------------------------------------------------- candle light */

static void
_prepare_candle(void)
{
    int32_t gx = _candle[0] - ROOM_GRID_X0, gz = _candle[2] - ROOM_GRID_Z0;
    if (gx < 0) gx = 0;
    if (gz < 0) gz = 0;
    int32_t ix = gx / ROOM_GRID_STEP, iz = gz / ROOM_GRID_STEP;
    if (ix > ROOM_GRID_NX - 2) ix = ROOM_GRID_NX - 2;
    if (iz > ROOM_GRID_NZ - 2) iz = ROOM_GRID_NZ - 2;
    int32_t fx = ((gx - ix * ROOM_GRID_STEP) * 256) / ROOM_GRID_STEP;
    int32_t fz = ((gz - iz * ROOM_GRID_STEP) * 256) / ROOM_GRID_STEP;
    if (fx > 256) fx = 256;
    if (fz > 256) fz = 256;
    _vis_w[0] = (uint32_t)((256 - fx) * (256 - fz)) >> 8;
    _vis_w[1] = (uint32_t)(fx * (256 - fz)) >> 8;
    _vis_w[2] = (uint32_t)((256 - fx) * fz) >> 8;
    _vis_w[3] = (uint32_t)(fx * fz) >> 8;
    _vis_cell[0] = &room_candle_vis[(iz * ROOM_GRID_NX + ix) * ROOM_VIS_STRIDE];
    _vis_cell[1] = _vis_cell[0] + ROOM_VIS_STRIDE;
    _vis_cell[2] = _vis_cell[0] + ROOM_GRID_NX * ROOM_VIS_STRIDE;
    _vis_cell[3] = _vis_cell[2] + ROOM_VIS_STRIDE;
}

static inline uint32_t
_vis2(const uint8_t *cell, uint32_t v)
{
    uint32_t b = cell[v >> 2];   /* 4 vertices per byte; fixed shifts only */
    if (v & 2) b >>= 4;
    if (v & 1) b >>= 2;
    return b & 3;
}

/* Candle light arriving at vertex v (Q12, before colour). */
static uint32_t
_candle_at(uint32_t v)
{
    const uint32_t vis = _vis_w[0] * _vis2(_vis_cell[0], v) + _vis_w[1] * _vis2(_vis_cell[1], v) +
                         _vis_w[2] * _vis2(_vis_cell[2], v) + _vis_w[3] * _vis2(_vis_cell[3], v);
    if (vis == 0) return 0;
    const int16_t *p = &room_vert_pos[v * 3];
    const int32_t dx = _candle[0] - p[0], dy = _candle[1] - p[1], dz = _candle[2] - p[2];
    const uint32_t f = room_vert_face[v];
    const uint32_t axis = room_face_axis[f];
    const int32_t comp = axis == 0 ? dx : (axis == 1 ? dy : dz);
    const int32_t ndotv = room_face_sign[f] > 0 ? comp : -comp;
    if (ndotv <= 0) return 0;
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
static void
_light_slice(uint32_t slice)
{
    const uint32_t v0 = (NV * slice) / SLICES, v1 = (NV * (slice + 1)) / SLICES;
    for (uint32_t v = v0; v < v1; v++) _store_direct(v, _candle_at(v));

    const uint32_t q0 = (NQ * slice) / SLICES, q1 = (NQ * (slice + 1)) / SLICES;
    for (uint32_t q = q0; q < q1; q++) {
        const uint16_t *qv = &room_quad_verts[q * 4];
        for (uint32_t k = 0; k < 3; k++) {
            uint32_t s = (_vdirect[qv[0]][k] + _vdirect[qv[1]][k] + _vdirect[qv[2]][k] + _vdirect[qv[3]][k]) >> 2;
            _direct[q * 3 + k] = (int16_t)(s > 32767 ? 32767 : s);
        }
    }
}

/* Light scale for a vertex that's about to be drawn: fresh candle + bounce + ambient. */
static inline const uint8_t *
_lit(uint32_t v)
{
    vtx_t *t = &_v[v];
    if (t->lit != _frame_tag) {
        const uint32_t e = _candle_at(v);
        _store_direct(v, e);
        for (uint32_t k = 0; k < 3; k++) {
            uint32_t l = _view == VIEW_DIRECT ? _vdirect[v][k]
                       : _view == VIEW_BOUNCE ? _vind[v * 3 + k]
                       : _vdirect[v][k] + _ambient[k] + _vind[v * 3 + k];
            if (l > 32767) l = 32767;
            t->scale[k] = _scale_lut[l >> 4];
        }
        t->lit = _frame_tag;
    }
    return t->scale;
}

/* ---------------------------------------------------------------- geometry */

static void
_transform(void)
{
    const int32_t cx = _cam_x, cy = EYE_Y, cz = _cam_z;
    const int32_t m00 = _m[0][0], m02 = _m[0][2];
    const int32_t m10 = _m[1][0], m11 = _m[1][1], m12 = _m[1][2];
    const int32_t m20 = _m[2][0], m21 = _m[2][1], m22 = _m[2][2];

    for (uint32_t f = 0; f < ROOM_NUM_FACES; f++) {
        const uint32_t axis = room_face_axis[f];
        const int32_t camc = axis == 0 ? cx : (axis == 1 ? cy : cz);
        const int32_t side = camc - room_face_coord[f];
        _face_front[f] = room_face_sign[f] > 0 ? side > 0 : side < 0;
        if (!_face_front[f]) continue;

        /* Whole-face view cull: the face is an axis-aligned rectangle whose bounds are its first
         * and last vertex. Skip it if all 8 bound corners are behind the camera, or all are past
         * one edge of the screen. Corners behind the near plane can't prove a side test. */
        {
            const int16_t *p0 = &room_vert_pos[room_face_vert_start[f] * 3];
            const int16_t *p1 = &room_vert_pos[(room_face_vert_start[f + 1] - 1) * 3];
            bool behind = true, out_l = true, out_r = true, out_t = true, out_b = true;
            for (uint32_t k = 0; k < 8; k++) {
                const int32_t dx = ((k & 1) ? p1[0] : p0[0]) - cx;
                const int32_t dy = ((k & 2) ? p1[1] : p0[1]) - cy;
                const int32_t dz = ((k & 4) ? p1[2] : p0[2]) - cz;
                const int32_t z = (m20 * dx + m21 * dy + m22 * dz) >> 16;
                if (z < NEAR_Z) {
                    out_l = out_r = out_t = out_b = false;
                    continue;
                }
                behind = false;
                const int32_t x = ((m00 * dx + m02 * dz) >> 16) * FOCAL;
                const int32_t y = ((m10 * dx + m11 * dy + m12 * dz) >> 16) * FOCAL;
                if (x >= -z * (SCREEN_W / 2)) out_l = false;
                if (x <= z * (SCREEN_W / 2)) out_r = false;
                if (y <= z * (SCREEN_H / 2)) out_t = false;
                if (y >= -z * (SCREEN_H / 2)) out_b = false;
            }
            if (behind || out_l || out_r || out_t || out_b) {
                _face_front[f] = 0;
                continue;
            }
        }

        const int16_t *p = &room_vert_pos[room_face_vert_start[f] * 3];
        vtx_t *t = &_v[room_face_vert_start[f]];
        for (uint32_t v = room_face_vert_start[f]; v < room_face_vert_start[f + 1]; v++, p += 3, t++) {
            const int32_t dx = p[0] - cx, dy = p[1] - cy, dz = p[2] - cz;
            const int32_t z = (m20 * dx + m21 * dy + m22 * dz) >> 16;
            t->x = (m00 * dx + m02 * dz) >> 16;
            t->y = (m10 * dx + m11 * dy + m12 * dz) >> 16;
            t->z = z;
            if (z < NEAR_Z) { t->state = 2; continue; }
            cpu_divu_32_32_set(FOCAL << 16, (uint32_t)z);
            const int32_t inv = (int32_t)cpu_divu_quotient_get();
            int32_t sx = (t->x * inv) >> 16, sy = -((t->y * inv) >> 16);
            if (sx > COORD_LIMIT) sx = COORD_LIMIT; else if (sx < -COORD_LIMIT) sx = -COORD_LIMIT;
            if (sy > COORD_LIMIT) sy = COORD_LIMIT; else if (sy < -COORD_LIMIT) sy = -COORD_LIMIT;
            t->sx = (int16_t)sx;
            t->sy = (int16_t)sy;
            t->state = 1;
        }
    }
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

static uint32_t
_build_quads(void)
{
    uint32_t n = 0;
    for (uint32_t b = 0; b < NBUCKETS; b++) _bucket_head[b] = 0xFFFF;

    for (uint32_t f = 0; f < ROOM_NUM_FACES; f++) {
        if (!_face_front[f]) continue;
        const uint16_t *qv = &room_quad_verts[room_face_quad_start[f] * 4];
        for (uint32_t q = room_face_quad_start[f]; q < room_face_quad_start[f + 1]; q++, qv += 4) {
            const vtx_t *a = &_v[qv[0]], *b = &_v[qv[1]], *c = &_v[qv[2]], *d = &_v[qv[3]];
            const uint32_t behind = (a->state == 2) + (b->state == 2) + (c->state == 2) + (d->state == 2);
            if (behind == 4) continue;

            /* cheap screen cull when all four corners are projected */
            if (behind == 0) {
                if ((a->sx < -SCREEN_W / 2 && b->sx < -SCREEN_W / 2 && c->sx < -SCREEN_W / 2 && d->sx < -SCREEN_W / 2) ||
                    (a->sx > SCREEN_W / 2 && b->sx > SCREEN_W / 2 && c->sx > SCREEN_W / 2 && d->sx > SCREEN_W / 2) ||
                    (a->sy < -SCREEN_H / 2 && b->sy < -SCREEN_H / 2 && c->sy < -SCREEN_H / 2 && d->sy < -SCREEN_H / 2) ||
                    (a->sy > SCREEN_H / 2 && b->sy > SCREEN_H / 2 && c->sy > SCREEN_H / 2 && d->sy > SCREEN_H / 2))
                    continue;
            }

            quad_out_t *o = &_quads[n];
            const uint8_t *m = _double ? &_qcol2[q * 3] : &room_quad_colour[q * 3];
            uint32_t zsum = 0;
            for (uint32_t i = 0; i < 4; i++) {
                const uint32_t vi = qv[i];
                const vtx_t *t = &_v[vi];
                const uint8_t *sc = _lit(vi);
                if (t->state == 1) {
                    o->pts[i].x = t->sx;
                    o->pts[i].y = t->sy;
                    o->g[i] = _gouraud_colour(sc, m);
                    zsum += (uint32_t)t->z;
                } else {
                    /* behind the near plane: slide it along an edge towards a vertex in front */
                    uint32_t wi = qv[(i + 1) & 3];
                    if (_v[wi].state != 1) wi = qv[(i + 3) & 3];
                    if (_v[wi].state != 1) wi = qv[(i + 2) & 3];
                    const vtx_t *w = &_v[wi];
                    const uint8_t *sw = _lit(wi);
                    const int32_t tq = ((NEAR_Z - t->z) * 4096) / (w->z - t->z);   /* Q12, rare */
                    const int32_t x = t->x + ((w->x - t->x) * tq) / 4096;
                    const int32_t y = t->y + ((w->y - t->y) * tq) / 4096;
                    o->pts[i].x = _clampc((x * FOCAL) / NEAR_Z);
                    o->pts[i].y = _clampc(-(y * FOCAL) / NEAR_Z);
                    uint8_t s3[3];
                    for (uint32_t k = 0; k < 3; k++)
                        s3[k] = (uint8_t)(sc[k] + (((int32_t)sw[k] - sc[k]) * tq) / 4096);
                    o->g[i] = _gouraud_colour(s3, m);
                    zsum += NEAR_Z;
                }
            }

            o->colour = (uint16_t)(0x8000 | (m[2] << 10) | (m[1] << 5) | m[0]);
            o->quad = (uint16_t)q;
            if (_view == VIEW_QUADS || _view == VIEW_CLUSTERS || _view == VIEW_FACES) {
                const uint32_t id = _view == VIEW_QUADS ? q : (_view == VIEW_CLUSTERS ? room_patch_cluster[q] : f);
                const uint32_t h = (id + 1) * 2654435761u;
                o->colour = (uint16_t)(0x8000 | ((8 + ((h >> 27) & 15)) << 10) |
                                       ((8 + ((h >> 22) & 15)) << 5) | (8 + ((h >> 17) & 15)));
                for (uint32_t i = 0; i < 4; i++) o->g[i] = 0x8000 | (16 << 10) | (16 << 5) | 16;   /* flat */
            }
            uint32_t bk = zsum >> (2 + BUCKET_SHIFT);
            if (bk >= NBUCKETS) bk = NBUCKETS - 1;
            o->next = _bucket_head[bk];
            _bucket_head[bk] = (uint16_t)n;
            n++;
        }
    }
    return n;
}

static void
_emit(void)
{
    static const vdp1_cmdt_draw_mode_t mode = { .cc_mode = 4 };   /* gouraud */
    /* textured: RGB texels + gouraud; texels all have the MSB set, so nothing is transparent */
    static const vdp1_cmdt_draw_mode_t tex_mode = {
        .cc_mode = 4, .color_mode = VDP1_CMDT_CM_RGB_32768,
        .trans_pixel_disable = 1, .end_code_disable = 1
    };
    const bool textured = _view == VIEW_NORMAL || _view == VIEW_DIRECT || _view == VIEW_BOUNCE;
    vdp1_cmdt_t *cmdts = &_cmdt_list->cmdts[0];
    uint32_t slot = 0;
    /* alternate halves so we never overwrite tables the VDP1 may still be drawing with */
    vdp1_gouraud_table_t * const gbase = &_vram.gouraud_base[_gouraud_half ? 1024 : 0];
    _gouraud_half ^= 1;

    for (int32_t b = NBUCKETS - 1; b >= 0; b--) {       /* far to near */
        for (uint16_t i = _bucket_head[b]; i != 0xFFFF; i = _quads[i].next) {
            const quad_out_t *o = &_quads[i];
            vdp1_cmdt_t *c = &cmdts[ORDER_FIRST_QUAD + slot];
            memset(c, 0, sizeof(*c));
            if (textured) {
                const uint32_t qi = o->quad;
                vdp1_cmdt_distorted_sprite_set(c);
                vdp1_cmdt_draw_mode_set(c, tex_mode);
                vdp1_cmdt_char_base_set(c, (vdp1_vram_t)((uintptr_t)_vram.texture_base + room_quad_tex_off[qi] * 2u));
                vdp1_cmdt_char_size_set(c, room_quad_tex_w[qi], room_quad_tex_h[qi]);
            } else {
                vdp1_cmdt_polygon_set(c);
                vdp1_cmdt_color_set(c, (rgb1555_t) { .raw = o->colour });
                vdp1_cmdt_draw_mode_set(c, mode);
            }
            vdp1_cmdt_vtx_set(c, o->pts);
            vdp1_cmdt_gouraud_base_set(c, (uint32_t)&gbase[slot]);
            for (uint32_t k = 0; k < 4; k++) _gouraud[slot].colors[k].raw = o->g[k];
            slot++;
        }
    }
    vdp1_cmdt_end_set(&cmdts[ORDER_FIRST_QUAD + slot]);
    _cmdt_list->count = ORDER_FIRST_QUAD + slot + 1;

    /* The command list is uploaded (and may start plotting) immediately, while the DMA queue
     * only runs at VBLANK-IN, so queued gouraud tables could land after the VDP1 has used
     * them. Instead: wait for the previous frame's VDP1 work, write the tables, then upload. */
    vdp1_sync_wait();
    if (slot != 0) {
        volatile uint16_t *dst = (volatile uint16_t *)gbase;
        const uint16_t *src = (const uint16_t *)_gouraud;
        for (uint32_t i = 0; i < slot * 4; i++) dst[i] = src[i];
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
}

static void
_set_double(bool on)
{
    vdp2_ioregs_t * const r = vdp2_regs_get();   /* shadow registers, committed by vdp2_sync() */
    _double = on;
    if (on) {
        /* sprite colour calc: condition "priority <= 7" (always), ratio 16/32 against the
         * back screen, which is black */
        r->spctl = (r->spctl & ~0x3700) | (0 << 12) | (7 << 8);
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
