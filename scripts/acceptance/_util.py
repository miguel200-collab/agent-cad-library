from __future__ import annotations

from pathlib import Path

import trimesh

from agent_cad_library.point_change.apply import apply_change
from tests.point_change_metrics import symmetric_hausdorff, voxel_iou


def compare_case(
    *,
    name: str,
    input_stl: Path,
    reference_stl: Path,
    change: dict,
    out_dir: Path,
    iou_min: float,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    res = apply_change(input_stl, change, out_dir, align_bed=False)
    got = trimesh.load(res["stl"], force="mesh")
    ref = trimesh.load(reference_stl, force="mesh")
    iou = voxel_iou(got, ref, pitch=0.4)
    hd = symmetric_hausdorff(got, ref, samples=6000)
    passed = bool(res["report_data"].get("passed")) and iou >= iou_min
    return {
        "case": name,
        "iou": iou,
        "hausdorff_mm": hd,
        "volume_delta_mm3": res["report_data"].get("volume_delta_mm3"),
        "passed": passed,
        "compact": res["compact"],
    }