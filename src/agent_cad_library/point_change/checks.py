"""Structured mesh check report after every edit."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import trimesh

from agent_cad_library.point_change.mesh_canonical import mesh_content_hash
from agent_cad_library.point_change.mesh_io import mesh_to_canonical
from agent_cad_library.point_change.selection import SelectionSpec
from agent_cad_library.point_change.unchanged import prove_rigid_region, prove_unchanged_strict

# PLA-like defaults for gram estimate (documented in report).
DEFAULT_DENSITY_G_CM3 = 1.24
DEFAULT_INFILL = 0.15
DEFAULT_SHELL_FACTOR = 0.35


def _min_wall_thickness_mm(tm: trimesh.Trimesh, *, samples: int = 4000, seed: int = 0) -> dict[str, Any]:
    """Ray-cast inward from surface samples; resolution ~ bbox/100."""
    if not tm.is_watertight:
        return {"value_mm": None, "method": "skipped_not_watertight"}
    rng = np.random.default_rng(seed)
    pts, face_idx = trimesh.sample.sample_surface(tm, samples, seed=seed)
    normals = tm.face_normals[face_idx]
    extents = tm.extents
    res = float(max(extents.max() / 100.0, 0.05))
    dists: list[float] = []
    for p, n in zip(pts, normals):
        origins = p.reshape(1, 3) + n.reshape(1, 3) * res * 2
        directions = (-n).reshape(1, 3)
        loc, _, _ = tm.ray.intersects_location(origins, directions, multiple_hits=True)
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
    n = tm.face_normals
    fh = tm.vertices[tm.faces][:, :, 2]
    bed = (n[:, 2] < -0.999) & (fh.max(axis=1) < bed_contact_z_max)
    cos_a = np.cos(np.radians(angle_deg))
    ov = (n[:, 2] < -cos_a - 1e-4) & (~bed)
    total = float(tm.area_faces.sum())
    ov_a = float(tm.area_faces[ov].sum())
    return {
        "angle_deg": angle_deg,
        "bed_contact_z_max_mm": bed_contact_z_max,
        "bed_contact_area_mm2": float(tm.area_faces[bed].sum()),
        "overhang_area_mm2": ov_a,
        "overhang_pct": float(100.0 * ov_a / total) if total > 0 else 0.0,
        "total_area_mm2": total,
    }


def _estimate_grams(volume_mm3: float) -> dict[str, Any]:
    vol_cm3 = volume_mm3 / 1000.0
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
    vb, fb = mesh_to_canonical(before)
    va, fa = mesh_to_canonical(after)

    parts = after.split(only_watertight=False)
    body_count = len(parts)
    _, edge_cnt = np.unique(after.edges_sorted, axis=0, return_counts=True)
    manifold_edges = bool(np.all(edge_cnt == 2)) if len(edge_cnt) else False

    if unchanged is None:
        unchanged = prove_unchanged_strict(vb, fb, va, fa, sel)
    if rigid is None:
        rigid = None

    vol_b = float(abs(before.volume)) if before.is_watertight else float(before.convex_hull.volume)
    vol_a = float(abs(after.volume)) if after.is_watertight else float(after.convex_hull.volume)

    report: dict[str, Any] = {
        "watertight": bool(after.is_watertight),
        "winding_consistent": bool(after.is_winding_consistent),
        "single_body": body_count == 1,
        "body_count": body_count,
        "manifold_edges": manifold_edges,
        "min_wall": _min_wall_thickness_mm(after),
        "overhang": _overhang_report(after, angle_deg=overhang_angle_deg),
        "unchanged_region": unchanged,
        "rigid_region": rigid,
        "bbox_before_mm": np.round(before.bounds, 4).tolist(),
        "bbox_after_mm": np.round(after.bounds, 4).tolist(),
        "volume_before_mm3": round(vol_b, 2),
        "volume_after_mm3": round(vol_a, 2),
        "volume_delta_mm3": round(vol_a - vol_b, 2),
        "mass_before": _estimate_grams(vol_b),
        "mass_after": _estimate_grams(vol_a),
        "content_hash_after": mesh_content_hash(va, fa),
    }
    report["passed"] = (
        report["watertight"]
        and report["single_body"]
        and report["winding_consistent"]
        and unchanged.get("passed", False)
        and (rigid is None or rigid.get("passed", True))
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