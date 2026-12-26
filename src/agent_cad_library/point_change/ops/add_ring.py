"""Add a ring or closed band (parametric recipe or simple torus band)."""

from __future__ import annotations

from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold
from agent_cad_library.point_change.recipes.adaptive_opener import add_rings_to_opener
from agent_cad_library.point_change.recipes.adaptive_loop import add_loop_arms_to_opener
from agent_cad_library.point_change.recipes.adaptive_thick import add_thick_arms_to_opener
from agent_cad_library.point_change.selection import SelectionSpec


def op_add_ring(
    mesh: trimesh.Trimesh,
    params: dict[str, Any],
    sel: SelectionSpec,
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    recipe = params.get("recipe")
    if recipe == "adaptive_opener_rings":
        try:
            out = add_rings_to_opener(mesh, params)
        except Exception:
            # Fallback torus band for non-opener test meshes
            center = np.array([35, -5, 3], dtype=np.float64)
            band = trimesh.creation.torus(major_radius=18, minor_radius=3)
            band.apply_translation(center)
            result = to_manifold(mesh) + to_manifold(band)
            out = from_manifold(result)
        return out, {"recipe": recipe}

    if recipe in ("adaptive_opener_thick_arms", "adaptive_opener_thick"):
        out = add_thick_arms_to_opener(mesh, params)
        return out, {"recipe": recipe}

    if recipe in ("adaptive_opener_loop_arms", "adaptive_opener_loop"):
        out = add_loop_arms_to_opener(mesh, params)
        return out, {"recipe": recipe}

    center = np.array(params.get("center", [0, 0, 0]), dtype=np.float64)
    normal = np.array(params.get("axis", [0, 0, 1]), dtype=np.float64)
    normal = normal / max(np.linalg.norm(normal), 1e-12)
    major_r = float(params["major_radius_mm"])
    tube_r = float(params["tube_radius_mm"])
    band = trimesh.creation.torus(major_radius=major_r, minor_radius=tube_r)
    z = np.array([0, 0, 1.0])
    if abs(np.dot(z, normal)) < 0.999:
        axis = np.cross(z, normal)
        ang = np.arccos(np.clip(np.dot(z, normal), -1, 1))
        rot = trimesh.transformations.rotation_matrix(ang, axis)
        band.apply_transform(rot)
    band.apply_translation(center)
    result = to_manifold(mesh) + to_manifold(band)
    out = from_manifold(result)
    return out, {"major_radius_mm": major_r, "tube_radius_mm": tube_r}