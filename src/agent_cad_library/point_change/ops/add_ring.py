"""Add a ring, swept tube, or lofted band and union it with the mesh."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.mesh_geom import boolean_preserve, loft_rings
from agent_cad_library.point_change.selection import SelectionSpec


def _torus(params: dict[str, Any]) -> trimesh.Trimesh:
    center = np.array(params.get("center", [0.0, 0.0, 0.0]), dtype=np.float64)
    normal = np.array(params.get("axis", [0.0, 0.0, 1.0]), dtype=np.float64)
    normal = normal / max(float(np.linalg.norm(normal)), 1e-12)
    major_r = float(params["major_radius_mm"])
    tube_r = float(params["tube_radius_mm"])
    band = trimesh.creation.torus(major_radius=major_r, minor_radius=tube_r)
    z = np.array([0.0, 0.0, 1.0])
    if abs(float(np.dot(z, normal))) < 0.999:
        axis = np.cross(z, normal)
        ang = float(np.arccos(np.clip(np.dot(z, normal), -1.0, 1.0)))
        band.apply_transform(trimesh.transformations.rotation_matrix(ang, axis))
    band.apply_translation(center)
    return band


def _sweep_path(params: dict[str, Any]) -> trimesh.Trimesh:
    path = np.asarray(params["path"], dtype=np.float64)
    radius = float(params.get("tube_radius_mm", params.get("radius_mm", 1.0)))
    n = int(params.get("ring_samples", 16))
    if len(path) < 2:
        raise ValueError("sweep path needs at least two points")
    rings = []
    for i, p in enumerate(path):
        if i == 0:
            tangent = path[1] - path[0]
        elif i == len(path) - 1:
            tangent = path[-1] - path[-2]
        else:
            tangent = path[i + 1] - path[i - 1]
        tangent = tangent / max(float(np.linalg.norm(tangent)), 1e-12)
        helper = np.array([0.0, 0.0, 1.0]) if abs(tangent[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        u = np.cross(tangent, helper)
        u = u / max(float(np.linalg.norm(u)), 1e-12)
        v = np.cross(tangent, u)
        th = np.linspace(0.0, 2.0 * np.pi, n, endpoint=False)
        rings.append(p + radius * (np.cos(th)[:, None] * u + np.sin(th)[:, None] * v))
    return loft_rings(rings, cap=True)


def op_add_ring(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    if "path" in params:
        band = _sweep_path(params)
        kind = "sweep"
    elif "rings" in params:
        band = loft_rings([np.asarray(r, dtype=np.float64) for r in params["rings"]], cap=True)
        kind = "loft"
    else:
        band = _torus(params)
        kind = "torus"
    out = boolean_preserve(mesh, band, mode="union", selection=sel)
    return out, {"kind": kind, "selection": sel.to_dict()}
