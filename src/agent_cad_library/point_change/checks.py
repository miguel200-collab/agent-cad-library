"""Structured mesh check report after every edit."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.mesh_canonical import mesh_content_hash
from agent_cad_library.point_change.mesh_geom import (
    body_count_welded,
    is_watertight_welded,
    signed_volume_mm3,
    weld_mesh,
)
from agent_cad_library.point_change.mesh_io import mesh_to_canonical
from agent_cad_library.point_change.selection import SelectionSpec
from agent_cad_library.point_change.unchanged import prove_unchanged_region

DEFAULT_DENSITY_G_CM3 = 1.24
DEFAULT_INFILL = 0.15
DEFAULT_SHELL_FACTOR = 0.35


def _min_wall_thickness_mm(tm: trimesh.Trimesh, *, samples: int = 4000, seed: int = 0) -> dict[str, Any]:
    """Ray-cast inward from surface samples; resolution ~ bbox/100."""
    welded = weld_mesh(tm)
    if not is_watertight_welded(welded):
        return {"value_mm": None, "method": "skipped_not_watertight"}
    pts, face_idx = trimesh.sample.sample_surface(welded, samples, seed=seed)
    normals = welded.face_normals[face_idx]
    extents = welded.extents
    res = float(max(float(extents.max()) / 100.0, 0.05))
    dists: list[float] = []
    for p, n in zip(pts, normals):
        origins = p.reshape(1, 3) + n.reshape(1, 3) * res * 2
        directions = (-n).reshape(1, 3)
        loc, _, _ = welded.ray.intersects_location(origins, directions, multiple_hits=True)
        if len(loc) < 2:
            continue
        d = float(np.linalg.norm(loc[1] - loc[0]))
        if d > res:
            dists.append(d)
    val = float(min(dists)) if dists else None
    return {
        "value_mm": val,
        "method": "inward_ray_pair",
        "resolution_mm": res,
        "samples": samples,
    }


def _overhang_report(
    tm: trimesh.Trimesh,
    *,
    angle_deg: float = 45.0,
    bed_contact_z_max: float = 0.05,
) -> dict[str, Any]:
    welded = weld_mesh(tm)
    n = welded.face_normals
    fh = welded.vertices[welded.faces][:, :, 2]
    bed = (n[:, 2] < -0.999) & (fh.max(axis=1) < bed_contact_z_max)
    cos_a = np.cos(np.radians(angle_deg))
    ov = (n[:, 2] < -cos_a - 1e-4) & (~bed)
    total = float(welded.area_faces.sum())
    ov_a = float(welded.area_faces[ov].sum())
    return {
        "angle_deg": angle_deg,
        "bed_contact_z_max_mm": bed_contact_z_max,
        "bed_contact_area_mm2": float(welded.area_faces[bed].sum()),
        "overhang_area_mm2": ov_a,
        "overhang_pct": float(100.0 * ov_a / total) if total > 0 else 0.0,
        "total_area_mm2": total,
    }


def _estimate_grams(volume_mm3: float) -> dict[str, Any]:
    vol_cm3 = abs(volume_mm3) / 1000.0
    solid_g = vol_cm3 * DEFAULT_DENSITY_G_CM3
    eff = DEFAULT_INFILL * (1 - DEFAULT_SHELL_FACTOR) + DEFAULT_SHELL_FACTOR
    return {
        "pla_solid_g": round(solid_g, 2),
        "pla_estimated_print_g": round(solid_g * eff, 2),
        "density_g_cm3": DEFAULT_DENSITY_G_CM3,
        "infill": DEFAULT_INFILL,
        "shell_factor": DEFAULT_SHELL_FACTOR,
    }


def run_checks(
    before: trimesh.Trimesh,
    after: trimesh.Trimesh,
    sel: SelectionSpec,
    *,
    unchanged: dict[str, Any] | None = None,
    rigid: dict[str, Any] | None = None,
    overhang_angle_deg: float = 45.0,
) -> dict[str, Any]:
    before_w = weld_mesh(before)
    after_w = weld_mesh(after)
    va, fa = mesh_to_canonical(after_w)

    if unchanged is None:
        unchanged = prove_unchanged_region(before_w, after_w, sel)

    vol_b = abs(signed_volume_mm3(before_w))
    vol_a = abs(signed_volume_mm3(after_w))
    watertight = is_watertight_welded(after_w)
    bodies = body_count_welded(after_w)
    winding = bool(after_w.is_winding_consistent)

    report: dict[str, Any] = {
        "watertight": watertight,
        "winding_consistent": winding,
        "single_body": bodies == 1,
        "body_count": bodies,
        "manifold_edges": watertight,
        "min_wall": _min_wall_thickness_mm(after_w),
        "overhang": _overhang_report(after_w, angle_deg=overhang_angle_deg),
        "unchanged_region": unchanged,
        "rigid_region": rigid,
        "bbox_before_mm": np.round(before_w.bounds, 4).tolist(),
        "bbox_after_mm": np.round(after_w.bounds, 4).tolist(),
        "volume_before_mm3": round(vol_b, 2),
        "volume_after_mm3": round(vol_a, 2),
        "volume_delta_mm3": round(vol_a - vol_b, 2),
        "mass_before": _estimate_grams(vol_b),
        "mass_after": _estimate_grams(vol_a),
        "content_hash_after": mesh_content_hash(va, fa),
        "volume_method": "signed_divergence_after_weld",
        "watertight_method": "welded_edge_count",
    }
    report["passed"] = (
        report["watertight"]
        and report["single_body"]
        and report["winding_consistent"]
        and bool(unchanged.get("passed", False))
        and (rigid is None or bool(rigid.get("passed", True)))
    )
    return report


def report_compact(report: dict[str, Any]) -> str:
    bits = [
        f"ok={report.get('passed')}",
        f"wt={report.get('watertight')}",
        f"bodies={report.get('body_count')}",
        f"vol={report.get('volume_after_mm3')}",
        f"unchanged={report.get('unchanged_region', {}).get('passed')}",
        f"rigid={report.get('rigid_region', {}).get('passed') if report.get('rigid_region') else 'n/a'}",
        f"overhang%={report.get('overhang', {}).get('overhang_pct', 0):.1f}",
    ]
    return " ".join(bits)


def write_report_json(report: dict[str, Any], path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
