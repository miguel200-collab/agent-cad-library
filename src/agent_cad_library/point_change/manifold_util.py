"""Manifold3d helpers shared by edit ops."""

from __future__ import annotations

import numpy as np
import trimesh


def repair_trimesh(tm: trimesh.Trimesh) -> trimesh.Trimesh:
    out = tm.copy()
    out.merge_vertices()
    out.update_faces(out.unique_faces())
    out.remove_unreferenced_vertices()
    trimesh.repair.fix_normals(out)
    if not out.is_watertight:
        trimesh.repair.fill_holes(out)
    return out


def to_manifold(tm: trimesh.Trimesh, *, repair: bool = True):
    import manifold3d as mf

    work = repair_trimesh(tm) if repair else tm
    v = np.asarray(work.vertices, dtype=np.float32)
    f = np.asarray(work.faces, dtype=np.uint32)
    return mf.Manifold(mf.Mesh(vert_properties=v, tri_verts=f))


def from_manifold(m) -> trimesh.Trimesh:
    g = m.to_mesh()
    verts = np.asarray(g.vert_properties[:, :3], dtype=np.float64)
    faces = np.asarray(g.tri_verts, dtype=np.int64)
    return trimesh.Trimesh(vertices=verts, faces=faces, process=False)


def keep_largest_body(tm: trimesh.Trimesh, *, min_retain_volume: float = 1e-3) -> trimesh.Trimesh:
    parts = tm.split(only_watertight=False)
    if len(parts) <= 1:
        return tm
    primary = max(parts, key=lambda p: abs(p.volume))
    for p in parts:
        if p is not primary and abs(p.volume) > min_retain_volume:
            raise RuntimeError(
                f"Multiple significant bodies ({len(parts)}); largest vol={primary.volume:.4f}"
            )
    return primary


def intersect(a, b):
    """Boolean intersection (manifold3d exposes only +, -, ^)."""
    return a - (a - b)


def cube(min_corner: tuple[float, float, float], max_corner: tuple[float, float, float]):
    import manifold3d as mf

    mn = np.array(min_corner, dtype=np.float64)
    mx = np.array(max_corner, dtype=np.float64)
    size = (mx - mn).astype(np.float64)
    return mf.Manifold.cube(size).translate(mn.astype(np.float64))