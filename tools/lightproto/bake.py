"""Offline bake for the lighting prototype.

The lighting model has two levels:
  * patches  - the receivers. Small quads (~PATCH m); their corners are the visual vertices.
  * clusters - the senders. Coarse groups of patches (~CLUSTER m) on the same face.

Each patch gathers bounced light from at most MAX_LINKS clusters with precomputed weights
(form factors). Gathering from coarse clusters keeps the link count small without throwing
away most of the hemisphere, which a fine patch-to-patch top-K would do.

Output: data/room_light.npz (geometry, links, fixed-point weights).
"""
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from scene import build_scene, albedo  # noqa: E402
from raycast import Quads, first_hit  # noqa: E402

import json

SPLIT_FILE = os.environ.get("LP_SPLIT") or os.path.join(os.path.dirname(__file__), "split.json")   # LP_SPLIT: test variants
with open(SPLIT_FILE) as _f:
    SPLIT = json.load(_f)
PATCH = float(SPLIT.get("patch", 0.4))
CLUSTER = float(SPLIT.get("cluster", 1.2))


def patch_size(face):
    """Quad/patch size for a face: per-material override from split.json, else the default."""
    return float(SPLIT.get("materials", {}).get(face["mat"], PATCH))
RAYS = 1024
MAX_LINKS = 48
SEED = 1

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.environ.get("LP_NPZ") or os.path.join(ROOT, "data", "room_light.npz")


def grid(lo, hi, size):
    return max(1, int(math.ceil((hi - lo) / size - 1e-6)))


def build_model(faces):
    P = dict(face=[], iu=[], iv=[], centre=[], area=[], cluster=[], corners=[])
    face_info = []
    nverts = 0
    nclusters = 0
    cluster_face = []
    for fi, f in enumerate(faces):
        lu, lv = f["lo"]
        hu, hv = f["hi"]
        ps = patch_size(f)
        cs = max(CLUSTER, ps)
        nu, nv = grid(lu, hu, ps), grid(lv, hv, ps)
        cu, cv = grid(lu, hu, cs), grid(lv, hv, cs)
        du, dv = (hu - lu) / nu, (hv - lv) / nv
        info = dict(nu=nu, nv=nv, du=du, dv=dv, cu=cu, cv=cv,
                    patch_base=len(P["face"]), vert_base=nverts, cluster_base=nclusters)
        for iv in range(nv):
            for iu in range(nu):
                c = np.zeros(3)
                c[f["axis"]] = f["coord"]
                c[f["ua"]] = lu + (iu + 0.5) * du
                c[f["va"]] = lv + (iv + 0.5) * dv
                ku = min(cu - 1, int((iu + 0.5) * du / ((hu - lu) / cu)))
                kv = min(cv - 1, int((iv + 0.5) * dv / ((hv - lv) / cv)))
                v00 = nverts + iv * (nu + 1) + iu
                P["face"].append(fi)
                P["iu"].append(iu)
                P["iv"].append(iv)
                P["centre"].append(c)
                P["area"].append(du * dv)
                P["cluster"].append(nclusters + kv * cu + ku)
                P["corners"].append((v00, v00 + 1, v00 + nu + 1, v00 + nu + 2))
        nverts += (nu + 1) * (nv + 1)
        nclusters += cu * cv
        cluster_face += [fi] * (cu * cv)
        face_info.append(info)
    P = {k: np.array(v) for k, v in P.items()}
    return P, face_info, nverts, nclusters, np.array(cluster_face)


def vertex_positions(faces, face_info, nverts):
    pos = np.zeros((nverts, 3))
    nrm = np.zeros((nverts, 3))
    probe = np.zeros((nverts, 3))  # nudged in from edges, for visibility tests
    for f, info in zip(faces, face_info):
        lu, lv = f["lo"]
        hu, hv = f["hi"]
        n = np.zeros(3)
        n[f["axis"]] = f["sign"]
        for iv in range(info["nv"] + 1):
            for iu in range(info["nu"] + 1):
                k = info["vert_base"] + iv * (info["nu"] + 1) + iu
                u = lu + iu * info["du"]
                v = lv + iv * info["dv"]
                p = np.zeros(3)
                p[f["axis"]] = f["coord"]
                p[f["ua"]], p[f["va"]] = u, v
                pos[k], nrm[k] = p, n
                inset = min(0.03, 0.25 * (hu - lu), 0.25 * (hv - lv))
                q = p.copy()
                q[f["ua"]] = np.clip(u, lu + inset, hu - inset)
                q[f["va"]] = np.clip(v, lv + inset, hv - inset)
                probe[k] = q + n * 0.003
    return pos, nrm, probe


def cluster_of_hit(faces, face_info, quad, point):
    """Cluster index for each hit point."""
    out = np.empty(len(quad), dtype=np.int64)
    for fi in np.unique(quad):
        m = quad == fi
        f, info = faces[fi], face_info[fi]
        lu, lv = f["lo"]
        hu, hv = f["hi"]
        pu = point[m, f["ua"]]
        pv = point[m, f["va"]]
        ku = np.clip(((pu - lu) / (hu - lu) * info["cu"]).astype(int), 0, info["cu"] - 1)
        kv = np.clip(((pv - lv) / (hv - lv) * info["cv"]).astype(int), 0, info["cv"] - 1)
        out[m] = info["cluster_base"] + kv * info["cu"] + ku
    return out


