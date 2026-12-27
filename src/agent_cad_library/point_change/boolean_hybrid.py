"""Boolean that restores original triangles outside the selection and band."""

from __future__ import annotations

import numpy as np
import trimesh

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold
from agent_cad_library.point_change.mesh_geom import weld_mesh
from agent_cad_library.point_change.selection import SelectionSpec, triangle_mask


def _kept_mask(
    base: trimesh.Trimesh,
    tool: trimesh.Trimesh,
    selection: SelectionSpec | None,
    pad_mm: float,
) -> np.ndarray:
    if selection is not None and not selection.is_empty():
        return triangle_mask(base.vertices, base.faces, selection, mode="outside_strict")
    tris = np.asarray(base.vertices)[np.asarray(base.faces)]
    mn = np.asarray(tool.bounds[0], dtype=np.float64) - pad_mm
    mx = np.asarray(tool.bounds[1], dtype=np.float64) + pad_mm
    overlap = np.all(tris.max(axis=1) >= mn, axis=1) & np.all(tris.min(axis=1) <= mx, axis=1)
    return ~overlap


def _manifold_boolean(base: trimesh.Trimesh, tool: trimesh.Trimesh, mode: str) -> trimesh.Trimesh:
    left = to_manifold(base)
    right = to_manifold(tool)
    if mode == "union":
        solid = left + right
    elif mode == "difference":
        solid = left - right
    elif mode == "intersection":
        solid = left ^ right
    else:
        raise ValueError(f"unknown boolean mode '{mode}'")
    return weld_mesh(from_manifold(solid))


def hybrid_boolean(
    base: trimesh.Trimesh,
    tool: trimesh.Trimesh,
    *,
    mode: str = "union",
    selection: SelectionSpec | None = None,
    pad_mm: float = 1.0,
) -> trimesh.Trimesh:
    """Manifold boolean, then put back original triangles outside the editable region."""
    if selection is not None and not selection.is_empty():
        from agent_cad_library.point_change.local_edit import run_local_kernel

        tool_m = to_manifold(weld_mesh(tool))

        def edit_piece(piece, box):
            if mode == "union":
                edited = piece + tool_m
            elif mode == "difference":
                edited = piece - tool_m
            elif mode == "intersection":
                edited = piece ^ tool_m
            else:
                raise ValueError(f"unknown boolean mode '{mode}'")
            if box is not None:
                edited = edited ^ box
            return edited

        try:
            return run_local_kernel(base, selection, edit_piece)
        except RuntimeError as exc:
            message = str(exc)
            if "seam" not in message and "imprint" not in message:
                raise
            # The local stitch needs the original seam on the kernel surface.
            # When the boolean moves that seam, restore the whole-mesh result.
            edited = _manifold_boolean(weld_mesh(base), weld_mesh(tool), mode)
            return restore_outside(base, edited, selection, pad_mm=pad_mm, tool=tool)
    result = _manifold_boolean(weld_mesh(base), weld_mesh(tool), mode)
    return restore_outside(base, result, selection, pad_mm=pad_mm, tool=tool)


def restore_outside(
    base: trimesh.Trimesh,
    result: trimesh.Trimesh,
    selection: SelectionSpec | None,
    *,
    pad_mm: float = 1.0,
    tool: trimesh.Trimesh | None = None,
) -> trimesh.Trimesh:
    """Put original triangles back wherever the kernel result left the selection."""
    from agent_cad_library.point_change.seam_restore import restore_kernel_mesh

    base_w = weld_mesh(base)
    result_w = weld_mesh(result)
    if tool is None:
        tool = result_w
    kept_mask = _kept_mask(base_w, weld_mesh(tool), selection, pad_mm)
    return restore_kernel_mesh(base_w, result_w, kept_mask, selection)
