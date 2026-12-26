"""Loop-arm recipe (adaptive opener v4)."""

from __future__ import annotations

import numpy as np
import trimesh
from scipy.ndimage import gaussian_filter1d
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient
from shapely.ops import unary_union

from agent_cad_library.point_change.manifold_util import cube, from_manifold, to_manifold
from agent_cad_library.point_change.recipes.adaptive_opener import add_rings_to_opener
from agent_cad_library.point_change.recipes.adaptive_opener_geom import (
    CAP_C,
    CAP_R,
    CX,
    U,
    V,
    arm_center,
    cut_point,
    get_thick_profiles,
    loft_rings,
    main_poly,
    mirror_geom,
    normals,
    path_between,
    rings_stage_mesh,
    sample_line,
    sbox,
    section_xy,
    smooth,
    to_design_frame,
    to_print_frame,
)

BASE = arm_center(-20.0)

# Canonical source opener (pre-rings) for subtracting legacy arms outside the cap.
_ORIGINAL_OPENER: trimesh.Trimesh | None = None


def _xy(s, t):
    s = np.asarray(s, dtype=float)
    t = np.asarray(t, dtype=float)
    return BASE + s[..., None] * U + t[..., None] * V


def _uni(gs):
    return unary_union([g.buffer(0) for g in gs])


def design_loop_2d(mesh: trimesh.Trimesh) -> dict:
    s0 = 10.0
    length = 58.0
    sc = s0 + length / 2
    a = length / 2
    width = 22.0
    ti = -4.8
    inner_wall = 8.5
    tc = ti + inner_wall + width / 2
    half_b = width / 2

    def curves(th):
        th = np.asarray(th, dtype=float)
        p = _xy(sc - a * np.cos(th), tc + half_b * np.sin(th))
        ns = -half_b * np.cos(th) / a
        nt = np.sin(th)
        norm = np.sqrt(ns**2 + nt**2)
        normal = (ns / norm)[..., None] * U + (nt / norm)[..., None] * V
        wall = 6.0 + (inner_wall - 6.0) * (1 - np.sin(th)) / 2
        return p, p + normal * wall[..., None]

    th = np.linspace(0, 2 * np.pi, 1200, endpoint=False)
    hp, _ = curves(th)
    hole = Polygon(hp)

    to = tc + half_b + 6.0
    start_s = -6.0
    start_t = 5.5
    ss = np.linspace(start_s, sc, 700)
    u = (ss - start_s) / (sc - start_s)
    tt = start_t + (to - start_t) * (1 - (1 - u) ** 3)
    outer_curve = _xy(ss, tt)

    lower = curves(np.linspace(np.pi / 2, 3 * np.pi / 2, 1000))[1]
    inner_curve = _xy(np.linspace(sc, start_s, 500), np.full(500, ti))

    loop = Polygon(np.vstack([outer_curve, lower[1:], inner_curve[1:]]))
    if not loop.is_valid:
        raise RuntimeError(loop)

    p = section_xy(mesh, 3.0)
    cap = p.intersection(Point(CAP_C).buffer(CAP_R + 0.015, resolution=256))
    combined = _uni([cap, loop])

    keep = []
    for r, kind in ((8.0, "outer"), (3.5, "inner")):
        closed = combined.buffer(r, resolution=64).buffer(-r, resolution=64)
        fills = closed.difference(combined)
        for g in getattr(fills, "geoms", [fills]):
            if g.is_empty or g.geom_type != "Polygon" or g.area < 1e-6:
                continue
            c = g.centroid
            if kind == "outer" and c.x < 24 and -35 < c.y < -3:
                keep.append(g)
            if kind == "inner" and 24 <= c.x < 30.8 and -32 < c.y < -17:
                keep.append(g)

    left = _uni([combined] + keep)
    addition = left.difference(cap).intersection(sbox(-40, -120, CX, 40))
    guards = _uni([Point(CAP_C).buffer(18.5, resolution=128), sbox(31, -23, 38, 40)])
    addition = addition.difference(guards)

    full = _uni([cap, addition, mirror_geom(addition)])
    full = full.difference(_uni([hole, mirror_geom(hole)]))
    full = main_poly(full)
    full = Polygon(full.exterior, [q for q in full.interiors if Polygon(q).area > 1])
    return {"full": full, "hole": hole, "outer": loop, "cap": cap, "left": left}


def _loop_path(f: Polygon) -> np.ndarray:
    b = f.boundary
    start = cut_point(b, LineString([(0, -3), (20, -3)]), "minx")
    end = cut_point(b, LineString([(30.6, -23), (30.6, -16)]), "miny")
    path = path_between(f, start, end, prefer=lambda p: p[:, 1].min())
    return sample_line(path, 1800)


def _back_path() -> np.ndarray:
    inner = np.array([30.6, -17.3])
    outer = np.array([CAP_C[0] - np.sqrt(19.0**2 - (-3 - CAP_C[1]) ** 2), -3.0])
    ai = np.arctan2(*(inner - CAP_C)[::-1])
    ao = np.arctan2(*(outer - CAP_C)[::-1])
    t = np.linspace(0, 1, 180)
    ang = ai * (1 - t) + ao * t
    ri = np.linalg.norm(inner - CAP_C)
    rr = ri * (1 - smooth(t / 0.3)) + 19.0 * smooth(t / 0.3)
    return CAP_C + np.c_[np.cos(ang), np.sin(ang)] * rr[:, None]


