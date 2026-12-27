"""Blend or smooth a joint across an axis range."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh
from shapely.geometry import Point, Polygon

from agent_cad_library.point_change.mesh_geom import boolean_preserve, loft_rings, weld_mesh
from agent_cad_library.point_change.ops.kernel_region import smooth_selection
from agent_cad_library.point_change.selection import SelectionSpec

_AXIS = {"x": 0, "y": 1, "z": 2}


def _section_polygon(mesh: trimesh.Trimesh, axis: int, coord: float) -> Polygon | None:
    origin = [0.0, 0.0, 0.0]
    normal = [0.0, 0.0, 0.0]
    origin[axis] = float(coord)
    normal[axis] = 1.0
    sec = mesh.section(plane_origin=origin, plane_normal=normal)
    if sec is None:
        return None
    transverse = [i for i in range(3) if i != axis]
    polys = []
    for loop in sec.discrete:
        poly = Polygon(loop[:, transverse]).buffer(0)
        if poly.geom_type == "Polygon" and poly.area > 1e-6:
            polys.append(poly)
    if not polys:
        return None
    return max(polys, key=lambda poly: poly.area)


def _resample_loop(poly: Polygon, count: int) -> np.ndarray:
    ring = poly.exterior
    coords = np.asarray(ring.coords, dtype=np.float64)
    start_i = int(np.argmin(coords[:, 0] + coords[:, 1]))
    start = ring.project(Point(coords[start_i]))
    pts = [
        ring.interpolate((start + dist) % ring.length)
        for dist in np.linspace(0.0, ring.length, count, endpoint=False)
    ]
    return np.array([(pt.x, pt.y) for pt in pts], dtype=np.float64)


def _align_loop(reference: np.ndarray, loop: np.ndarray) -> np.ndarray:
    best = 0
    best_d = 1e18
    for shift in range(len(loop)):
        rolled = np.roll(loop, -shift, axis=0)
        dist = float(np.linalg.norm(reference - rolled, axis=1).sum())
        if dist < best_d:
            best_d = dist
            best = shift
    return np.roll(loop, -best, axis=0)


def _span(loop: np.ndarray, widen_i: int) -> tuple[float, float]:
    return float(loop[:, widen_i].min()), float(loop[:, widen_i].max())


def _section_blend(mesh: trimesh.Trimesh, params: dict[str, Any], sel: SelectionSpec) -> trimesh.Trimesh:
    """Widen sections along one axis and union the loft back onto the mesh."""
    axis_name = str(params.get("axis", "z")).lower()
    if axis_name not in _AXIS:
        raise ValueError("section blend axis must be x, y, or z")
    axis = _AXIS[axis_name]
    if "start" in params or "z0" in params:
        start = float(params.get("start", params.get("z0")))
        end = float(params.get("end", params.get("z1")))
    elif sel.z_range is not None and axis == 2:
        start, end = sel.z_range
    else:
        start = float(mesh.bounds[0, axis])
        end = float(mesh.bounds[1, axis])
    if start > end:
        start, end = end, start
    work = weld_mesh(mesh)
    ease = float(params.get("ease", 1.0))
    stations = int(params.get("samples", 36))
    ring_n = int(params.get("ring_samples", 80))
    overlap = float(params.get("overlap_mm", 0.4))
    widen_name = str(params.get("widen_axis", "")).lower()
    transverse = [i for i in range(3) if i != axis]
    widen_i = 0 if not widen_name else transverse.index(_AXIS[widen_name])

    poly0 = _section_polygon(work, axis, start)
    poly1 = _section_polygon(work, axis, end)
    if poly0 is None or poly1 is None:
        raise RuntimeError("section blend could not read the end sections")
    loop0 = _resample_loop(poly0, ring_n)
    loop1 = _align_loop(loop0, _resample_loop(poly1, ring_n))
    span0 = _span(loop0, widen_i)
    span1 = _span(loop1, widen_i)
    width0 = span0[1] - span0[0]
    width1 = span1[1] - span1[0]

    rings = []
    for coord in np.linspace(start - overlap, end + overlap, stations):
        clipped = float(np.clip(coord, start, end))
        poly = _section_polygon(work, axis, clipped)
        if poly is None:
            raise RuntimeError(f"section blend missing section at {clipped}")
        loop = _align_loop(loop0, _resample_loop(poly, ring_n))
        lo, hi = _span(loop, widen_i)
        t = 0.0 if end == start else (clipped - start) / (end - start)
        weight = float(np.clip(t, 0.0, 1.0) ** ease)
        target = max((1.0 - weight) * width0 + weight * width1, hi - lo)
        center = 0.5 * (lo + hi)
        current = max(hi - lo, 1e-9)
        loop = loop.copy()
        loop[:, widen_i] = center + (loop[:, widen_i] - center) * (target / current)
        point = np.zeros((ring_n, 3), dtype=np.float64)
        point[:, axis] = coord
        point[:, transverse[0]] = loop[:, 0]
        point[:, transverse[1]] = loop[:, 1]
        rings.append(point)
    band = weld_mesh(loft_rings(rings, cap=True))
    return boolean_preserve(work, band, mode="union", selection=sel)


def op_blend_smooth(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    mode = str(params.get("mode", "kernel"))
    if mode == "section":
        out = _section_blend(mesh, params, sel)
        return out, {"mode": mode, "kernel": "manifold3d.boolean"}

    refine_mm = float(params.get("refine_mm", params.get("radius_mm", 1.0)))
    out = smooth_selection(mesh, sel, refine_mm=refine_mm)
    return out, {"mode": "kernel", "refine_mm": refine_mm, "kernel": "manifold3d.smooth_by_normals"}
