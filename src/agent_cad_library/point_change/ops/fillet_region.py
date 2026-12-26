"""Fillet-like rounding via local vertex Laplacian smooth in selection."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.selection import SelectionSpec, triangle_mask


def op_fillet_region(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    radius_mm = float(params.get("radius_mm", 1.0))
    iterations = int(params.get("iterations", max(2, int(radius_mm * 4))))
    strength = float(params.get("strength", min(0.45, radius_mm * 0.12)))

    out = mesh.copy()
    v = out.vertices.copy()
    faces = np.asarray(out.faces)
    inside_faces = triangle_mask(v, faces, sel, mode="inside")
    vert_mask = np.zeros(len(v), dtype=bool)
    for f in faces[inside_faces]:
        vert_mask[f] = True

    # expand one ring
    for _ in range(int(params.get("rings", 1))):
        nxt = vert_mask.copy()
        for f in faces:
            if vert_mask[f].any():
                nxt[f] = True
        vert_mask = nxt

    adj: list[list[int]] = [[] for _ in range(len(v))]
    for a, b, c in faces:
        adj[a].extend([b, c])
        adj[b].extend([a, c])
        adj[c].extend([a, b])

    for _ in range(iterations):
        new_v = v.copy()
        for i in np.where(vert_mask)[0]:
            nbs = adj[i]
            if not nbs:
                continue
            avg = v[nbs].mean(axis=0)
            new_v[i] = v[i] * (1 - strength) + avg * strength
        v = new_v
    out.vertices = v
    trimesh.repair.fix_normals(out)
    return out, {"radius_mm": radius_mm, "iterations": iterations}