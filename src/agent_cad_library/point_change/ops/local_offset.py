"""Local thicken of a selected region with a manifold sphere offset."""

from __future__ import annotations

from typing import Any

import trimesh

from agent_cad_library.point_change.ops.kernel_region import offset_selection
from agent_cad_library.point_change.selection import SelectionSpec


def op_local_offset(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    thickness_mm = float(params.get("thickness_mm", params.get("offset_mm", params.get("by", 1.0))))
    out = offset_selection(mesh, sel, thickness_mm)
    return out, {"thickness_mm": thickness_mm, "kernel": "manifold3d.minkowski_sum"}
