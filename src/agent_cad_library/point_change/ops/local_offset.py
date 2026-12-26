"""Local offset / thicken inside a selection region."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.manifold_util import from_manifold, repair_trimesh, to_manifold
from agent_cad_library.point_change.selection import SelectionSpec, triangle_mask


def _vertex_mask(mesh: trimesh.Trimesh, sel: SelectionSpec) -> np.ndarray:
    faces = np.asarray(mesh.faces)
    inside = triangle_mask(np.asarray(mesh.vertices), faces, sel, mode="inside")
    mask = np.zeros(len(mesh.vertices), dtype=bool)
    for f in faces[inside]:
        mask[f] = True
    return mask


def op_local_offset(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    thickness_mm = float(params.get("thickness_mm", params.get("offset_mm", 1.0)))
    out = mesh.copy()
    mask = _vertex_mask(out, sel)
    if not mask.any():
        mn, mx = out.bounds
        sel = SelectionSpec(
            axis_aligned_box=(tuple(mn), tuple(mx)),
            transition_band_mm=sel.transition_band_mm,
        )
        mask = _vertex_mask(out, sel)
    normals = out.vertex_normals
    out.vertices[mask] += normals[mask] * thickness_mm
    out = repair_trimesh(out)
    # Re-weld through manifold to stay printable
    try:
        out = from_manifold(to_manifold(out))
    except Exception:
        pass
    return out, {"thickness_mm": thickness_mm}