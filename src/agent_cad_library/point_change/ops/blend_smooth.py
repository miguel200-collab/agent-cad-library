"""Blend or smooth a joint across an axis range."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh
from shapely.geometry import LineString, Polygon

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold
from agent_cad_library.point_change.mesh_geom import loft_rings, weld_mesh
from agent_cad_library.point_change.ops.vertex_ops import laplacian_smooth, movable_vertex_mask
from agent_cad_library.point_change.selection import SelectionSpec


def _smoothstep(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return t * t * t * (10.0 + t * (-15.0 + 6.0 * t))


def _section_profile(mesh: trimesh.Trimesh, z: float, xs: np.ndarray) -> np.ndarray:
    sec = mesh.section(plane_origin=[0.0, 0.0, float(z)], plane_normal=[0.0, 0.0, 1.0])
    poly = Polygon()
    if sec is not None:
        for loop in sec.discrete:
            piece = Polygon(loop[:, :2]).buffer(0)
            poly = poly.symmetric_difference(piece) if not poly.is_empty else piece
    lo = np.zeros(len(xs))
    hi = np.zeros(len(xs))
    if poly.is_empty:
        return np.vstack([lo, hi])
    for i, x in enumerate(xs):
        hit = poly.intersection(LineString([(float(x), -1e4), (float(x), 1e4)]))
        if hit.is_empty:
            continue
        lo[i] = hit.bounds[1]
        hi[i] = hit.bounds[3]
    return np.vstack([lo, hi])


def _section_blend(mesh: trimesh.Trimesh, params: dict[str, Any], sel: SelectionSpec) -> trimesh.Trimesh:
    axis = str(params.get("axis", "z")).lower()
    if sel.z_range is not None and "z0" not in params and "start" not in params:
        start, end = sel.z_range
    else:
        start = float(params.get("start", params.get("z0", mesh.bounds[0, 2])))
        end = float(params.get("end", params.get("z1", mesh.bounds[1, 2])))
    work = weld_mesh(mesh)
    transform = params.get("work_transform")
    inverse = None
    if transform is not None:
        t = np.asarray(transform, dtype=np.float64)
        inverse = np.linalg.inv(t)
        work = work.copy()
        work.apply_transform(t)
    if axis != "z":
        raise ValueError("section blend currently works after work_transform maps the blend axis to z")

    z0, z1 = (start, end) if start < end else (end, start)
    xs = np.linspace(float(work.bounds[0, 0]) + 0.2, float(work.bounds[1, 0]) - 0.2, int(params.get("x_count", 48)))
    samples = int(params.get("samples", 24))
    zs = np.linspace(z0, z1, samples)
    p0 = _section_profile(work, z0, xs)
    p1 = _section_profile(work, z1, xs)
    rings = []
    n = len(xs)
    for z in zs:
        t = 0.0 if z1 == z0 else (z - z0) / (z1 - z0)
        w = float(_smoothstep(np.array([t]))[0])
        prof = (1.0 - w) * p0 + w * p1
        # Keep the local section from collapsing inside the current mesh.
        cur = _section_profile(work, float(z), xs)
        lo = np.minimum(prof[0], cur[0])
        hi = np.maximum(prof[1], cur[1])
        lower = np.c_[xs, lo, np.full(n, z)]
        upper = np.c_[xs[::-1], hi[::-1], np.full(n, z)]
        rings.append(np.vstack([lower, upper]))
    band = loft_rings(rings, cap=True)

    # Keep the parts outside the blend range and union the new band.
    keep_lo = work.slice_plane([0, 0, z0], [0, 0, -1])
    keep_hi = work.slice_plane([0, 0, z1], [0, 0, 1])
    parts = [to_manifold(band)]
    if keep_lo is not None and len(keep_lo.faces):
        parts.append(to_manifold(weld_mesh(keep_lo)))
    if keep_hi is not None and len(keep_hi.faces):
        parts.append(to_manifold(weld_mesh(keep_hi)))
    acc = parts[0]
    for p in parts[1:]:
        acc = acc + p
    out = weld_mesh(from_manifold(acc))
    if inverse is not None:
        out.apply_transform(inverse)
    return out


def op_blend_smooth(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    mode = str(params.get("mode", "laplacian"))
    if mode == "section":
        out = _section_blend(mesh, params, sel)
        return out, {"mode": mode}

    iterations = int(params.get("iterations", 8))
    strength = float(params.get("strength", 0.35))
    mask = movable_vertex_mask(mesh, sel)
    out = laplacian_smooth(mesh, mask, iterations=iterations, strength=strength)
    z0 = z1 = None
    if sel.z_range is not None:
        z0, z1 = sel.z_range
    return out, {"mode": "laplacian", "z0": z0, "z1": z1, "moved_vertices": int(mask.sum())}
