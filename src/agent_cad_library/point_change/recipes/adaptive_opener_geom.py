"""Shared 2D geometry helpers for adaptive opener recipes."""

from __future__ import annotations

import numpy as np
import trimesh
from scipy.interpolate import PchipInterpolator
from scipy.ndimage import gaussian_filter1d
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

CX = 34.5

# Bed-align translation used by reference adaptive opener exports (transforms.json).
OPENER_PRINT_TRANSLATION = np.array([4.472311973571777, 103.0416030883789, 0.0], dtype=np.float64)


def to_design_frame(mesh: trimesh.Trimesh, params: dict | None = None) -> trimesh.Trimesh:
    params = params or {}
    if params.get("design_frame"):
        return mesh.copy()
    t = np.asarray(params.get("print_translation", OPENER_PRINT_TRANSLATION), dtype=np.float64)
    out = mesh.copy()
    lo = out.bounds[0]
    if lo[0] < 1.0 and lo[1] < 1.0:
        out.apply_translation(-t)
    return out


def to_print_frame(mesh: trimesh.Trimesh, params: dict | None = None, *, bed_align: bool = True) -> trimesh.Trimesh:
    params = params or {}
    t = np.asarray(params.get("print_translation", OPENER_PRINT_TRANSLATION), dtype=np.float64)
    out = mesh.copy()
    lo = out.bounds[0]
    if lo[0] < 15.0 and lo[1] < 0.0:
        out.apply_translation(t)
    if bed_align and not params.get("design_frame"):
        out.apply_translation(-out.bounds[0])
    return out


def rings_stage_mesh(mesh: trimesh.Trimesh) -> bool:
    try:
        return float(mesh.volume) > 12_000.0
    except Exception:
        return False
K = 0.10507942
B_CONST = 23.3483704

CAP_C = np.array([34.5, 1.63228707])
CAP_R = 22.48783567

U = np.array([-K, -1.0])
U /= np.linalg.norm(U)
V = np.array([-U[1], U[0]])
if V[0] > 0:
    V = -V


def arm_center(y: float) -> np.ndarray:
    return np.array([K * y + B_CONST, y], dtype=float)


def smooth(t: np.ndarray | float) -> np.ndarray:
    t = np.clip(np.asarray(t, dtype=float), 0, 1)
    return t * t * t * (10 + t * (-15 + 6 * t))


def mirror_geom(g):
    return affinity.scale(g, xfact=-1, yfact=1, origin=(CX, 0))


def sbox(x0: float, y0: float, x1: float, y1: float):
    from shapely.geometry import box

    return box(x0, y0, x1, y1)


def section_xy(mesh: trimesh.Trimesh, z: float = 3.0) -> Polygon:
    s = mesh.section(plane_origin=[0, 0, z], plane_normal=[0, 0, 1])
    mat = Polygon()
    if s is None:
        return mat
    for e in s.discrete:
        mat = mat.symmetric_difference(Polygon(e[:, :2]).buffer(0))
    return mat


def main_poly(g) -> Polygon:
    if g.geom_type == "Polygon":
        return g
    return max((a for a in g.geoms if a.geom_type == "Polygon"), key=lambda a: a.area)


def path_between(poly: Polygon, a: np.ndarray, b: np.ndarray, prefer=None) -> np.ndarray:
    ring = orient(poly, sign=1).exterior
    length = ring.length
    da = ring.project(Point(a))
    db = ring.project(Point(b))

    def forward(d0: float, d1: float) -> np.ndarray:
        seg = (d1 - d0) % length
        return np.array(
            [ring.interpolate((d0 + t) % length).coords[0] for t in np.linspace(0, seg, max(3, int(seg / 0.15) + 1))]
        )

    p1 = forward(da, db)
    p2 = forward(db, da)[::-1]
    if prefer is None:
        return p1 if LineString(p1).length < LineString(p2).length else p2
    return p1 if prefer(p1) < prefer(p2) else p2


def sample_line(pts: np.ndarray, n: int) -> np.ndarray:
    line = LineString(pts)
    return np.array([line.interpolate(t).coords[0] for t in np.linspace(0, line.length, n)])


def normals(pts: np.ndarray, poly: Polygon) -> np.ndarray:
    d = np.gradient(pts, axis=0)
    d /= np.linalg.norm(d, axis=1)[:, None]
    n = np.c_[-d[:, 1], d[:, 0]]
    mid = len(pts) // 2
    test = pts[mid] + 0.05 * n[mid]
    if not poly.contains(Point(test)):
        n = -n
    return n


