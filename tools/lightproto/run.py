"""Lighting prototype: runs the fixed-point C core on baked data and renders VDP1-style frames.

  * Direct light is computed per visual vertex every frame (the master CPU's job on the Saturn),
    with ray-cast visibility. Here that stands in for the precomputed visibility grid.
  * Bounce light comes from src/lighting/lighting.c (the slave CPU's job), at a slower rate.
  * The output mimics VDP1 gouraud: half-bright 5-bit texels plus a per-vertex offset (16 = neutral).

Writes PNGs/GIFs to out/.
"""
import ctypes as C
import math
import os
import subprocess
import sys
import time

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(__file__))
from scene import build_scene, albedo  # noqa: E402
from raycast import Quads, first_hit, occluded  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUTDIR = os.path.join(ROOT, "out")
DLL = os.path.join(ROOT, "build", "lighting.dll")
SRC = os.path.join(ROOT, "src", "lighting", "lighting.c")

W, H = 320, 224          # Saturn resolution
SCALE = 2                # upscale for viewing
AMBIENT = np.array([0.025, 0.03, 0.045])   # faint night-blue so nothing is pure black
SLAVE_FRAMES_PER_SWEEP = 2                 # assumed slave speed for the animations

CANDLE = np.array([1.00, 0.62, 0.30])
FIRE = np.array([1.00, 0.48, 0.16])
GHOST = np.array([0.55, 0.85, 1.00])


# ----------------------------------------------------------------- C core

class LtSystem(C.Structure):
    _fields_ = [
        ("num_patches", C.c_uint16), ("num_clusters", C.c_uint16),
        ("link_start", C.POINTER(C.c_uint32)), ("link_cluster", C.POINTER(C.c_uint16)),
        ("link_weight", C.POINTER(C.c_int16)), ("patch_cluster", C.POINTER(C.c_uint16)),
        ("patch_share", C.POINTER(C.c_int16)), ("patch_albedo", C.POINTER(C.c_int16)),
        ("direct", C.POINTER(C.c_int16)), ("indirect", C.POINTER(C.c_int16)),
        ("cluster_out", C.POINTER(C.c_int16)), ("cluster_acc", C.POINTER(C.c_int32)),
    ]


def build_dll():
    if not os.path.exists(DLL) or os.path.getmtime(DLL) < os.path.getmtime(SRC):
        os.makedirs(os.path.dirname(DLL), exist_ok=True)
        subprocess.check_call(["gcc", "-O2", "-shared", "-DLT_BUILD_DLL", SRC, "-o", DLL])
    lib = C.CDLL(DLL)
    for name in ("lt_update_clusters", "lt_sweep", "lt_reset"):
        getattr(lib, name).argtypes = [C.POINTER(LtSystem)]
    lib.lt_gather.argtypes = [C.POINTER(LtSystem), C.c_uint16, C.c_uint16]
    return lib


class Lighting:
    def __init__(self, data, lib):
        self.lib = lib
        np_ = len(data["patch_cluster"])
        nc = int(data["nclusters"])
        keep = dict(
            link_start=np.ascontiguousarray(data["link_start"]),
            link_cluster=np.ascontiguousarray(data["link_cluster"]),
            link_weight=np.ascontiguousarray(data["link_weight"]),
            patch_cluster=np.ascontiguousarray(data["patch_cluster"]),
            patch_share=np.ascontiguousarray(data["patch_share"]),
            patch_albedo=np.ascontiguousarray(data["patch_albedo"].reshape(-1)),
        )
        self.direct = np.zeros(np_ * 3, np.int16)
        self.indirect = np.zeros(np_ * 3, np.int16)
        self.cluster_out = np.zeros(nc * 3, np.int16)
        self.cluster_acc = np.zeros(nc * 3, np.int32)
        self._keep = keep

        def ptr(a, t):
            return a.ctypes.data_as(C.POINTER(t))

        self.sys = LtSystem(
            np_, nc,
            ptr(keep["link_start"], C.c_uint32), ptr(keep["link_cluster"], C.c_uint16),
            ptr(keep["link_weight"], C.c_int16), ptr(keep["patch_cluster"], C.c_uint16),
            ptr(keep["patch_share"], C.c_int16), ptr(keep["patch_albedo"], C.c_int16),
            ptr(self.direct, C.c_int16), ptr(self.indirect, C.c_int16),
            ptr(self.cluster_out, C.c_int16), ptr(self.cluster_acc, C.c_int32),
        )

    def set_direct(self, d_float):  # (P,3) float light -> Q12, written in place
        self.direct[:] = np.clip(np.round(d_float.reshape(-1) * 4096), 0, 32767).astype(np.int16)

    def sweep(self, n=1):
        for _ in range(n):
            self.lib.lt_sweep(C.byref(self.sys))

    def reset(self):
        self.lib.lt_reset(C.byref(self.sys))

    def indirect_f(self):
        return self.indirect.reshape(-1, 3).astype(np.float64) / 4096


