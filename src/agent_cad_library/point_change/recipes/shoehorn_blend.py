"""Shoehorn v3c neck blend (ported from build_v3c.py)."""

from __future__ import annotations

import numpy as np
import trimesh
from scipy.ndimage import gaussian_filter
from shapely.geometry import LineString, Polygon

from agent_cad_library.point_change.manifold_util import cube, from_manifold, intersect, to_manifold

# transforms.json original_to_print (canonical -> print).
_T_CANONICAL_TO_PRINT = np.array(
    [
        [0.0, 0.0, -1.0, -0.5810748934745789],
        [0.0, 1.0, 0.0, -15.0],
        [1.0, 0.0, 0.0, 20.0],
        [0.0, 0.0, 0.0, 1.0],
    ],
    dtype=np.float64,
)
_T_PRINT_TO_CANONICAL = np.linalg.inv(_T_CANONICAL_TO_PRINT)


def _xgrid() -> np.ndarray:
    edge = np.array([0, 0.05, 0.1, 0.2, 0.35, 0.5, 0.7, 0.9, 1.1, 1.3, 1.5, 1.75, 2, 2.25, 2.5, 3])
    left = -20 + edge
    mid = np.linspace(-16.5, 16.5, 67)
    return np.unique(np.r_[left, mid, -left])


XS = _xgrid()


def _section_poly(m: trimesh.Trimesh, z: float) -> Polygon:
    s = m.section(plane_origin=[0, 0, z], plane_normal=[0, 0, 1])
    mat = Polygon()
    if s is None:
        return mat
    for e in s.discrete:
        p = Polygon(e[:, [0, 1]]).buffer(0)
        mat = mat.symmetric_difference(p)
    return mat


def _profile(m: trimesh.Trimesh, z: float, xs: np.ndarray = XS) -> np.ndarray:
    poly = _section_poly(m, z)
    lo = np.zeros(len(xs))
    hi = np.zeros(len(xs))
    for i, x in enumerate(xs):
        xx = float(np.clip(x, -19.9999, 19.9999))
        it = poly.intersection(LineString([(xx, 30), (xx, 130)]))
        if it.is_empty:
            raise RuntimeError(f"empty profile z={z} x={x}")
        lo[i] = it.bounds[1]
        hi[i] = it.bounds[3]
    return np.array([lo, hi])


def _smoothstep(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0, 1)
    return t * t * t * (10 + t * (-15 + 6 * t))


def _hermite(p0, m0, p1, m1, t):
    t = t[:, None, None]
    return (2 * t**3 - 3 * t**2 + 1) * p0 + (t**3 - 2 * t**2 + t) * m0 + (-2 * t**3 + 3 * t**2) * p1 + (t**3 - t**2) * m1


def _smax(a, b, k):
    k = np.maximum(k, 1e-8)
    h = np.maximum(k - np.abs(a - b), 0) / k
    return np.maximum(a, b) + h * h * k * 0.25


def _at(arr: np.ndarray, z: float) -> np.ndarray:
    return arr[int(round((-46 - z) / 0.25))]