def _ring_xy(ring: np.ndarray, *, n: int = 700) -> np.ndarray:
    poly = Polygon(ring).buffer(0)
    if poly.geom_type == "MultiPolygon":
        poly = max(poly.geoms, key=lambda g: g.area)
    if poly.geom_type != "Polygon" or poly.is_empty:
        raise RuntimeError("loop layer could not be repaired")
    return sample_line(np.array(poly.exterior.coords)[:-1], n)


def _layer4(prep, z: float) -> np.ndarray:
    d, c, n, zs, prof = prep
    zz = float(np.clip(min(z, 6 - z), 0, 3))
    cap = float(np.interp(zz, zs, prof[:, 0]))
    arm = float(np.interp(zz, zs, prof[:, 2]))
    rad = np.linalg.norm(c - CAP_C, axis=1)
    wc = 1 - smooth((rad - 22.3) / 12.0)
    inset = cap * wc + arm * (1 - wc)
    front = c + n * inset[:, None]
    back = _back_path()
    return np.vstack(
        [
            front,
            np.linspace(front[-1], back[0], 20)[1:],
            back[1:],
            np.linspace(back[-1], front[0], 20)[1:-1],
        ]
    )


def _prepare4(mesh_original: trimesh.Trimesh, mesh_rings: trimesh.Trimesh) -> tuple:
    d = design_loop_2d(mesh_original)
    f = d["full"]
    c = _loop_path(f)
    sm = np.c_[
        gaussian_filter1d(c[:, 0], 4, mode="nearest"),
        gaussian_filter1d(c[:, 1], 4, mode="nearest"),
    ]
    sm[0] = c[0]
    sm[-1] = c[-1]
    n = normals(sm, f)
    zs, prof = get_thick_profiles(mesh_rings)
    return d, sm, n, zs, prof


def _resolve_original(mesh: trimesh.Trimesh, params: dict) -> trimesh.Trimesh:
    if params.get("original_mesh") is not None:
        return params["original_mesh"]
    if _ORIGINAL_OPENER is not None:
        return _ORIGINAL_OPENER
    if not rings_stage_mesh(mesh):
        return mesh
    raise RuntimeError("loop recipe on rings-only mesh needs params['original_mesh']")


def add_loop_arms_to_opener(mesh: trimesh.Trimesh, params: dict) -> trimesh.Trimesh:
    """Replace straight arms with loop arms; input may be raw opener or rings-stage mesh."""
    raw_original = _resolve_original(mesh, params)
    original_section = to_design_frame(raw_original, params)
    ring_params = {
        k: params[k]
        for k in ("inner_w", "inner_l", "wall", "bed_align")
        if k in params
    }
    ring_params.setdefault("bed_align", True)
    if params.get("assume_rings") or rings_stage_mesh(original_section):
        rings_mesh = original_section
    else:
        rings_mesh = to_design_frame(add_rings_to_opener(mesh, ring_params), params)
    if not rings_stage_mesh(rings_mesh):
        rings_mesh = to_design_frame(add_rings_to_opener(mesh, ring_params), params)
    prep = _prepare4(original_section, rings_mesh)
    d, _c, _n, base, prof = prep
    zs = np.unique(np.round(np.r_[base, 6 - base], 8))
    rings = [_ring_xy(_layer4(prep, float(z)), n=700) for z in zs]

    left = to_manifold(loft_rings(rings, zs))
    hole = d["hole"]
    cut_z = np.r_[-1, zs, 7]
    cut_rings = []
    for z in cut_z:
        zz = float(np.clip(min(z, 6 - z), 0, 3))
        inset = float(np.interp(zz, base, prof[:, 2]))
        hp = hole.buffer(inset, resolution=64) if inset > 1e-8 else hole
        ring = orient(hp, sign=1.0).exterior
        start = ring.project(Point(np.array(ring.coords)[np.argmin(np.array(ring.coords)[:, 1])]))
        pts = np.array(
            [ring.interpolate((start + t) % ring.length).coords[0] for t in np.linspace(0, ring.length, 700, endpoint=False)]
        )
        cut_rings.append(_ring_xy(pts))
    cutter = to_manifold(loft_rings(cut_rings, cut_z))
    left = left - cutter
    right = left.mirror([1, 0, 0]).translate([2 * CX, 0, 0])

    cap_cyl = to_manifold(
        trimesh.creation.extrude_polygon(Point(CAP_C).buffer(CAP_R, resolution=256), height=8.0).apply_translation([0, 0, -1])
    )
    remove_zone = cube((-40, -120, -1), (110, -3, 7)) - cap_cyl
    retained = to_manifold(original_section) - remove_zone

    res = retained + left + right
    parts = sorted(
        from_manifold(res).split(only_watertight=False),
        key=lambda c: abs(c.volume),
        reverse=True,
    )
    for c in parts[1:]:
        if abs(c.volume) > 1.0:
            raise RuntimeError(
                f"loop union produced multiple significant bodies ({len(parts)}); "
                f"second vol={parts[1].volume:.4f}"
            )
    out = parts[0]
    if params.get("bed_align", True):
        out = to_print_frame(out, params, bed_align=True)
    else:
        out.apply_translation(-out.bounds[0])
    return out


def set_original_opener_template(tm: trimesh.Trimesh) -> None:
    """Optional test hook: register canonical opener mesh for loop arm subtraction."""
    global _ORIGINAL_OPENER
    _ORIGINAL_OPENER = tm