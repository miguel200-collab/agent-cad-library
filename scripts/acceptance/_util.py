from __future__ import annotations

import json
from pathlib import Path

import trimesh

from agent_cad_library.point_change.apply import apply_change
from tests.point_change_metrics import symmetric_hausdorff, voxel_iou


def _resolve_tool_paths(change: dict, fixtures: Path) -> dict:
    """Turn a relative tool_path into a path under the fixture directory."""
    resolved = json.loads(json.dumps(change))

    def walk(node):
        if isinstance(node, dict):
            tool = node.get("tool_path")
            if isinstance(tool, str) and tool and not Path(tool).is_absolute():
                node["tool_path"] = str((fixtures / tool).resolve())
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(resolved)
    return resolved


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
    fixtures = input_stl.parent
    # params.json stores input paths relative to the fixture root, which may be
    # above the input file's directory.
    for parent in [input_stl.parent, *input_stl.parents]:
        if (parent / "params.json").exists():
            fixtures = parent
            break
    change = _resolve_tool_paths(change, fixtures)
    res = apply_change(input_stl, change, out_dir, align_bed=True)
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