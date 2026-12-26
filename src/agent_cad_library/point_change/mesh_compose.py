"""Preserve strict-outside triangles from the input when stitching edit results."""

from __future__ import annotations

import numpy as np
import trimesh

from agent_cad_library.point_change.manifold_util import repair_trimesh
from agent_cad_library.point_change.selection import SelectionSpec, triangle_mask


def compose_preserve_outside(
    before: trimesh.Trimesh,
    after: trimesh.Trimesh,
    sel: SelectionSpec,
) -> trimesh.Trimesh:
    """Keep strict-outside faces from before; take the rest from after."""
    v0 = np.asarray(before.vertices)
    f0 = np.asarray(before.faces)
    v1 = np.asarray(after.vertices)
    f1 = np.asarray(after.faces)

    keep_before = triangle_mask(v0, f0, sel, mode="outside_strict")
    use_after = ~triangle_mask(v1, f1, sel, mode="outside_strict")

    parts: list[trimesh.Trimesh] = []
    if keep_before.any():
        parts.append(before.submesh([np.where(keep_before)[0]], append=True, repair=False))
    if use_after.any():
        parts.append(after.submesh([np.where(use_after)[0]], append=True, repair=False))
    if not parts:
        return after.copy()
    if len(parts) == 1:
        return repair_trimesh(parts[0])
    merged = trimesh.util.concatenate(parts)
    merged.merge_vertices()
    merged.update_faces(merged.unique_faces())
    return repair_trimesh(merged)