def curve_normals(c: np.ndarray, poly: Polygon) -> np.ndarray:
    sm = np.c_[
        gaussian_filter1d(c[:, 0], 3, mode="nearest"),
        gaussian_filter1d(c[:, 1], 3, mode="nearest"),
    ]
    sm[0] = c[0]
    sm[-1] = c[-1]
    return normals(sm, poly)


def cut_point(poly, line, which: str) -> np.ndarray:
    it = poly.intersection(line)
    pts: list[np.ndarray] = []

    def collect(g) -> None:
        if g.is_empty:
            return
        if g.geom_type == "Point":
            pts.append(np.array(g.coords[0]))
        elif hasattr(g, "geoms"):
            for part in g.geoms:
                collect(part)
        elif g.geom_type in ("LineString", "LinearRing"):
            pts.extend([np.array(g.coords[0]), np.array(g.coords[-1])])

    collect(it)
    if not pts:
        raise RuntimeError("no intersection")
    pts_arr = np.array(pts)
    if which == "minx":
        return pts_arr[np.argmin(pts_arr[:, 0])]
    if which == "maxx":
        return pts_arr[np.argmax(pts_arr[:, 0])]
    if which == "miny":
        return pts_arr[np.argmin(pts_arr[:, 1])]
    if which == "maxy":
        return pts_arr[np.argmax(pts_arr[:, 1])]
    raise ValueError(which)


def paths(poly: Polygon) -> tuple[np.ndarray, np.ndarray]:
    b = poly.boundary
    os_pt = cut_point(b, LineString([(0, -3), (20, -3)]), "minx")
    ol = cut_point(b, LineString([(0, -56), (18, -56)]), "minx")
    il = cut_point(b, LineString([(18, -56), (34, -56)]), "maxx")
    ins = cut_point(b, LineString([(30.6, -23), (30.6, -16)]), "miny")
    outer = path_between(poly, os_pt, ol)
    inner = path_between(poly, ins, il)
    return sample_line(outer, 450), sample_line(inner, 400)


