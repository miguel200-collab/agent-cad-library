"""Boolean union, difference, or intersection with a tool solid."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.mesh_geom import (
    boolean_preserve,
    extrude_polygon_z,
    loft_rings,
    weld_mesh,
)
from agent_cad_library.point_change.selection import SelectionSpec


def _tool_mesh(params: dict[str, Any]) -> trimesh.Trimesh:
    if "tool_path" in params:
        loaded = trimesh.load(str(params["tool_path"]), force="mesh", process=False)
        return weld_mesh(loaded)
    if "rings" in params:
        return loft_rings([np.asarray(r, dtype=np.float64) for r in params["rings"]], cap=True)
    if "polygon_xy" in params:
        return extrude_polygon_z(
            np.asarray(params["polygon_xy"], dtype=np.float64),
            float(params["z0"]),
            float(params["z1"]),
            n=int(params.get("samples", 128)),
        )
    if "box" in params:
        box = params["box"]
        mn = np.asarray(box["min"], dtype=np.float64)
        mx = np.asarray(box["max"], dtype=np.float64)
        solid = trimesh.creation.box(mx - mn)
        solid.apply_translation((mn + mx) / 2.0)
        return weld_mesh(solid)
    raise ValueError("boolean tool needs rings, polygon_xy, or box")


def op_boolean(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    mode = str(params.get("mode", "difference"))
    tool = _tool_mesh(params)
    out = boolean_preserve(mesh, tool, mode=mode, selection=sel)
    return out, {"mode": mode, "kernel": "manifold3d.boolean"}