# ----------------------------------------------------------------- scene + direct light

class World:
    def __init__(self, npz=None, scene_kwargs=None):
        self.faces = build_scene(**(scene_kwargs or {}))
        self.quads = Quads(self.faces)
        self.data = np.load(npz or os.environ.get("LP_NPZ") or os.path.join(ROOT, "data", "room_light.npz"))
        d = self.data
        self.vpos, self.vnrm, self.vprobe = d["vert_pos"], d["vert_nrm"], d["vert_probe"]
        self.corners = d["patch_corners"]
        nv, npch = len(self.vpos), len(self.corners)
        # vertex <- patch averaging (same face only, by construction of the vertex grids)
        A = np.zeros((nv, npch))
        for k in range(4):
            A[self.corners[:, k], np.arange(npch)] += 1
        self.v_from_p = A / np.maximum(A.sum(1, keepdims=True), 1)
        sp = np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]]) / math.sqrt(3)
        self.light_samples = sp

    def direct_vertices(self, lights):
        """Light arriving at each vertex: cosine, soft falloff, visibility over the light's size."""
        out = np.zeros((len(self.vpos), 3))
        o, n = self.vprobe, self.vnrm
        for L in lights:
            vis = np.zeros(len(o))
            for s in self.light_samples:
                lp = L["pos"] + s * L["radius"] * 0.8
                v = lp - o
                dist = np.linalg.norm(v, axis=1)
                d = v / dist[:, None]
                vis += ~occluded(o, d, dist - 1e-3, self.quads)
            vis /= len(self.light_samples)
            v = L["pos"] - o
            dist2 = (v * v).sum(1)
            cos = np.clip((v * n).sum(1) / np.sqrt(dist2), 0, 1)
            e = L["intensity"] * cos * vis / (dist2 + L["radius"] ** 2)
            out += e[:, None] * L["colour"][None]
        return out

    def patch_from_vertices(self, v):
        return v[self.corners].mean(axis=1)


# ----------------------------------------------------------------- VDP1-style rendering

TEX_K = 22.0   # texel5 = albedo * TEX_K. Brightest material (ceiling, 0.72) -> ~16 so it can still reach black.


def light_scale(L):
    """Light -> brightness multiplier, soft-clipped: 0 = black, 1 = texture as painted, ~1.9 max."""
    return 31.0 * L / (L + 0.94) / 16.0


class Camera:
    def __init__(self, world, pos, target, hfov=78):
        self.pos = np.array(pos, float)
        fwd = np.array(target, float) - self.pos
        fwd /= np.linalg.norm(fwd)
        right = np.cross(fwd, [0, 1, 0])
        right /= np.linalg.norm(right)
        up = np.cross(right, fwd)
        self.basis = (fwd, right, up)
        th = math.tan(math.radians(hfov) / 2)
        tv = th * H / W
        self.th, self.tv = th, tv
        xs = ((np.arange(W) + 0.5) / W * 2 - 1) * th
        ys = (1 - (np.arange(H) + 0.5) / H * 2) * tv
        X, Y = np.meshgrid(xs, ys)
        d = fwd[None] + X.reshape(-1, 1) * right[None] + Y.reshape(-1, 1) * up[None]
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        o = np.repeat(self.pos[None], len(d), axis=0)
        t, q, _ = first_hit(o, d, world.quads)
        self.depth = t.reshape(H, W)
        hitp = o + d * t[:, None]
        info = world.data["face_info"]
        vidx = np.zeros((len(d), 4), np.int64)
        wts = np.zeros((len(d), 4))
        tex = np.zeros((len(d), 3))
        for fi in np.unique(q[q >= 0]):
            m = q == fi
            f = world.faces[fi]
            nu, nv_, _, vbase = info[fi]
            lu, lv = f["lo"]
            hu, hv = f["hi"]
            fu = (hitp[m, f["ua"]] - lu) / (hu - lu) * nu
            fv = (hitp[m, f["va"]] - lv) / (hv - lv) * nv_
            iu = np.clip(np.floor(fu), 0, nu - 1).astype(int)
            iv = np.clip(np.floor(fv), 0, nv_ - 1).astype(int)
            a, b = np.clip(fu - iu, 0, 1), np.clip(fv - iv, 0, 1)
            v00 = vbase + iv * (nu + 1) + iu
            vidx[m] = np.stack([v00, v00 + 1, v00 + nu + 1, v00 + nu + 2], 1)
            wts[m] = np.stack([(1 - a) * (1 - b), a * (1 - b), (1 - a) * b, a * b], 1)
            tex[m] = albedo(f["mat"], hitp[m])
        self.vidx, self.wts = vidx, wts
        self.tex_half = np.round(tex * 16)                    # naive: half-bright textures
        self.tex_full = np.clip(np.round(tex * TEX_K), 0, 31)  # full-range textures
        # mean texel per vertex (what the CPU knows per polygon/material)
        self.vert_mean = world.v_from_p @ np.clip(world.data["patch_albedo_f"] * TEX_K, 0, 31)

    def project(self, p):
        fwd, right, up = self.basis
        v = np.asarray(p) - self.pos
        z = v @ fwd
        if z <= 0.05:
            return None
        x = (v @ right) / z / self.th
        y = (v @ up) / z / self.tv
        return ((x + 1) / 2 * W, (1 - y) / 2 * H, np.linalg.norm(v))

    def render(self, L_vert, mode="vdp1"):
        """mode: 'vdp1' = mean-aware additive gouraud (the plan), 'naive' = half-bright textures
        with offset = 16*light, 'multiply' = what a multiplying rasteriser would show."""
        s = light_scale(L_vert)

        def interp(v):
            return (v[self.vidx] * self.wts[..., None]).sum(1)

        if mode == "naive":
            g = np.clip(np.round(16 * s), 0, 31)              # 5-bit per vertex
            px = self.tex_half + np.round(interp(g)) - 16
        elif mode == "vdp1":
            g = np.clip(np.round(16 + self.vert_mean * (s - 1)), 0, 31)
            px = self.tex_full + np.round(interp(g)) - 16
        else:
            px = np.round(self.tex_full * interp(s))
        px = np.clip(px, 0, 31).astype(np.uint8)
        rgb = (px << 3) | (px >> 2)
        return rgb.reshape(H, W, 3)