def bake(scene_kwargs=None, out=OUT, quiet=False):
    t0 = time.time()
    rng = np.random.default_rng(SEED)
    faces = build_scene(**(scene_kwargs or {}))
    quads = Quads(faces)
    P, face_info, nverts, nclusters, cluster_face = build_model(faces)
    npatch = len(P["face"])
    print(f"faces {len(faces)}  patches {npatch}  clusters {nclusters}  vertices {nverts}")

    # Patch albedo: average of the texture over a 4x4 grid of samples.
    alb = np.zeros((npatch, 3))
    s = (np.arange(4) + 0.5) / 4 - 0.5
    for p in range(npatch):
        f, info = faces[P["face"][p]], face_info[P["face"][p]]
        pts = np.repeat(P["centre"][p][None], 16, axis=0)
        uu, vv = np.meshgrid(s * info["du"], s * info["dv"])
        pts[:, f["ua"]] += uu.ravel()
        pts[:, f["va"]] += vv.ravel()
        alb[p] = albedo(f["mat"], pts).mean(axis=0)

    # Form factors patch -> cluster by cosine-weighted Monte Carlo.
    F = np.zeros((npatch, nclusters))
    chunk = max(1, 120000 // RAYS)
    for start in range(0, npatch, chunk):
        ps = np.arange(start, min(npatch, start + chunk))
        pid = np.repeat(ps, RAYS)
        n = len(pid)
        fa = np.array([faces[i]["axis"] for i in P["face"][pid]])
        fs = np.array([faces[i]["sign"] for i in P["face"][pid]])
        fu = np.array([faces[i]["ua"] for i in P["face"][pid]])
        fv = np.array([faces[i]["va"] for i in P["face"][pid]])
        du = np.array([face_info[i]["du"] for i in P["face"][pid]])
        dv = np.array([face_info[i]["dv"] for i in P["face"][pid]])
        o = P["centre"][pid].copy()
        r = np.arange(n)
        o[r, fu] += (rng.random(n) - 0.5) * du
        o[r, fv] += (rng.random(n) - 0.5) * dv
        o[r, fa] += fs * 1e-4
        r1, r2 = rng.random(n), rng.random(n)
        phi = 2 * np.pi * r1
        sin_t, cos_t = np.sqrt(r2), np.sqrt(1 - r2)
        d = np.zeros((n, 3))
        d[r, fa] = fs * cos_t
        d[r, fu] = sin_t * np.cos(phi)
        d[r, fv] = sin_t * np.sin(phi)
        t, q, front = first_hit(o, d, quads)
        ok = front
        cl = cluster_of_hit(faces, face_info, q[ok], o[ok] + d[ok] * t[ok, None])
        np.add.at(F, (pid[ok], cl), 1.0)
        print(f"  rays {start + len(ps)}/{npatch}", end="\r")
    F /= RAYS
    print()

    # Keep the strongest links per patch, then rescale to keep the total.
    starts = [0]
    link_c, link_w = [], []
    captured = []
    for p in range(npatch):
        row = F[p]
        total = row.sum()
        top = np.argsort(row)[::-1][:MAX_LINKS]
        top = top[row[top] > 0]
        kept = row[top].sum()
        captured.append(kept / total if total > 0 else 1.0)
        w = row[top] * (total / kept) if kept > 0 else row[top]
        link_c += list(top)
        link_w += list(w)
        starts.append(len(link_c))
    captured = np.array(captured)

    # Patch share of its cluster's area (for averaging outgoing light into clusters).
    carea = np.zeros(nclusters)
    np.add.at(carea, P["cluster"], P["area"])
    share = P["area"] / carea[P["cluster"]]

    def q15(x):
        return np.clip(np.round(np.asarray(x) * 32768), 0, 32767).astype(np.int16)

    vpos, vnrm, vprobe = vertex_positions(faces, face_info, nverts)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    np.savez_compressed(
        out,
        link_start=np.array(starts, dtype=np.uint32),
        link_cluster=np.array(link_c, dtype=np.uint16),
        link_weight=q15(link_w),
        link_weight_f=np.array(link_w),
        patch_cluster=P["cluster"].astype(np.uint16),
        patch_share=q15(share),
        patch_albedo=q15(alb),
        patch_albedo_f=alb,
        patch_corners=P["corners"].astype(np.int32),
        patch_face=P["face"].astype(np.int32),
        patch_iu=P["iu"].astype(np.int32),
        patch_iv=P["iv"].astype(np.int32),
        vert_pos=vpos, vert_nrm=vnrm, vert_probe=vprobe,
        face_info=np.array([[i["nu"], i["nv"], i["patch_base"], i["vert_base"]] for i in face_info]),
        nclusters=nclusters,
    )
    nl = len(link_c)
    print(f"links {nl}  (avg {nl / npatch:.1f}/patch)  hemisphere captured by kept links: "
          f"mean {captured.mean() * 100:.1f}%  worst {captured.min() * 100:.1f}%")
    print(f"mean form-factor sum {F.sum(1).mean():.3f} (1.0 = closed, less = lost to back faces)")
    mem = nl * 4 + (npatch + 1) * 4 + npatch * (2 + 2 + 6 + 6 + 6) + nclusters * 6
    print(f"runtime data ~{mem / 1024:.1f} KiB   bake {time.time() - t0:.1f}s -> {out}")


if __name__ == "__main__":
    bake()
