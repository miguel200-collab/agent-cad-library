"""Mirror a whole part or union a mirrored copy across a plane."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold
from agent_cad_library.point_change.mesh_geom import weld_mesh
from agent_cad_library.point_change.selection import SelectionSpec


def _mirror_matrix(plane_point: np.ndarray, plane_normal: np.ndarray) -> np.ndarray:
    n = plane_normal / max(float(np.linalg.norm(plane_normal)), 1e-12)
    # Householder reflection, then translate so the plane stays fixed.
    h = np.eye(3) - 2.0 * np.outer(n, n)
    t = np.eye(4)
    t[:3, :3] = h
    t[:3, 3] = plane_point - h @ plane_point
    return t


def op_mirror(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    plane_point = np.array(params.get("plane_point", [0.0, 0.0, 0.0]), dtype=np.float64)
    plane_normal = np.array(params.get("plane_normal", [1.0, 0.0, 0.0]), dtype=np.float64)
    plane_normal = plane_normal / max(float(np.linalg.norm(plane_normal)), 1e-12)
    merge = bool(params.get("union_mirrored_half", False))
    transform = _mirror_matrix(plane_point, plane_normal)

    work = weld_mesh(mesh)
    if merge:
        mirrored = work.copy()
        mirrored.apply_transform(transform)
        result = to_manifold(work) + to_manifold(weld_mesh(mirrored))
        out = weld_mesh(from_manifold(result))
        return out, {"union": True}

    out = work.copy()
    out.apply_transform(transform)
    # trimesh flips winding when the transform determinant is negative.
    z0 = float(work.bounds[0, 2]) - 1.0
    z1 = float(work.bounds[1, 2]) + 1.0
    return out, {
        "union": False,
        "rigid_regions": [
            {
                "selection": {"z_range": {"z_min": z0, "z_max": z1}},
                "transform_4x4": transform.tolist(),
            }
        ],
    }
