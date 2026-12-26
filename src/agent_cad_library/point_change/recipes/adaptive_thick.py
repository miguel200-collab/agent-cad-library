"""Thick-arm reinforcement recipe (adaptive opener v3 overlap build)."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh
from shapely.geometry import Polygon

from agent_cad_library.point_change.manifold_util import from_manifold, keep_largest_body, to_manifold
from agent_cad_library.point_change.recipes.adaptive_opener import add_rings_to_opener
from agent_cad_library.point_change.recipes.adaptive_opener_geom import (
    CX,
    CAP_C,
    design_thick_2d,
    get_thick_profiles,
    loft_rings,
    main_poly,
    mirror_geom,
    paths,
    rings_stage_mesh,
    section_xy,
    smooth,
    to_design_frame,
    to_print_frame,
)
from agent_cad_library.point_change.recipes.adaptive_opener_geom import curve_normals


def _prepare_fill(v2: trimesh.Trimesh, p, result: Polygon) -> dict[str, Any]:
    result = main_poly(result)
    result = Polygon(result.exterior)
    outer, inner = paths(result)
    zs, prof = get_thick_profiles(v2)
    return dict(
        v2=v2,
        p=p,
        result=result,
        zs=zs,
        prof=prof,
        outer=outer,
        inner=inner,
        no=curve_normals(outer, result),
        ni=curve_normals(inner, result),
    )


def _desired(d: dict[str, Any], z: float) -> list[np.ndarray]:
    zz = float(np.clip(min(z, 6 - z), 0, 3))
    pr = np.array([np.interp(zz, d["zs"], d["prof"][:, j]) for j in range(6)])
    cap_o, cap_i, arm_o, arm_i, low_o, low_i = pr
    out = []
    for name, cap, arm, low in (("outer", cap_o, arm_o, low_o), ("inner", cap_i, arm_i, low_i)):
        c = d[name]
        n = d["no" if name == "outer" else "ni"]
        rad = np.linalg.norm(c - CAP_C, axis=1)
        wc = 1 - smooth((rad - 22.3) / 9.0)
        wl = smooth((-c[:, 1] - 42) / 12.0)
        a = arm * (1 - wl) + low * wl
        dist = cap * wc + a * (1 - wc)
        out.append(c + n * dist[:, None])
    return out


def _original_paths(S: Polygon) -> tuple[np.ndarray, np.ndarray]:
    S = Polygon(main_poly(S).exterior)
    return paths(S)


def _overlap_rings(d: dict[str, Any], z: float) -> list[np.ndarray]:
    zz = float(np.clip(z, 0.0002, 5.9998))
    s = main_poly(section_xy(d["v2"], zz))
    s_poly = Polygon(main_poly(s).exterior)
    so, si = _original_paths(s)
    no, ni = _desired(d, z)
    rings = []
    for k, (old, new) in enumerate([(so, no), (si, ni)]):
        t = np.linspace(0, 1, len(old))
        depth = np.full(len(old), 1.5)
        if k == 1:
            depth = 0.25 + 1.25 * smooth(t / 0.18)
        nrm = curve_normals(old, s_poly)
        back = old + nrm * depth[:, None]
        rings.append(np.vstack([new, back[::-1]]))
    return rings


def add_thick_arms_to_opener(mesh: trimesh.Trimesh, params: dict) -> trimesh.Trimesh:
    """Widen opener arms on a rings-stage mesh (applies rings first if needed)."""
    design_mesh = to_design_frame(mesh, params)
    v2 = design_mesh
    if not params.get("assume_rings") and not rings_stage_mesh(design_mesh):
        ring_params = {k: params[k] for k in ("inner_w", "inner_l", "wall") if k in params}
        v2 = to_design_frame(add_rings_to_opener(mesh, ring_params), params)

    _, p, result = design_thick_2d(v2)
    d = _prepare_fill(v2, p, result)
    base = d["zs"]
    zs = np.unique(np.round(np.r_[base, 6 - base[-2::-1]], 8))

    res = to_manifold(v2)
    allrings_outer: list[np.ndarray] = []
    allrings_inner: list[np.ndarray] = []
    for z in zs:
        rs = _overlap_rings(d, float(z))
        allrings_outer.append(rs[0])
        allrings_inner.append(rs[1])

    for strip in (allrings_outer, allrings_inner):
        body = to_manifold(loft_rings(strip, zs))
        right = body.mirror([1, 0, 0]).translate([2 * CX, 0, 0])
        res = res + body + right

    out = keep_largest_body(from_manifold(res))
    return to_print_frame(out, params, bed_align=bool(params.get("bed_align", True)))