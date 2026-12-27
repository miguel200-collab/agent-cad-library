"""Fillet-like rounding by sparse Laplacian smoothing inside the selection."""

from __future__ import annotations

from typing import Any

import trimesh

from agent_cad_library.point_change.ops.vertex_ops import laplacian_smooth, movable_vertex_mask
from agent_cad_library.point_change.selection import SelectionSpec


def op_fillet_region(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    radius_mm = float(params.get("radius_mm", 1.0))
    iterations = int(params.get("iterations", max(2, int(radius_mm * 4))))
    strength = float(params.get("strength", min(0.45, radius_mm * 0.12)))
    mask = movable_vertex_mask(mesh, sel)
    out = laplacian_smooth(mesh, mask, iterations=iterations, strength=strength)
    return out, {
        "radius_mm": radius_mm,
        "iterations": iterations,
        "moved_vertices": int(mask.sum()),
    }
