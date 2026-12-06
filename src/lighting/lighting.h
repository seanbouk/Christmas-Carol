/*
 * Soft bounce-light propagation: fixed point, no floats, no allocation.
 *
 * Builds unchanged for the PC prototype and for the Saturn's slave SH-2.
 *
 * Model: patches receive light, clusters (coarse groups of patches) send it.
 *   direct[p]   - light arriving at patch p straight from the lights. The MASTER writes it,
 *                 every frame or whenever it likes.
 *   indirect[p] - bounced light arriving at patch p. The SLAVE writes it, at its own pace.
 *
 * A sweep is lt_update_clusters() followed by lt_gather() over every patch. Each sweep adds
 * one more bounce, and old values blend in smoothly, so the master can read indirect[] at
 * any time: a half-finished sweep only means some patches are one sweep behind.
 *
 * Formats: light values are Q12 (4096 = 1.0, range 0..~8), weights/albedo/share are Q15.
 * Every product is 16x16 -> 32 bits, which maps straight onto the SH-2's MAC.W.
 */
#ifndef LIGHTING_H
#define LIGHTING_H

#include <stdint.h>

#if defined(LT_BUILD_DLL) && defined(_WIN32)
#define LT_API __declspec(dllexport)
#else
#define LT_API
#endif

#define LT_Q12_ONE 4096

typedef struct lt_system {
    uint16_t num_patches;
    uint16_t num_clusters;

    /* Baked, read-only. */
    const uint32_t *link_start;    /* [num_patches + 1] index of each patch's first link   */
    const uint16_t *link_cluster;  /* [links] cluster a patch gathers from                 */
    const int16_t  *link_weight;   /* [links] Q15 form factor                              */
    const uint16_t *patch_cluster; /* [num_patches] cluster each patch belongs to          */
    const int16_t  *patch_share;   /* [num_patches] Q15 share of its cluster's area        */
    const int16_t  *patch_albedo;  /* [num_patches * 3] Q15 rgb reflectance                */

    /* Live. */
    int16_t *direct;               /* [num_patches * 3] Q12, written by master             */
    int16_t *indirect;             /* [num_patches * 3] Q12, written by slave              */
    int16_t *cluster_out;          /* [num_clusters * 3] Q12 outgoing light, slave scratch */
    int32_t *cluster_acc;          /* [num_clusters * 3] slave scratch                     */
} lt_system;

/* Recompute each cluster's outgoing light from its patches' current direct+indirect. */
LT_API void lt_update_clusters(lt_system *s);

/* Gather bounced light into patches [first, first+count). Splittable across time slices. */
LT_API void lt_gather(lt_system *s, uint16_t first, uint16_t count);

/* One full sweep: one more bounce everywhere. */
LT_API void lt_sweep(lt_system *s);

/* Zero the bounce state (e.g. on a scene cut). */
LT_API void lt_reset(lt_system *s);

#endif