def draw_lights(img, cam, lights):
    """Little stand-in sprites so you can see where the lights are."""
    im = Image.fromarray(img)
    dr = ImageDraw.Draw(im, "RGBA")
    for L in lights:
        pr = cam.project(L["pos"])
        if pr is None:
            continue
        x, y, dist = pr
        xi, yi = int(x), int(y)
        if not (0 <= xi < W and 0 <= yi < H) or cam.depth[yi, xi] < dist - 0.05:
            continue
        s = max(1.0, 3.0 / dist)
        if L["kind"] == "candle":
            dr.ellipse([x - 1.2 * s, y - 3 * s, x + 1.2 * s, y + 1 * s], fill=(255, 220, 140, 255))
            dr.rectangle([x - 1.0 * s, y + 1 * s, x + 1.0 * s, y + 5 * s], fill=(230, 225, 205, 255))
        elif L["kind"] == "fire":
            for k in range(5):
                ox = (k - 2) * 4 * s
                h = (6 + 4 * ((k * 7) % 3)) * s
                dr.polygon([(x + ox - 3 * s, y + 4 * s), (x + ox + 3 * s, y + 4 * s), (x + ox, y + 4 * s - h)],
                           fill=(255, 150 + 20 * k, 50, 230))
        elif L["kind"] == "ghost":
            r = 14 * s
            dr.ellipse([x - r, y - 1.6 * r, x + r, y + 1.6 * r], fill=(170, 230, 255, 90))
            dr.ellipse([x - r * 0.55, y - 1.3 * r, x + r * 0.55, y - 0.2 * r], fill=(210, 245, 255, 120))
    return np.array(im)


def up(img, label=None):
    im = Image.fromarray(img).resize((W * SCALE, H * SCALE), Image.NEAREST)
    if label:
        dr = ImageDraw.Draw(im)
        dr.rectangle([0, 0, 8 + 6 * len(label), 16], fill=(0, 0, 0))
        dr.text((4, 3), label, fill=(255, 255, 255))
    return im


