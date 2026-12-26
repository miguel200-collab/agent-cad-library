"""Prove unchanged regions and rigid transforms after an edit."""

from __future__ import annotations

from typing import Any

import numpy as np

from agent_cad_library.point_change.selection import SelectionSpec, triangle_mask  # noqa: F401 used in prove_*


def _sample_outside_points(
    vertices: np.ndarray,
    faces: np.ndarray,
    sel: SelectionSpec,
    *,
    exclude_faces: np.ndarray | None = None,
    samples_per_face: int = 1,
    seed: int = 0,
) -> np.ndarray:
    strict = triangle_mask(vertices, faces, sel, mode="outside_strict")
    if exclude_faces is not None:
        strict &= ~exclude_faces
    idx = np.where(strict)[0]
    if len(idx) == 0:
        return np.zeros((0, 3))
    rng = np.random.default_rng(seed)
    pts = []
    for fi in idx:
        tri = vertices[faces[fi]]
        for _ in range(samples_per_face):
            u, v = rng.random(2)
            if u + v > 1:
                u, v = 1 - u, 1 - v
            w = 1 - u - v
            pts.append(u * tri[0] + v * tri[1] + w * tri[2])
    return np.asarray(pts, dtype=np.float64)


def prove_unchanged_byte_identity(
    verts_before: np.ndarray,
    faces_before: np.ndarray,
    verts_after: np.ndarray,
    faces_after: np.ndarray,
    sel: SelectionSpec,
) -> dict[str, Any]:
    """Triangles with all vertices outside selection band must match float32 bytes by sorted-vertex key."""
    from agent_cad_library.point_change.mesh_canonical import float32_bytes_equal, max_vertex_deviation

    strict = triangle_mask(verts_before, faces_before, sel, mode="outside_strict")
    idx = np.where(strict)[0]
    if len(idx) == 0:
        return {"passed": True, "triangles_checked": 0, "method": "byte_identity"}

    def tri_key(v, f, fi):
        tri = v[f[fi]].astype(np.float32)
        order = np.lexsort((tri[:, 2], tri[:, 1], tri[:, 0]))
        return tri[order].tobytes()

    after_map: dict[bytes, list] = {}
    for fi in range(len(faces_after)):
        after_map.setdefault(tri_key(verts_after, faces_after, fi), []).append(fi)

    mismatched = 0
    max_dev = 0.0
    for fi in idx:
        key = tri_key(verts_before, faces_before, fi)
        vb = verts_before[faces_before[fi]].astype(np.float32)
        matches = after_map.get(key)
        if not matches:
            mismatched += 1
            continue
        if not any(float32_bytes_equal(vb.reshape(-1, 3), verts_after[faces_after[mj]].astype(np.float32)) for mj in matches):
            mismatched += 1
    passed = mismatched == 0
    return {
        "passed": passed,
        "triangles_checked": int(len(idx)),
        "triangles_mismatched": int(mismatched),
        "max_vertex_deviation_mm": float(max_dev),
        "method": "byte_identity",
    }


def prove_unchanged_strict(
    verts_before: np.ndarray,
    faces_before: np.ndarray,
    verts_after: np.ndarray,
    faces_after: np.ndarray,
    sel: SelectionSpec,
    *,
    exclude_rigid_from: SelectionSpec | None = None,
    atol_mm: float = 1e-5,
) -> dict[str, Any]:
    """Sample strict-outside surface on before; closest point on after must match within atol."""
    import trimesh

    exclude = None
    if exclude_rigid_from is not None:
        exclude = triangle_mask(verts_before, faces_before, exclude_rigid_from, mode="inside")
    pts = _sample_outside_points(
        verts_before, faces_before, sel, exclude_faces=exclude, samples_per_face=2, seed=0
    )
    if len(pts) == 0:
        return {"passed": True, "samples": 0, "method": "surface_sample"}

    tm_after = trimesh.Trimesh(
        vertices=np.asarray(verts_after, dtype=np.float64),
        faces=np.asarray(faces_after, dtype=np.int64),
        process=False,
    )
    _ok, dist, _ = trimesh.proximity.closest_point(tm_after, pts)
    max_dev = float(np.max(dist))
    passed = max_dev <= atol_mm
    strict_count = int(triangle_mask(verts_before, faces_before, sel, mode="outside_strict").sum())
    return {
        "passed": passed,
        "triangles_in_strict_outside": strict_count,
        "samples": int(len(pts)),
        "max_surface_deviation_mm": max_dev,
        "target_max_mm": atol_mm,
        "transition_band_mm": sel.transition_band_mm,
        "method": "surface_sample_closest_point",
    }


def prove_rigid_region(
    verts_before: np.ndarray,
    faces_before: np.ndarray,
    verts_after: np.ndarray,
    faces_after: np.ndarray,
    sel: SelectionSpec,
    transform_4x4: np.ndarray,
    *,
    atol_mm: float = 1e-5,
) -> dict[str, Any]:
    """Sample rigid-region surface on before, transform, compare to after."""
    import trimesh

    inside = triangle_mask(verts_before, faces_before, sel, mode="inside")
    if not inside.any():
        return {"passed": True, "samples": 0, "note": "empty rigid selection"}

    pts = []
    for fi in np.where(inside)[0][:500]:
        tri = verts_before[faces_before[fi]]
        pts.append(tri.mean(axis=0))
    pts = np.asarray(pts, dtype=np.float64)
    T = np.asarray(transform_4x4, dtype=np.float64)
    p_h = np.c_[pts, np.ones(len(pts))]
    expected = (T @ p_h.T).T[:, :3]

    tm_after = trimesh.Trimesh(
        vertices=np.asarray(verts_after, dtype=np.float64),
        faces=np.asarray(faces_after, dtype=np.int64),
        process=False,
    )
    _ok, dist, _ = trimesh.proximity.closest_point(tm_after, expected)
    max_dev = float(np.max(dist))
    return {
        "passed": max_dev <= atol_mm,
        "samples": int(len(pts)),
        "max_surface_deviation_mm": max_dev,
        "target_max_mm": atol_mm,
    }