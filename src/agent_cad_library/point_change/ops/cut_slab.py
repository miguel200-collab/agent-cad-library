"""Cut / shorten by removing a Z slab and shifting the upper part down."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold
from agent_cad_library.point_change.selection import SelectionSpec


def op_cut_slab(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    keep_below = float(params["keep_below_z"])
    keep_above = float(params["keep_above_z"])
    shift_mm = float(params.get("shift_mm", keep_above - keep_below))

    m = to_manifold(mesh)
    bottom = m.trim_by_plane([0, 0, -1], -keep_below)
    upper = m.trim_by_plane([0, 0, 1], keep_above).translate([0, 0, -shift_mm])
    out = from_manifold(bottom + upper)

    rigid_T = np.eye(4)
    rigid_T[2, 3] = -shift_mm
    meta = {
        "rigid_regions": [
            {
                "selection": {
                    "z_range": {"z_min": keep_above, "z_max": float(mesh.bounds[1, 2])}
                },
                "transform_4x4": rigid_T.tolist(),
            }
        ],
        "shift_mm": shift_mm,
    }
    return out, meta