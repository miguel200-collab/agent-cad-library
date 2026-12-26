"""Mirror whole part or a boolean union of mirrored region."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold
from agent_cad_library.point_change.selection import SelectionSpec


def op_mirror(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    plane_point = np.array(params.get("plane_point", [0, 0, 0]), dtype=np.float64)
    plane_normal = np.array(params.get("plane_normal", [1, 0, 0]), dtype=np.float64)
    plane_normal = plane_normal / max(np.linalg.norm(plane_normal), 1e-12)
    merge = bool(params.get("union_mirrored_half", False))

    m = to_manifold(mesh)
    # manifold3d mirror: reflect across plane through origin with normal
    origin_shift = plane_point
    centered = m.translate(-origin_shift)
    mirrored = centered.mirror(plane_normal.tolist())
    mirrored = mirrored.translate(origin_shift)

    if merge:
        result = m + mirrored
    else:
        result = mirrored
    out = from_manifold(result)
    return out, {"union": merge}