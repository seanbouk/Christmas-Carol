/*
 * Light demo: the room's floor seen from above, one VDP1 gouraud quad per lighting patch.
 *
 *   slave  - runs lt_sweep() on the full baked room in a loop, as fast as it can.
 *   master - every frame: turns patch light into per-vertex gouraud values for the floor,
 *            and every few seconds switches a candle's direct light on or off. You can watch
 *            the bounce light build up and drain away, and read the slave's sweep rate.
 *
 * The A button switches the candle by hand.
 */
#include <yaul.h>

#include <stdio.h>
#include <string.h>

#include "lighting.h"
#include "room_light_data.h"

#define SCREEN_WIDTH 320
#define SCREEN_HEIGHT 224

#define NU ROOM_FLOOR_NU
#define NV ROOM_FLOOR_NV
#define NQUADS (NU * NV)
#define CELL 16

#define ORDER_SYSTEM_CLIP 0
#define ORDER_LOCAL_COORDS 1
#define ORDER_QUADS 2
#define ORDER_END (ORDER_QUADS + NQUADS)
#define ORDER_COUNT (ORDER_END + 1)

/* Shared between CPUs: cache-through so neither sees stale data. */
static int16_t _direct[ROOM_NUM_PATCHES * 3] __uncached;
static int16_t _indirect[ROOM_NUM_PATCHES * 3] __uncached;
static volatile uint32_t _sweeps __uncached;

/* Slave-only scratch: cached. */
static int16_t _cluster_out[ROOM_NUM_CLUSTERS * 3];
static int32_t _cluster_acc[ROOM_NUM_CLUSTERS * 3];

static lt_system _sys;

static uint8_t _g_lut[2048];   /* light (Q12 >> 4) -> 5-bit gouraud */
static uint16_t _vert_g[(NU + 1) * (NV + 1)][3];

static vdp1_cmdt_list_t *_cmdt_list;
static vdp1_vram_partitions_t _vram;
static smpc_peripheral_digital_t _digital;

static void _slave_entry(void);
static void _vblank_out_handler(void *work);
static void _cmdt_list_init(void);
static void _set_candle(bool on);
static void _update_gouraud(void);

int
main(void)
{
    uint32_t frame = 0;
    uint32_t last_sweeps = 0;
    uint32_t rate = 0;
    bool candle = true;

    for (uint32_t i = 0; i < 2048; i++) {
        const uint32_t l = i << 4;              /* Q12 */
        _g_lut[i] = (uint8_t)((31u * l) / (l + 3850u)); /* 31 L / (L + 0.94) */
    }

    _sys.num_patches = ROOM_NUM_PATCHES;
    _sys.num_clusters = ROOM_NUM_CLUSTERS;
    _sys.link_start = room_link_start;
    _sys.link_cluster = room_link_cluster;
    _sys.link_weight = room_link_weight;
    _sys.patch_cluster = room_patch_cluster;
    _sys.patch_share = room_patch_share;
    _sys.patch_albedo = room_patch_albedo;
    _sys.direct = _direct;
    _sys.indirect = _indirect;
    _sys.cluster_out = _cluster_out;
    _sys.cluster_acc = _cluster_acc;
    lt_reset(&_sys);
    _set_candle(candle);
    _sweeps = 0;

    dbgio_init();
    dbgio_dev_default_init(DBGIO_DEV_VDP2_ASYNC);
    dbgio_dev_font_load();

    _cmdt_list_init();

    cpu_dual_comm_mode_set(CPU_DUAL_ENTRY_ICI);
    cpu_dual_slave_set(_slave_entry);

    while (true) {
        smpc_peripheral_process();
        smpc_peripheral_digital_port(1, &_digital);

        frame++;

        /* The slave may still be booting when we first notify it, so keep poking it until it
         * reports in. Once it's inside its endless sweep loop, extra pokes do nothing. */
        if (_sweeps == 0) {
            cpu_dual_slave_notify();
        }
        if ((_digital.pressed.raw & PERIPHERAL_DIGITAL_A) != 0 || (frame % 240) == 0) {
            candle = !candle;
            _set_candle(candle);
        }

        if ((frame % 60) == 0) {
            const uint32_t s = _sweeps;
            rate = s - last_sweeps;  /* ~sweeps per second at 60Hz */
            last_sweeps = s;
        }

        _update_gouraud();

        dbgio_printf("[H[2J"
                     "Christmas Carol: light demo\n"
                     "patches %u  clusters %u  links %u\n"
                     "slave sweeps/s: %lu  (total %lu)\n"
                     "candle: %s   (A to toggle)\n"
                     "bounce at a floor patch (Q12): %d\n",
                     ROOM_NUM_PATCHES, ROOM_NUM_CLUSTERS, ROOM_NUM_LINKS,
                     rate, _sweeps, candle ? "ON" : "off",
                     _indirect[(ROOM_FLOOR_PATCH_BASE + NU * (NV / 2) + 2) * 3]);
        dbgio_flush();

        vdp1_sync_cmdt_list_put(_cmdt_list, 0);
        vdp1_sync_render();
        vdp1_sync();
        vdp2_sync();
        vdp2_sync_wait();
    }

    return 0;
}

void
user_init(void)
{
    smpc_peripheral_init();

    vdp2_tvmd_display_res_set(VDP2_TVMD_INTERLACE_NONE, VDP2_TVMD_HORZ_NORMAL_A,
        VDP2_TVMD_VERT_224);
    vdp2_scrn_back_color_set(VDP2_VRAM_ADDR(3, 0x01FFFE), RGB1555(1, 0, 0, 2));
    vdp2_sprite_priority_set(0, 6);

    vdp1_env_t env;
    vdp1_env_default_init(&env);
    env.erase_color = RGB1555(1, 0, 0, 2);
    vdp1_env_set(&env);

    vdp_sync_vblank_out_set(_vblank_out_handler, NULL);
    vdp2_tvmd_display_set();
    vdp1_vram_partitions_get(&_vram);

    vdp2_sync();
    vdp2_sync_wait();
}