def _candidate5(
    *,
    B: np.ndarray,
    mesh_a: trimesh.Trimesh,
    z0: float,
    z1: float,
    kmax: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    zs = np.arange(z0, z1 - 0.001, -0.25)
    zs = np.unique(np.r_[zs, z1])[::-1]
    L = z1 - z0
    t = (zs - z0) / L
    gz = np.linspace(-46, -86, len(B))
    b = np.array([_at(B, z) for z in zs])
    c_idx = np.argmin(abs(XS))
    end = _profile(mesh_a, z1)
    de = (_profile(mesh_a, z1) - _profile(mesh_a, z1 - 0.5)) / 0.5

    inset = b.copy()
    inset[:, 0, :] += 1.0
    inset[:, 1, :] -= 1.0
    d0 = inset[0] - b[0]
    d1 = end - b[-1]
    db = (_profile(mesh_a, z1) - _profile(mesh_a, z1 - 0.5)) / 0.5
    d_d1 = de - db
    c_prof = b + _hermite(d0, np.zeros_like(d0), d1, d_d1 * L, t)
    k = (kmax * np.sin(np.pi * t) ** 2)[:, None]
    p_out = np.empty_like(b)
    p_out[:, 1, :] = _smax(b[:, 1, :], c_prof[:, 1, :], k)
    p_out[:, 0, :] = -_smax(-b[:, 0, :], -c_prof[:, 0, :], k)
    return zs, p_out, c_prof


def _candidate7(
    *,
    B: np.ndarray,
    mesh_a: trimesh.Trimesh,
    z0: float,
    z1: float,
    kmax: float,
    smooth_it: bool,
) -> tuple[np.ndarray, np.ndarray]:
    zs, p_out, _c = _candidate5(B=B, mesh_a=mesh_a, z0=z0, z1=z1, kmax=kmax)
    if not smooth_it:
        return zs, p_out

    xu = np.linspace(-20, 20, 161)
    u = np.empty((len(zs), 2, len(xu)))
    for j in range(len(zs)):
        for k in range(2):
            u[j, k] = np.interp(xu, XS, p_out[j, k])

    v = np.empty_like(u)
    b = np.array([_at(B, z) for z in zs])
    for j in range(len(zs)):
        for k in range(2):
            v[j, k] = np.interp(xu, XS, b[j, k])

    off = u - v
    sm = gaussian_filter(off, sigma=(6, 0, 5), mode="nearest")
    fade_t = (zs - z0) / (z1 - z0)
    fade = _smoothstep(fade_t / 0.15) * _smoothstep((1 - fade_t) / 0.15)
    sm = off + (sm - off) * fade[:, None, None]
    u2 = v + sm

    out = np.empty_like(p_out)
    for j in range(len(zs)):
        for k in range(2):
            out[j, k] = np.interp(XS, xu, u2[j, k])
    return zs, out


def _make_loft(zs: np.ndarray, p: np.ndarray, xs: np.ndarray = XS) -> trimesh.Trimesh:
    n = len(xs)
    rings = []
    for z, prof in zip(zs, p):
        lower = np.c_[xs, prof[0], np.full(n, z)]
        upper = np.c_[xs[::-1], prof[1, ::-1], np.full(n, z)]
        rings.append(np.vstack([lower, upper]))
    rings_arr = np.array(rings)
    m_layers, n_ring, _ = rings_arr.shape
    verts = rings_arr.reshape(-1, 3)
    faces: list[list[int]] = []
    for j in range(m_layers - 1):
        for i in range(n_ring):
            a = j * n_ring + i
            b = j * n_ring + (i + 1) % n_ring
            c = (j + 1) * n_ring + (i + 1) % n_ring
            d_idx = (j + 1) * n_ring + i
            faces.extend([[a, b, c], [a, c, d_idx]])
    for j in (0, m_layers - 1):
        base = j * n_ring
        for i in range(n - 1):
            l0 = base + i
            l1 = base + i + 1
            u0 = base + n_ring - 1 - i
            u1 = base + n_ring - 2 - i
            faces.extend([[l0, l1, u1], [l0, u1, u0]])
    mesh = trimesh.Trimesh(vertices=verts, faces=np.array(faces), process=False)
    trimesh.repair.fix_normals(mesh)
    return mesh


def _assemble(
    mesh_print: trimesh.Trimesh,
    mesh_canonical: trimesh.Trimesh,
    zs: np.ndarray,
    p: np.ndarray,
    *,
    z0: float,
    z1: float,
):
    pre = np.array([z0 + 0.5, z0 + 0.25])
    post = np.array([z1 - 0.25, z1 - 0.5])

    def inset(z: float) -> np.ndarray:
        prof = _profile(mesh_canonical, z)
        prof = prof.copy()
        prof[0] += 0.15
        prof[1] -= 0.15
        return prof

    zz = np.r_[pre, zs, post]
    pp = np.concatenate(
        [
            np.array([inset(z) for z in pre]),
            p,
            np.array([inset(z) for z in post]),
        ]
    )
    loft = _make_loft(zz, pp)
    loft.apply_transform(_T_CANONICAL_TO_PRINT)

    def clip(z0c: float, z1c: float):
        return cube((-30, -10, z0c), (30, 150, z1c)).transform(_T_CANONICAL_TO_PRINT[:3, :])

    base = to_manifold(mesh_print)
    upper = intersect(base, clip(z0, 100))
    lower = intersect(base, clip(-200, z1))
    return upper + to_manifold(loft) + lower


def _build_baseline_profiles(mesh_canonical: trimesh.Trimesh) -> np.ndarray:
    """v2 neck profiles on gz grid; approximate from v3b upper blade when v2 mesh is unavailable."""
    gz = np.linspace(-46, -86, 161)
    blade_z = -46.0
    p_blade = _profile(mesh_canonical, blade_z)
    rows = []
    for z in gz:
        if z >= blade_z - 0.01:
            rows.append(_profile(mesh_canonical, z))
        else:
            alpha = (blade_z - z) / (blade_z - (-86.0))
            alpha = float(np.clip(alpha, 0, 1))
            pz = _profile(mesh_canonical, z)
            rows.append(p_blade * (1 - alpha) + pz * alpha)
    return np.array(rows)


def blend_shoehorn_neck(mesh: trimesh.Trimesh, params: dict) -> trimesh.Trimesh:
    z0 = float(params.get("z0", params.get("z_min", -49.0)))
    z1 = float(params.get("z1", params.get("z_max", -84.5)))
    kmax = float(params.get("envelope_kmax", params.get("kmax", 4.0)))
    smooth_it = bool(params.get("smooth_it", True))

    mesh_print = mesh.copy()
    work = mesh_print.copy()
    work.apply_transform(_T_PRINT_TO_CANONICAL)

    if params.get("baseline_profiles") is not None:
        b_profiles = np.asarray(params["baseline_profiles"], dtype=np.float64)
    elif params.get("baseline_mesh") is not None:
        baseline = params["baseline_mesh"].copy()
        baseline.apply_transform(_T_PRINT_TO_CANONICAL)
        gz = np.linspace(-46, -86, 161)
        b_profiles = np.array([_profile(baseline, z) for z in gz])
    else:
        b_profiles = _build_baseline_profiles(work)

    zs, p_out = _candidate7(B=b_profiles, mesh_a=work, z0=z0, z1=z1, kmax=kmax, smooth_it=smooth_it)
    res = _assemble(mesh_print, work, zs, p_out, z0=z0, z1=z1)
    parts = sorted(from_manifold(res).split(only_watertight=False), key=lambda c: abs(c.volume), reverse=True)
    out = parts[0]
    for c in parts[1:]:
        if abs(c.volume) > 1.0:
            raise RuntimeError("Unexpected extra body in shoehorn blend")
    if params.get("align_bed", True):
        out.apply_translation(-out.bounds[0])
    return out