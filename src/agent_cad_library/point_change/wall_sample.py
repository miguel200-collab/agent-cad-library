"""Local wall thickness sample at a surface point (for viewer hover)."""

from __future__ import annotations

import numpy as np
import trimesh


def wall_thickness_at_point(
    mesh: trimesh.Trimesh,
    point: np.ndarray,
    outward_normal: np.ndarray,
    *,
    resolution_mm: float | None = None,
) -> dict[str, float | str | None]:
    """Inward ray from a surface hit; return thickness between entry and second hit."""
    if not mesh.is_watertight:
        return {"value_mm": None, "method": "skipped_not_watertight"}
    extents = mesh.extents
    res = float(resolution_mm or max(extents.max() / 100.0, 0.05))
    n = np.asarray(outward_normal, dtype=np.float64)
    n = n / max(np.linalg.norm(n), 1e-12)
    p = np.asarray(point, dtype=np.float64)
    origins = p.reshape(1, 3) + n.reshape(1, 3) * res * 2
    directions = (-n).reshape(1, 3)
    loc, _, _ = mesh.ray.intersects_location(origins, directions, multiple_hits=True)
    if len(loc) < 2:
        return {"value_mm": None, "method": "inward_ray_pair", "resolution_mm": res}
    d = float(np.linalg.norm(loc[1] - loc[0]))
    if d <= res:
        return {"value_mm": None, "method": "inward_ray_pair", "resolution_mm": res}
    return {"value_mm": round(d, 4), "method": "inward_ray_pair", "resolution_mm": res}