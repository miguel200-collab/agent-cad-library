"""Mesh comparison metrics for acceptance scripts."""

from __future__ import annotations

import numpy as np
import trimesh


def symmetric_hausdorff(a: trimesh.Trimesh, b: trimesh.Trimesh, *, samples: int = 8000, seed: int = 0) -> float:
    """Symmetric Hausdorff distance from surface samples to the other mesh."""
    pa, _ = trimesh.sample.sample_surface(a, samples, seed=seed)
    pb, _ = trimesh.sample.sample_surface(b, samples, seed=seed + 1)
    _ca, da, _ta = b.nearest.on_surface(pa)
    _cb, db, _tb = a.nearest.on_surface(pb)
    return float(max(float(da.max()), float(db.max())))


def voxel_iou(a: trimesh.Trimesh, b: trimesh.Trimesh, *, pitch: float = 0.4) -> float:
    mn = np.minimum(a.bounds[0], b.bounds[0])
    mx = np.maximum(a.bounds[1], b.bounds[1])
    extent = float(np.max(mx - mn))
    pitch = max(pitch, extent / 200.0)
    va = a.voxelized(pitch)
    vb = b.voxelized(pitch)
    try:
        va = va.fill()
        vb = vb.fill()
    except ValueError:
        return 0.0
    # Align both voxel grids to shared origin
    shape = tuple(
        int(np.ceil((mx[i] - mn[i]) / pitch)) + 2 for i in range(3)
    )
    grid_a = np.zeros(shape, dtype=bool)
    grid_b = np.zeros(shape, dtype=bool)

    def stamp(grid, vox):
        idx = np.round((vox.points - mn) / pitch).astype(int)
        valid = np.all((idx >= 0) & (idx < np.array(shape)), axis=1)
        idx = idx[valid]
        if len(idx) == 0:
            return
        grid[tuple(idx.T)] = True

    stamp(grid_a, va)
    stamp(grid_b, vb)
    inter = int(np.logical_and(grid_a, grid_b).sum())
    union = int(np.logical_or(grid_a, grid_b).sum())
    return float(inter / union) if union else 0.0