def _thick_offsets(y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    ys_k = np.array([-64, -60, -55, -50, -45, -40, -35, -30, -25, -20, -10], dtype=float)
    outer = np.array([0, 0, 0.15, 0.65, 1.2, 1.8, 2.35, 2.65, 2.9, 3.1, 3.1])
    inner = np.array([0, 0, 0.05, 0.20, 0.35, 0.50, 0.65, 0.75, 0.85, 0.90, 0.90])
    return PchipInterpolator(ys_k, outer)(y), PchipInterpolator(ys_k, inner)(y)


def design_thick_2d(mesh: trimesh.Trimesh) -> tuple[trimesh.Trimesh, Polygon, Polygon]:
    """Return (rings_mesh, base_section, thickened_2d_poly) in canonical coordinates."""
    p = section_xy(mesh, 3.0)
    ys = np.linspace(-10, -64, 217)
    out, inn = _thick_offsets(ys)
    centers = np.array([arm_center(y) for y in ys])
    left = centers + V[None, :] * (4 + out[:, None])
    right = centers - V[None, :] * (4 + inn[:, None])
    arm = Polygon(np.vstack([left, right[::-1]])).buffer(0)

    combined = unary_union([p, arm, mirror_geom(arm)])

    r = 8.0
    closed = combined.buffer(r, resolution=48).buffer(-r, resolution=48)
    root_zone = unary_union([sbox(5, -30, 23, -5), sbox(46, -30, 64, -5)])
    root_add = closed.difference(combined).intersection(root_zone)

    r = 3.5
    closed_i = combined.buffer(r, resolution=48).buffer(-r, resolution=48)
    inner_zone = unary_union([sbox(23, -30, 30.5, -17), sbox(38.5, -30, 46, -17)])
    inner_add = closed_i.difference(combined).intersection(inner_zone)

    result = unary_union([combined, root_add, inner_add])

    r = 6.0
    closed_l = result.buffer(r, resolution=48).buffer(-r, resolution=48)
    zones = unary_union(
        [
            sbox(5, -57, 18, -42),
            sbox(18, -57, 27, -42),
            sbox(51, -57, 64, -42),
            sbox(42, -57, 51, -42),
        ]
    )
    result = unary_union([result, closed_l.difference(result).intersection(zones)])

    cap_inner_guard = Point(CAP_C).buffer(19.0, resolution=128)
    split_guard = sbox(31.0, -23.0, 38.0, 40)
    guards = unary_union([cap_inner_guard, split_guard])
    additions = result.difference(p).difference(guards)
    result = unary_union([p, additions])
    result = main_poly(result)
    return mesh, p, Polygon(result.exterior)


def get_thick_profiles(v2: trimesh.Trimesh) -> tuple[np.ndarray, np.ndarray]:
    zs = np.unique(
        np.r_[
            0,
            0.001,
            0.002,
            0.003,
            0.005,
            0.007,
            0.01,
            0.015,
            0.02,
            0.03,
            0.04,
            0.05,
            0.065,
            0.08,
            0.1,
            0.125,
            0.15,
            0.175,
            0.2,
            0.25,
            0.3,
            0.315,
            0.35,
            0.4,
            0.45,
            0.5,
            0.6,
            0.7,
            0.8,
            0.86,
            1.0,
        ]
    )
    rows = []
    for z in zs:
        zz = float(np.clip(z, 0.0002, 5.9998))
        q = section_xy(v2, zz)

        def pts(g):
            gs = [g] if g.geom_type == "LineString" else list(getattr(g, "geoms", []))
            g_line = [a for a in gs if not a.is_empty and a.geom_type == "LineString"][0]
            return np.array(g_line.coords[0]), np.array(g_line.coords[-1])

        cap = q.intersection(LineString([CAP_C + [-26, 0], CAP_C + [-18, 0]]))
        inner = q.intersection(LineString([(30.6, -23), (30.6, -17.5)]))
        arm = q.intersection(LineString([(0, -35), (34.5, -35)]))
        lower = q.intersection(LineString([(0, -56), (34.5, -56)]))
        c0, _ = pts(cap)
        i0, _ = pts(inner)
        a0, a1 = pts(arm)
        l0, l1 = pts(lower)
        rows.append(
            [
                np.linalg.norm(c0 - CAP_C),
                np.linalg.norm(i0 - CAP_C),
                a0[0],
                a1[0],
                l0[0],
                l1[0],
            ]
        )
    a = np.array(rows)
    d = a - a[-1]
    d[:, 0] *= -1
    d[:, 1] *= -1
    d[:, 2:] /= np.sqrt(1 + K * K)
    d[:, [3, 5]] *= -1
    return zs, d


def loft_rings(rings: list[np.ndarray], zs: np.ndarray | list[float]) -> trimesh.Trimesh:
    import shapely
    from scipy.spatial import cKDTree

    rings = [np.asarray(r, dtype=float) for r in rings]
    n = len(rings[0])
    zs_list = list(zs)
    verts = np.vstack([np.c_[r, np.full(n, z)] for r, z in zip(rings, zs_list)])
    faces: list[list[int]] = []
    for j in range(len(rings) - 1):
        for i in range(n):
            a = j * n + i
            b = j * n + (i + 1) % n
            c = (j + 1) * n + (i + 1) % n
            d_idx = (j + 1) * n + i
            faces.extend([[a, b, c], [a, c, d_idx]])
    for end in (0, len(rings) - 1):
        ring = rings[end]
        tree = cKDTree(ring)
        for tri in shapely.constrained_delaunay_triangles(Polygon(ring)).geoms:
            c = np.array(tri.exterior.coords)[:3]
            dist, idx = tree.query(c)
            if dist.max() > 1e-5:
                raise RuntimeError("cap mismatch")
            a_i, b_i, c_i = (int(end * n + k) for k in idx)
            area = (c[1, 0] - c[0, 0]) * (c[2, 1] - c[0, 1]) - (c[1, 1] - c[0, 1]) * (c[2, 0] - c[0, 0])
            if (end == 0 and area > 0) or (end != 0 and area < 0):
                b_i, c_i = c_i, b_i
            faces.append([a_i, b_i, c_i])
    mesh = trimesh.Trimesh(vertices=verts, faces=np.array(faces), process=False)
    trimesh.repair.fix_normals(mesh)
    return mesh


def prism_z(poly: Polygon, z0: float, z1: float):
    from agent_cad_library.point_change.manifold_util import to_manifold

    mesh = trimesh.creation.extrude_polygon(poly, height=z1 - z0)
    mesh.vertices[:, 2] += z0
    return to_manifold(mesh)