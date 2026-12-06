#include "lighting.h"

static inline int16_t sat16(int32_t v)
{
    if (v > 32767) return 32767;
    if (v < 0) return 0;
    return (int16_t)v;
}

void lt_reset(lt_system *s)
{
    uint32_t i;
    for (i = 0; i < (uint32_t)s->num_patches * 3u; i++) s->indirect[i] = 0;
    for (i = 0; i < (uint32_t)s->num_clusters * 3u; i++) s->cluster_out[i] = 0;
}

void lt_update_clusters(lt_system *s)
{
    uint32_t i;
    uint16_t p;
    int32_t *acc = s->cluster_acc;

    for (i = 0; i < (uint32_t)s->num_clusters * 3u; i++) acc[i] = 0;

    for (p = 0; p < s->num_patches; p++) {
        const uint32_t p3 = (uint32_t)p * 3u;
        const uint32_t c3 = (uint32_t)s->patch_cluster[p] * 3u;
        const int32_t share = s->patch_share[p];
        int k;
        for (k = 0; k < 3; k++) {
            /* incoming light (Q12) * albedo (Q15) -> outgoing light (Q12) */
            int32_t in = sat16((int32_t)s->direct[p3 + k] + s->indirect[p3 + k]);
            int32_t out = (in * s->patch_albedo[p3 + k]) >> 15;
            acc[c3 + k] += out * share;
        }
    }

    for (i = 0; i < (uint32_t)s->num_clusters * 3u; i++)
        s->cluster_out[i] = sat16(acc[i] >> 15);
}

void lt_gather(lt_system *s, uint16_t first, uint16_t count)
{
    const int16_t *out = s->cluster_out;
    uint32_t p, end = (uint32_t)first + count;
    if (end > s->num_patches) end = s->num_patches;

    for (p = first; p < end; p++) {
        uint32_t l = s->link_start[p];
        const uint32_t le = s->link_start[p + 1];
        int32_t r = 0, g = 0, b = 0;   /* three MAC.W accumulators on the SH-2 */
        for (; l < le; l++) {
            const int32_t w = s->link_weight[l];
            const int16_t *c = out + (uint32_t)s->link_cluster[l] * 3u;
            r += w * c[0];
            g += w * c[1];
            b += w * c[2];
        }
        s->indirect[p * 3u + 0] = sat16(r >> 15);
        s->indirect[p * 3u + 1] = sat16(g >> 15);
        s->indirect[p * 3u + 2] = sat16(b >> 15);
    }
}

void lt_sweep(lt_system *s)
{
    lt_update_clusters(s);
    lt_gather(s, 0, s->num_patches);
}
