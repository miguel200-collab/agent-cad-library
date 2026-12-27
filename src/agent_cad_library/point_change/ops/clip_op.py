"""Keep one half-space of a mesh. The open cut is left uncapped unless requested."""

from __future__ import annotations

from typing import Any

import trimesh

from agent_cad_library.point_change.mesh_geom import clip_keep, weld_mesh
from agent_cad_library.point_change.selection import SelectionSpec


def op_clip(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    origin = params.get("origin", [0.0, 0.0, 0.0])
    normal = params.get("normal", [0.0, 0.0, 1.0])
    out = weld_mesh(clip_keep(weld_mesh(mesh), origin, normal))
    return out, {"origin": list(origin), "normal": list(normal)}
