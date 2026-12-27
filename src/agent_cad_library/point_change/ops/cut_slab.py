"""Cut or shorten by removing a slab and joining the kept halves."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.mesh_geom import (
    boundary_loops,
    clip_keep,
    weld_mesh,
    zipper_loops,
)
from agent_cad_library.point_change.selection import SelectionSpec


def _pair_loops(mesh_a: trimesh.Trimesh, mesh_b: trimesh.Trimesh) -> list[tuple[list[int], list[int]]]:
    loops_a = boundary_loops(mesh_a)
    loops_b = boundary_loops(mesh_b)
    if not loops_a or not loops_b:
        raise RuntimeError("cut_slab produced no boundary loop to join")
    used: set[int] = set()
    pairs: list[tuple[list[int], list[int]]] = []
    for la in loops_a:
        ca = mesh_a.vertices[la].mean(axis=0)
        best = None
        best_d = 1e18
        for j, lb in enumerate(loops_b):
            if j in used:
                continue
            d = float(np.linalg.norm(ca - mesh_b.vertices[lb].mean(axis=0)))
            if d < best_d:
                best_d = d
                best = j
        if best is None:
            raise RuntimeError("cut_slab could not pair boundary loops")
        used.add(best)
        pairs.append((la, loops_b[best]))
    return pairs


def op_cut_slab(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    keep_below = float(params["keep_below_z"])
    keep_above = float(params["keep_above_z"])
    shift_mm = float(params.get("shift_mm", keep_above - keep_below))
    gap = float(params.get("join_gap_mm", min(1.0, max(0.25, sel.transition_band_mm))))

    work = weld_mesh(mesh)
    bottom = clip_keep(work, [0.0, 0.0, keep_below - gap], [0.0, 0.0, -1.0])
    upper = clip_keep(work, [0.0, 0.0, keep_above + gap], [0.0, 0.0, 1.0])
    upper.apply_translation([0.0, 0.0, -shift_mm])

    vb = np.asarray(bottom.vertices, dtype=np.float64)
    vu = np.asarray(upper.vertices, dtype=np.float64)
    verts = np.vstack([vb, vu])
    faces = [list(map(int, f)) for f in bottom.faces]
    faces.extend([[int(a) + len(vb), int(b) + len(vb), int(c) + len(vb)] for a, b, c in upper.faces])
    for la, lb in _pair_loops(bottom, upper):
        faces.extend(zipper_loops(verts, la, [i + len(vb) for i in lb]))

    out = trimesh.Trimesh(vertices=verts, faces=np.asarray(faces, dtype=np.int64), process=False)
    out = weld_mesh(out)
    trimesh.repair.fix_normals(out)

    rigid_t = np.eye(4)
    rigid_t[2, 3] = -shift_mm
    z_hi = float(work.bounds[1, 2]) + 1.0
    meta = {
        "shift_mm": shift_mm,
        "join_gap_mm": gap,
        "rigid_regions": [
            {
                "selection": {"z_range": {"z_min": keep_above + gap, "z_max": z_hi}},
                "transform_4x4": rigid_t.tolist(),
            }
        ],
    }
    return out, meta