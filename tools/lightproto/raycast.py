"""Vectorised ray casting against axis-aligned quads (offline tools only)."""
import numpy as np


class Quads:
    def __init__(self, faces):
        self.n = len(faces)
        self.axis = np.array([f["axis"] for f in faces])
        self.coord = np.array([f["coord"] for f in faces])
        self.sign = np.array([f["sign"] for f in faces])
        self.ua = np.array([f["ua"] for f in faces])
        self.va = np.array([f["va"] for f in faces])
        self.lo = np.array([f["lo"] for f in faces])
        self.hi = np.array([f["hi"] for f in faces])


def first_hit(o, d, q, tmax=None, eps=1e-5):
    """Nearest quad hit for each ray. Returns (t, quad index or -1, front-facing flag)."""
    n = len(o)
    best_t = np.full(n, np.inf)
    best_q = np.full(n, -1)
    lim = np.full(n, np.inf) if tmax is None else np.asarray(tmax, dtype=float)
    for k in range(q.n):
        a = q.axis[k]
        da = d[:, a]
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (q.coord[k] - o[:, a]) / da
        m = (t > eps) & (t < best_t) & (t < lim)
        idx = np.nonzero(m)[0]
        if idx.size == 0:
            continue
        tt = t[idx]
        pu = o[idx, q.ua[k]] + tt * d[idx, q.ua[k]]
        pv = o[idx, q.va[k]] + tt * d[idx, q.va[k]]
        inside = (pu >= q.lo[k, 0]) & (pu <= q.hi[k, 0]) & (pv >= q.lo[k, 1]) & (pv <= q.hi[k, 1])
        idx = idx[inside]
        best_t[idx] = t[idx]
        best_q[idx] = k
    hit = best_q >= 0
    front = np.zeros(n, dtype=bool)
    hq = best_q[hit]
    front[hit] = q.sign[hq] * d[np.nonzero(hit)[0], q.axis[hq]] < 0
    return best_t, best_q, front


def occluded(o, d, dist, q):
    """True where something blocks the segment o -> o + d*dist."""
    _, k, _ = first_hit(o, d, q, tmax=dist)
    return k >= 0
