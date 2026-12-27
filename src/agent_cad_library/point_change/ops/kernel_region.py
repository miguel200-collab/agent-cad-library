"""Clip a selection to a solid and run manifold offset or smooth on that piece."""

from __future__ import annotations

import manifold3d as mf
import numpy as np
import trimesh

from agent_cad_library.point_change.boolean_hybrid import restore_outside
from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold
from agent_cad_library.point_change.mesh_geom import weld_mesh
from agent_cad_library.point_change.selection import SelectionSpec, triangle_mask


def selection_clip_box(mesh: trimesh.Trimesh, sel: SelectionSpec) -> tuple[np.ndarray, np.ndarray]:
    """Axis-aligned box covering the selection plus its transition band."""
    band = float(sel.transition_band_mm)
    bounds = np.asarray(mesh.bounds, dtype=np.float64)
    mn = bounds[0] - band
    mx = bounds[1] + band
    if sel.axis_aligned_box is not None:
        mn = np.asarray(sel.axis_aligned_box[0], dtype=np.float64) - band
        mx = np.asarray(sel.axis_aligned_box[1], dtype=np.float64) + band
    elif sel.z_range is not None:
        z0, z1 = sel.z_range
        if z0 > z1:
            z0, z1 = z1, z0
        mn = bounds[0].copy()
        mx = bounds[1].copy()
        mn[2] = z0 - band
        mx[2] = z1 + band
        mn[:2] -= band
        mx[:2] += band
    elif sel.face_ids:
        hit = triangle_mask(mesh.vertices, mesh.faces, sel, mode="inside")
        if hit.any():
            pts = np.asarray(mesh.vertices)[np.asarray(mesh.faces)[hit]].reshape(-1, 3)
            mn = pts.min(axis=0) - band
            mx = pts.max(axis=0) + band
    if np.any(mx <= mn):
        raise ValueError("selection clip box is empty")
    return mn, mx


def _box_solid(mn: np.ndarray, mx: np.ndarray):
    size = (mx - mn).astype(np.float64)
    return mf.Manifold.cube(size).translate(mn.astype(np.float64))


def clip_selection(mesh: trimesh.Trimesh, sel: SelectionSpec) -> tuple[trimesh.Trimesh, np.ndarray, np.ndarray]:
    mn, mx = selection_clip_box(mesh, sel)
    solid = to_manifold(weld_mesh(mesh))
    piece = solid ^ _box_solid(mn, mx)
    if piece.is_empty():
        raise RuntimeError("selection clip produced an empty solid")
    return weld_mesh(from_manifold(piece)), mn, mx


def offset_selection(
    mesh: trimesh.Trimesh,
    sel: SelectionSpec,
    radius_mm: float,
) -> trimesh.Trimesh:
    """Grow the clipped selection by a sphere and union it back."""
    if radius_mm <= 0:
        raise ValueError("offset radius must be positive")
    from agent_cad_library.point_change.local_edit import run_local_kernel

    sphere = mf.Manifold.sphere(float(radius_mm), 16)

    def edit_piece(piece, box):
        grown = piece.minkowski_sum(sphere)
        if box is not None:
            grown = grown ^ box
        return grown

    return run_local_kernel(mesh, sel, edit_piece)


def smooth_selection(
    mesh: trimesh.Trimesh,
    sel: SelectionSpec,
    *,
    refine_mm: float,
) -> trimesh.Trimesh:
    """Smooth the clipped selection with manifold normals, then union it back."""
    from agent_cad_library.point_change.local_edit import run_local_kernel

    def edit_piece(piece, box):
        smoothed = piece.smooth_by_normals().refine_to_length(float(refine_mm))
        if box is not None:
            smoothed = smoothed ^ box
        return smoothed

    return run_local_kernel(mesh, sel, edit_piece)
