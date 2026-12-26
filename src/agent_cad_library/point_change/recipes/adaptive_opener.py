"""Adaptive opener ring recipe (thick/loop live in sibling modules)."""

from __future__ import annotations

import numpy as np
import trimesh
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold

CX = 34.5
K = 0.10507942
B = 23.3483704


def _section_xy(polyline: LineString, mesh: trimesh.Trimesh, z: float) -> float:
    s = mesh.section(plane_origin=[0, 0, z], plane_normal=[0, 0, 1])
    if s is None:
        return 0.0
    mat = Polygon()
    for e in s.discrete:
        mat = mat.symmetric_difference(Polygon(e[:, :2]).buffer(0))
    return mat.intersection(polyline).bounds[0]


def edge_profile(mesh: trimesh.Trimesh) -> tuple[np.ndarray, np.ndarray]:
    zs = np.unique(
        np.r_[0, 0.005, 0.01, 0.02, 0.035, 0.05, 0.075, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.86, 1.0]
    )
    line = LineString([(0, -40), (34.5, -40)])
    base = _section_xy(line, mesh, 3.0)
    insets = []
    for z in zs:
        zz = max(float(z), 0.0005)
        x = _section_xy(line, mesh, zz)
        insets.append(max(0, (x - base) / np.sqrt(1 + K * K)))
    insets = np.array(insets)
    insets[-2:] = 0
    return zs, insets


def ring_design(*, inner_w: float = 24.0, inner_l: float = 28.0, wall: float = 5.5) -> dict:
    from shapely import affinity

    u = np.array([-K, -1.0])
    u /= np.linalg.norm(u)
    v = np.array([-u[1], u[0]])
    if v[0] > 0:
        v = -v
    o = np.array([K * -48.0 + B, -48.0], dtype=float)
    angle = np.radians(4)
    ru = np.cos(angle) * u + np.sin(angle) * v
    rv = np.array([-ru[1], ru[0]])
    if rv @ v < 0:
        rv = -rv
    outer_l = inner_l / 2 + wall
    outer_w = inner_w / 2 + wall
    root = o + 15.0 * u
    center = root + ru * (outer_l + 1.5)

    def ellipse(a: float, b_: float) -> Polygon:
        th = np.linspace(0, 2 * np.pi, 480, endpoint=False)
        return Polygon(center + np.cos(th)[:, None] * a * rv + np.sin(th)[:, None] * b_ * ru)

    inner = ellipse(inner_w / 2, inner_l / 2)
    outer = ellipse(outer_w, outer_l)
    arm = Polygon([o - 5 * u + 4 * v, o + 15 * u + 4 * v, o + 15 * u - 4 * v, o - 5 * u - 4 * v])
    base = Polygon([o + 1 * u + 4 * v, o + 1 * u - 4 * v, o + 15 * u + 4 * v, o + 15 * u - 4 * v])
    taper = unary_union([base.convex_hull, outer]).convex_hull
    combined = unary_union([arm, taper, outer])
    r_f = 6.0
    closed = combined.buffer(r_f, resolution=32).buffer(-r_f, resolution=32)
    combined = unary_union([combined, closed])
    return dict(left_outer=combined, left_inner=inner)


def _resample(poly: Polygon, n: int = 900) -> np.ndarray:
    p = orient(poly, sign=1.0).exterior
    pts = np.array([p.interpolate(d).coords[0] for d in np.linspace(0, p.length, 6000, endpoint=False)])
    i = np.argmin(pts[:, 1])
    start = p.project(Point(pts[i]))
    return np.array(
        [p.interpolate((start + d) % p.length).coords[0] for d in np.linspace(0, p.length, n, endpoint=False)]
    )


def loft(poly: Polygon, levels: list[tuple[float, float]], *, n: int = 900) -> trimesh.Trimesh:
    import shapely
    from scipy.spatial import cKDTree

    rings = []
    for z, off in levels:
        p = poly.buffer(off, resolution=32, join_style=1) if abs(off) > 1e-8 else poly
        if p.geom_type != "Polygon":
            raise RuntimeError(f"offset split polygon at z={z}")
        r = _resample(p, n)
        rings.append(np.c_[r, np.full(n, z)])
    verts = np.vstack(rings)
    faces = []
    for j in range(len(rings) - 1):
        for i in range(n):
            a = j * n + i
            b = j * n + (i + 1) % n
            c = (j + 1) * n + (i + 1) % n
            d = (j + 1) * n + i
            faces.extend([[a, b, c], [a, c, d]])
    for end in [0, len(rings) - 1]:
        ring = rings[end][:, :2]
        tree = cKDTree(ring)
        for tri in shapely.constrained_delaunay_triangles(Polygon(ring)).geoms:
            c = np.array(tri.exterior.coords)[:3]
            dist, idx = tree.query(c)
            if dist.max() > 1e-5:
                raise RuntimeError("cap mismatch")
            a, b, cidx = (int(end * n + k) for k in idx)
            area = (c[1, 0] - c[0, 0]) * (c[2, 1] - c[0, 1]) - (c[1, 1] - c[0, 1]) * (c[2, 0] - c[0, 0])
            if (end == 0 and area > 0) or (end != 0 and area < 0):
                b, cidx = cidx, b
            faces.append([a, b, cidx])
    mesh = trimesh.Trimesh(vertices=verts, faces=np.array(faces), process=False)
    trimesh.repair.fix_normals(mesh)
    if not mesh.is_watertight:
        raise RuntimeError("loft not watertight")
    return mesh


def add_rings_to_opener(mesh: trimesh.Trimesh, params: dict) -> trimesh.Trimesh:
    d = ring_design(
        inner_w=float(params.get("inner_w", 24)),
        inner_l=float(params.get("inner_l", 28)),
        wall=float(params.get("wall", 5.5)),
    )
    outer = d["left_outer"]
    outer = unary_union([outer, outer.buffer(12.0, resolution=32).buffer(-12.0, resolution=32)])
    inner = d["left_inner"]
    zs, ins = edge_profile(mesh)
    levels = [(float(z), -float(v)) for z, v in zip(zs, ins)]
    levels += [(float(6 - z), -float(v)) for z, v in zip(zs[::-1], ins[::-1])]
    outer_mesh = loft(outer, levels)
    cut_levels = [(-1.0, float(ins[0]))] + [(z, -off) for z, off in levels] + [(7.0, float(ins[0]))]
    inner_mesh = loft(inner, cut_levels, n=500)
    left = to_manifold(outer_mesh) - to_manifold(inner_mesh)
    right = left.mirror([1, 0, 0]).translate([2 * CX, 0, 0])
    result = to_manifold(mesh) + left + right
    out = from_manifold(result)
    comps = sorted(out.split(only_watertight=False), key=lambda c: abs(c.volume), reverse=True)
    if len(comps) > 1 and any(abs(c.volume) > 1e-3 for c in comps[1:]):
        raise RuntimeError("multiple bodies after rings")
    out = comps[0]
    out.apply_translation(-out.bounds[0])
    return out


from agent_cad_library.point_change.recipes.adaptive_loop import add_loop_arms_to_opener  # noqa: E402,F401
from agent_cad_library.point_change.recipes.adaptive_thick import add_thick_arms_to_opener  # noqa: E402,F401