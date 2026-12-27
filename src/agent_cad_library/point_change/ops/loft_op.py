"""Loft equally sampled closed rings, optionally unioned with the input mesh."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.mesh_geom import boolean_preserve, loft_rings
from agent_cad_library.point_change.selection import SelectionSpec


def op_loft(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    rings = [np.asarray(r, dtype=np.float64) for r in params["rings"]]
    solid = loft_rings(rings, cap=bool(params.get("cap", True)))
    if params.get("union", True):
        out = boolean_preserve(mesh, solid, mode="union", selection=sel)
    else:
        out = solid
    return out, {"ring_count": len(rings), "union": bool(params.get("union", True))}
