"""Clip a selection to a solid and run manifold offset or smooth on that piece."""

from __future__ import annotations

import manifold3d as mf
import numpy as np
import trimesh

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
    elif sel.face_ids or sel.face_triangles:
        # The editable patch is the selection plus its band. Large neighbor
        # triangles can extend past the selected-face AABB, and clipping the
        # kernel to that smaller box drops seam vertices.
        editable = ~triangle_mask(mesh.vertices, mesh.faces, sel, mode="outside_strict")
        if editable.any():
            pts = np.asarray(mesh.vertices)[np.asarray(mesh.faces)[editable]].reshape(-1, 3)
            mn = pts.min(axis=0) - band
            mx = pts.max(axis=0) + band
    if np.any(mx <= mn):
        raise ValueError("selection clip box is empty")
    return mn, mx


def _box_solid(mn: np.ndarray, mx: np.ndarray):
    size = (mx - mn).astype(np.float64)
    return mf.Manifold.cube(size).translate(mn.astype(np.float64))


def _face_ids_clip_solid(mesh: trimesh.Trimesh, sel: SelectionSpec):
    """Solid covering selected triangles expanded by the transition band."""
    band = max(float(sel.transition_band_mm), 1e-3)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    verts = np.asarray(mesh.vertices, dtype=np.float64)
    if sel.face_triangles:
        tris = [np.asarray(tri, dtype=np.float64) for tri in sel.face_triangles]
    else:
        ids = [int(i) for i in sel.face_ids if 0 <= int(i) < len(faces)]
        tris = [verts[faces[i]] for i in ids]
    if not tris:
        raise ValueError("selection clip box is empty")
    sphere = mf.Manifold.sphere(band, 12)
    tool = None
    for tri in tris:
        hull = None
        for pt in tri:
            piece = sphere.translate(np.asarray(pt, dtype=np.float64))
            hull = piece if hull is None else hull + piece
        hull = hull.hull()
        tool = hull if tool is None else tool + hull
    return tool


def selection_clip_solid(mesh: trimesh.Trimesh, sel: SelectionSpec):
    """Clip volume for a selection. face_ids use a triangle band, not a loose AABB."""
    geometric = (
        sel.axis_aligned_box is not None
        or sel.oriented_box is not None
        or sel.plane is not None
        or sel.z_range is not None
    )
    if sel.face_ids and not geometric:
        return _face_ids_clip_solid(mesh, sel)
    mn, mx = selection_clip_box(mesh, sel)
    return _box_solid(mn, mx)


def clip_selection(mesh: trimesh.Trimesh, sel: SelectionSpec):
    tool = selection_clip_solid(mesh, sel)
    solid = to_manifold(weld_mesh(mesh))
    piece = solid ^ tool
    if piece.is_empty():
        raise RuntimeError("selection clip produced an empty solid")
    return weld_mesh(from_manifold(piece)), tool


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

    face_patch = bool(sel.face_ids or sel.face_triangles) and not (
        sel.axis_aligned_box or sel.oriented_box or sel.plane or sel.z_range
    )

    def edit_piece(piece, box):
        smoothed = piece.smooth_by_normals()
        if face_patch:
            # A face-id clip is the triangle band. Refining first and then
            # cutting that band left the clip face on the kernel.
            if box is not None:
                smoothed = smoothed ^ box
            return smoothed.refine_to_length(float(refine_mm))
        smoothed = smoothed.refine_to_length(float(refine_mm))
        if box is not None:
            smoothed = smoothed ^ box
        return smoothed

    return run_local_kernel(mesh, sel, edit_piece)
