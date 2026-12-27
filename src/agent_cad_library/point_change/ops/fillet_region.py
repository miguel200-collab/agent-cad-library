"""Fillet-like rounding of a selected region with a manifold sphere offset."""

from __future__ import annotations

from typing import Any

import trimesh

from agent_cad_library.point_change.ops.kernel_region import offset_selection
from agent_cad_library.point_change.selection import SelectionSpec


def op_fillet_region(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    radius_mm = float(params.get("radius_mm", 1.0))
    out = offset_selection(mesh, sel, radius_mm)
    return out, {"radius_mm": radius_mm, "kernel": "manifold3d.minkowski_sum"}
