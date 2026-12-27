"""Shared helpers for vertex-moving ops that must pin the unchanged region."""

from __future__ import annotations

import numpy as np
import trimesh
from scipy import sparse

from agent_cad_library.point_change.mesh_geom import weld_mesh
from agent_cad_library.point_change.selection import (
    SelectionSpec,
    triangle_mask,
    vertex_inside_mask,
)


def movable_vertex_mask(mesh: trimesh.Trimesh, sel: SelectionSpec) -> np.ndarray:
    """Move vertices of triangles that meet the selection or band. Pin strict-outside triangles."""
    if sel.is_empty() and not sel.face_ids:
        return np.ones(len(mesh.vertices), dtype=bool)
    faces = np.asarray(mesh.faces)
    strict = triangle_mask(np.asarray(mesh.vertices), faces, sel, mode="outside_strict")
    pinned = np.zeros(len(mesh.vertices), dtype=bool)
    if strict.any():
        pinned[faces[strict].ravel()] = True
    movable = np.zeros(len(mesh.vertices), dtype=bool)
    hit = ~strict
    if hit.any():
        movable[faces[hit].ravel()] = True
    movable &= ~pinned
    return movable


def falloff_weights(mesh: trimesh.Trimesh, sel: SelectionSpec) -> np.ndarray:
    """1 inside the selection, linear fade across the band, 0 outside."""
    v = np.asarray(mesh.vertices, dtype=np.float64)
    inside = vertex_inside_mask(v, sel, band=0.0)
    band_mask = movable_vertex_mask(mesh, sel)
    w = np.zeros(len(v), dtype=np.float64)
    w[inside] = 1.0
    fade = band_mask & ~inside
    if fade.any() and sel.transition_band_mm > 0:
        # Approximate distance to the selection by shrinking the band test.
        band = float(sel.transition_band_mm)
        for i in np.where(fade)[0]:
            # Binary search the smallest expansion that still contains the vertex.
            lo, hi = 0.0, band
            for _ in range(8):
                mid = 0.5 * (lo + hi)
                if vertex_inside_mask(v[i : i + 1], sel, band=mid)[0]:
                    hi = mid
                else:
                    lo = mid
            w[i] = max(0.0, 1.0 - hi / band)
    if sel.face_ids and not (
        sel.z_range or sel.axis_aligned_box or sel.oriented_box or sel.plane
    ):
        w[band_mask] = 1.0
    return w


def adjacency_matrix(mesh: trimesh.Trimesh) -> sparse.csr_matrix:
    faces = np.asarray(mesh.faces, dtype=np.int64)
    n = len(mesh.vertices)
    i = np.concatenate([faces[:, 0], faces[:, 1], faces[:, 1], faces[:, 2], faces[:, 2], faces[:, 0]])
    j = np.concatenate([faces[:, 1], faces[:, 0], faces[:, 2], faces[:, 1], faces[:, 0], faces[:, 2]])
    data = np.ones(len(i), dtype=np.float64)
    a = sparse.coo_matrix((data, (i, j)), shape=(n, n)).tocsr()
    a.data[:] = 1.0
    a.sum_duplicates()
    a.data[:] = 1.0
    return a


def laplacian_smooth(
    mesh: trimesh.Trimesh,
    mask: np.ndarray,
    *,
    iterations: int,
    strength: float,
) -> trimesh.Trimesh:
    out = weld_mesh(mesh)
    v = np.asarray(out.vertices, dtype=np.float64).copy()
    adj = adjacency_matrix(out)
    deg = np.asarray(adj.sum(axis=1)).ravel()
    deg[deg == 0] = 1.0
    idx = np.where(mask)[0]
    for _ in range(max(0, iterations)):
        avg = adj @ v
        avg = avg / deg[:, None]
        v[idx] = v[idx] * (1.0 - strength) + avg[idx] * strength
    out.vertices = v
    return out
