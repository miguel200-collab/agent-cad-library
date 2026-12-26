"""Blend/smooth a joint across a Z range (vertex field smoothing)."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh
from scipy.ndimage import gaussian_filter1d

from agent_cad_library.point_change.manifold_util import from_manifold, repair_trimesh, to_manifold
from agent_cad_library.point_change.recipes.shoehorn_blend import blend_shoehorn_neck
from agent_cad_library.point_change.selection import SelectionSpec


def _smoothstep(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0, 1)
    return t * t * t * (10 + t * (-15 + 6 * t))


def op_blend_smooth(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    recipe = params.get("recipe")
    if recipe in ("shoehorn_v3c", "shoehorn_neck_blend"):
        z0 = float(params.get("z0", -49.0))
        z1 = float(params.get("z1", -84.5))
        if z0 > z1:
            z0, z1 = z1, z0
        out = blend_shoehorn_neck(mesh, params)
        eye = np.eye(4).tolist()
        z_hi = float(mesh.bounds[1, 2])
        z_lo = float(mesh.bounds[0, 2])
        return out, {
            "recipe": recipe,
            "z0": z0,
            "z1": z1,
            "rigid_regions": [
                {"selection": {"z_range": {"z_min": z0 + 0.5, "z_max": z_hi + 1}}, "transform_4x4": eye},
                {"selection": {"z_range": {"z_min": z_lo - 1, "z_max": z1 - 0.5}}, "transform_4x4": eye},
            ],
        }

    z0 = float(params.get("z_min", params.get("z0", sel.z_range[0] if sel.z_range else mesh.bounds[0, 2])))
    z1 = float(params.get("z_max", params.get("z1", sel.z_range[1] if sel.z_range else mesh.bounds[1, 2])))
    if z0 > z1:
        z0, z1 = z1, z0
    sigma = float(params.get("gaussian_sigma", 2.5))
    flatten_y = float(params.get("flatten_y_scale", 0.15))

    out = mesh.copy()
    v = out.vertices
    z = v[:, 2]
    in_band = (z >= z0) & (z <= z1)
    if not in_band.any():
        return out, {"z0": z0, "z1": z1}

    t = (z[in_band] - z0) / max(z1 - z0, 1e-6)
    fade = _smoothstep(t) * _smoothstep(1 - t)
    cy = float(np.median(v[:, 1]))
    target_y = cy + (v[in_band, 1] - cy) * (1 - flatten_y * fade)
    smoothed = gaussian_filter1d(target_y, sigma=max(1.0, sigma))
    v[in_band, 1] = smoothed
    out.vertices = v
    out = repair_trimesh(out)
    try:
        out = from_manifold(to_manifold(out))
    except Exception:
        pass
    return out, {"z0": z0, "z1": z1, "sigma": sigma}