def grid_image(tiles, cols):
    rows = (len(tiles) + cols - 1) // cols
    tw, th = tiles[0].size
    out = Image.new("RGB", (tw * cols, th * rows))
    for i, t in enumerate(tiles):
        out.paste(t, ((i % cols) * tw, (i // cols) * th))
    return out


# ----------------------------------------------------------------- scenarios

def candle(pos, k=1.0):
    return dict(kind="candle", pos=np.array(pos, float), colour=CANDLE, intensity=1.7 * k, radius=0.06)


def fire(t, alive=1.0):
    rng = np.random.default_rng(int(t * 1000) + 7)
    jit = np.array([0.12 * math.sin(t * 7.1) + 0.05 * rng.standard_normal(),
                    0.06 * math.sin(t * 11.3) + 0.03 * rng.standard_normal(),
                    0.03 * rng.standard_normal()])
    flick = 0.85 + 0.12 * math.sin(t * 13.7) + 0.08 * rng.standard_normal()
    return dict(kind="fire", pos=np.array([2.5, 0.28, 0.22]) + jit, colour=FIRE,
                intensity=3.2 * flick * alive, radius=0.18)


def ghost(t):
    return dict(kind="ghost", pos=np.array([2.6, 1.35 + 0.15 * math.sin(t * 2.2), 2.3]),
                colour=GHOST, intensity=1.4, radius=0.35)


def frame_g(world, lt, lights):
    dv = world.direct_vertices(lights)
    lt.set_direct(world.patch_from_vertices(dv))
    return dv


def display(world, lt, dv, bounce=True):
    L = dv + AMBIENT[None]
    if bounce:
        L = L + world.v_from_p @ lt.indirect_f()
    return L


def main():
    os.makedirs(OUTDIR, exist_ok=True)
    lib = build_dll()
    world = World()
    lt = Lighting(world.data, lib)
    cam = Camera(world, (2.5, 1.6, 4.25), (2.5, 0.85, 0.0))
    print(f"patches {lt.sys.num_patches}  clusters {lt.sys.num_clusters}  links {len(world.data['link_cluster'])}")

    # PC timing of the C core, and a rough SH-2 estimate
    t0 = time.perf_counter()
    for _ in range(200):
        lt.sweep()
    pc_ms = (time.perf_counter() - t0) / 200 * 1000
    nl = len(world.data["link_cluster"])
    cycles = nl * 14 + lt.sys.num_patches * 60 + lt.sys.num_clusters * 20
    print(f"sweep on this PC: {pc_ms:.3f} ms;  SH-2 guess (~14 cycles/link incl. 3 MACs + loads): "
          f"{cycles / 1e6:.2f}M cycles = {28.6e6 / cycles:.1f} sweeps/s on the slave")
    lt.reset()

    def shot(dv, label, mode="vdp1", bounce=True, lights=None):
        return up(draw_lights(cam.render(display(world, lt, dv, bounce=bounce), mode), cam, lights), label)

    # 1. Convergence: a candle by the table, bounce added one sweep at a time.
    lt.reset()
    lights = [candle((3.05, 1.05, 2.55))]
    dv = frame_g(world, lt, lights)
    tiles = [shot(dv, "direct only", bounce=False, lights=lights)]
    done = 0
    for n in (1, 2, 8):
        lt.sweep(n - done)
        done = n
        tiles.append(shot(dv, f"+ bounce, {n} sweep(s)", lights=lights))
    tiles.append(shot(dv, "8 sweeps, NAIVE additive", "naive", lights=lights))
    tiles.append(shot(dv, "8 sweeps, true multiply (reference)", "multiply", lights=lights))
    grid_image(tiles, 3).save(os.path.join(OUTDIR, "candle_convergence.png"))

    # 2. Fire: gouraud schemes side by side, converged.
    lt.reset()
    lights = [fire(0.0)]
    dv = frame_g(world, lt, lights)
    lt.sweep(8)
    tiles = [shot(dv, "fire: direct only", bounce=False, lights=lights),
             shot(dv, "fire: + bounce (mean-aware VDP1 add)", lights=lights),
             shot(dv, "fire: naive additive", "naive", lights=lights),
             shot(dv, "fire: true multiply (reference)", "multiply", lights=lights)]
    grid_image(tiles, 2).save(os.path.join(OUTDIR, "fire_compare.png"))

    # 3. Animations: the slave sweeps once every SLAVE_FRAMES_PER_SWEEP frames.
    def animate(name, light_fn, frames, label):
        lt.reset()
        imgs = []
        for i in range(frames):
            t = i / 20.0
            lights = light_fn(t)
            dv = frame_g(world, lt, lights)
            if i % SLAVE_FRAMES_PER_SWEEP == 0:
                lt.sweep()
            imgs.append(up(draw_lights(cam.render(display(world, lt, dv)), cam, lights), label))
            print(f"  {name} {i + 1}/{frames}", end="\r")
        print()
        imgs[0].save(os.path.join(OUTDIR, name), save_all=True, append_images=imgs[1:], duration=50, loop=0)

    def walk(t):
        a = t * 0.9
        return [candle((2.5 + 1.55 * math.cos(a), 1.05 + 0.05 * math.sin(t * 9), 2.3 + 1.35 * math.sin(a)))]

    animate("candle_walk.gif", walk, 140, f"candle: 1 bounce sweep / {SLAVE_FRAMES_PER_SWEEP} frames")
    animate("fire.gif", lambda t: [fire(t)], 80, "fire: moving, flickering light")
    animate("ghost.gif", lambda t: [ghost(t)], 80, "ghost: fire out")
    print("wrote", OUTDIR)


if __name__ == "__main__":
    main()
