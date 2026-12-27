"""Local offset / thicken normal to the surface, with falloff across the band."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.mesh_geom import weld_mesh
from agent_cad_library.point_change.ops.vertex_ops import falloff_weights, movable_vertex_mask
from agent_cad_library.point_change.selection import SelectionSpec


def op_local_offset(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    thickness_mm = float(params.get("thickness_mm", params.get("offset_mm", 1.0)))
    out = weld_mesh(mesh)
    weights = falloff_weights(out, sel)
    if not np.any(weights > 0):
        weights = movable_vertex_mask(out, sel).astype(np.float64)
    normals = np.asarray(out.vertex_normals, dtype=np.float64)
    verts = np.asarray(out.vertices, dtype=np.float64).copy()
    verts += normals * (thickness_mm * weights)[:, None]
    out.vertices = verts
    return out, {"thickness_mm": thickness_mm, "moved_vertices": int(np.count_nonzero(weights))}