static void
_slave_entry(void)
{
    /* Never returns: the slave's whole job is propagating bounce light. */
    while (true) {
        lt_sweep(&_sys);
        _sweeps++;
    }
}

static void
_set_candle(bool on)
{
    for (uint32_t i = 0; i < ROOM_NUM_PATCHES * 3; i++)
        _direct[i] = on ? room_candle_direct[i] : 0;
}

static inline uint32_t
_patch_light(int32_t iu, int32_t iv, uint32_t k)
{
    const uint32_t p = ROOM_FLOOR_PATCH_BASE + (uint32_t)(iv * NU + iu);
    int32_t l = (int32_t)_direct[p * 3 + k] + _indirect[p * 3 + k];
    if (l > 32767) l = 32767;
    return (uint32_t)l;
}

static void
_update_gouraud(void)
{
    /* Vertex light = average of the (up to 4) floor patches around it. */
    for (int32_t vv = 0; vv <= NV; vv++) {
        for (int32_t vu = 0; vu <= NU; vu++) {
            for (uint32_t k = 0; k < 3; k++) {
                uint32_t sum = 0, n = 0;
                for (int32_t dv = -1; dv <= 0; dv++) {
                    for (int32_t du = -1; du <= 0; du++) {
                        const int32_t iu = vu + du, iv = vv + dv;
                        if (iu < 0 || iv < 0 || iu >= NU || iv >= NV) continue;
                        sum += _patch_light(iu, iv, k);
                        n++;
                    }
                }
                _vert_g[vv * (NU + 1) + vu][k] = _g_lut[(sum / n) >> 4];
            }
        }
    }

    vdp1_gouraud_table_t *gt = _vram.gouraud_base;
    for (int32_t iv = 0; iv < NV; iv++) {
        for (int32_t iu = 0; iu < NU; iu++) {
            const uint16_t *a = _vert_g[iv * (NU + 1) + iu];
            const uint16_t *b = _vert_g[iv * (NU + 1) + iu + 1];
            const uint16_t *c = _vert_g[(iv + 1) * (NU + 1) + iu + 1];
            const uint16_t *d = _vert_g[(iv + 1) * (NU + 1) + iu];
            vdp1_gouraud_table_t *t = &gt[iv * NU + iu];
            t->colors[0] = RGB1555(1, a[0], a[1], a[2]);
            t->colors[1] = RGB1555(1, b[0], b[1], b[2]);
            t->colors[2] = RGB1555(1, c[0], c[1], c[2]);
            t->colors[3] = RGB1555(1, d[0], d[1], d[2]);
        }
    }
}

static void
_cmdt_list_init(void)
{
    static const int16_vec2_t system_clip = INT16_VEC2_INITIALIZER(SCREEN_WIDTH - 1, SCREEN_HEIGHT - 1);
    static const int16_vec2_t local = INT16_VEC2_INITIALIZER((SCREEN_WIDTH - NU * CELL) / 2,
                                                             (SCREEN_HEIGHT - NV * CELL) / 2 + 16);
    /* Gouraud adds to the polygon colour; with a base of 16 grey the pixel is the gouraud value. */
    const vdp1_cmdt_draw_mode_t gouraud_mode = { .cc_mode = 4 };

    _cmdt_list = vdp1_cmdt_list_alloc(ORDER_COUNT);
    memset(&_cmdt_list->cmdts[0], 0, sizeof(vdp1_cmdt_t) * ORDER_COUNT);
    _cmdt_list->count = ORDER_COUNT;

    vdp1_cmdt_t *cmdts = &_cmdt_list->cmdts[0];
    vdp1_cmdt_system_clip_coord_set(&cmdts[ORDER_SYSTEM_CLIP]);
    vdp1_cmdt_vtx_system_clip_coord_set(&cmdts[ORDER_SYSTEM_CLIP], system_clip);
    vdp1_cmdt_local_coord_set(&cmdts[ORDER_LOCAL_COORDS]);
    vdp1_cmdt_vtx_local_coord_set(&cmdts[ORDER_LOCAL_COORDS], local);

    vdp1_gouraud_table_t *gt = _vram.gouraud_base;
    for (int32_t iv = 0; iv < NV; iv++) {
        for (int32_t iu = 0; iu < NU; iu++) {
            vdp1_cmdt_t *c = &cmdts[ORDER_QUADS + iv * NU + iu];
            /* floor u = world x (left->right), v = world z (top = back wall with the fire) */
            const int16_vec2_t pts[4] = {
                INT16_VEC2_INITIALIZER(iu * CELL, iv * CELL),
                INT16_VEC2_INITIALIZER((iu + 1) * CELL - 1, iv * CELL),
                INT16_VEC2_INITIALIZER((iu + 1) * CELL - 1, (iv + 1) * CELL - 1),
                INT16_VEC2_INITIALIZER(iu * CELL, (iv + 1) * CELL - 1),
            };
            vdp1_cmdt_polygon_set(c);
            vdp1_cmdt_color_set(c, RGB1555(1, 16, 16, 16));
            vdp1_cmdt_draw_mode_set(c, gouraud_mode);
            vdp1_cmdt_vtx_set(c, pts);
            vdp1_cmdt_gouraud_base_set(c, (uint32_t)&gt[iv * NU + iu]);
        }
    }
    vdp1_cmdt_end_set(&cmdts[ORDER_END]);
}

static void
_vblank_out_handler(void *work __unused)
{
    smpc_peripheral_intback_issue();
}
