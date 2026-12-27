"""Extrude a polygon along Z, optionally unioned with the input mesh."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.mesh_geom import boolean_preserve, extrude_polygon_z
from agent_cad_library.point_change.selection import SelectionSpec


def op_extrude(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    poly = np.asarray(params["polygon_xy"], dtype=np.float64)
    z0 = float(params["z0"])
    z1 = float(params["z1"])
    solid = extrude_polygon_z(poly, z0, z1, n=int(params.get("samples", 128)))
    if params.get("union", True):
        out = boolean_preserve(mesh, solid, mode="union", selection=sel)
    else:
        out = solid
    return out, {"z0": z0, "z1": z1, "union": bool(params.get("union", True))}
