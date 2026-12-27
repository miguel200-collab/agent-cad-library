"""Keep one half-space of a mesh and cap the cut with manifold."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold
from agent_cad_library.point_change.mesh_geom import weld_mesh
from agent_cad_library.point_change.selection import SelectionSpec


def op_clip(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    origin = np.asarray(params.get("origin", [0.0, 0.0, 0.0]), dtype=np.float64)
    normal = np.asarray(params.get("normal", [0.0, 0.0, 1.0]), dtype=np.float64)
    length = float(np.linalg.norm(normal))
    if length < 1e-15:
        raise ValueError("clip normal must be non-zero")
    normal = normal / length
    offset = float(origin @ normal)
    solid = to_manifold(weld_mesh(mesh)).trim_by_plane(normal.tolist(), offset)
    if solid.is_empty():
        raise RuntimeError("clip removed the whole solid")
    kernel = weld_mesh(from_manifold(solid))
    if sel is not None and not sel.is_empty():
        from agent_cad_library.point_change.boolean_hybrid import restore_outside

        kernel = restore_outside(mesh, kernel, sel)
    return kernel, {
        "origin": origin.tolist(),
        "normal": normal.tolist(),
        "kernel": "manifold3d.trim_by_plane",
    }
