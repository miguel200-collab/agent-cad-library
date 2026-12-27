from __future__ import annotations

import json
from pathlib import Path

from scripts.acceptance._util import compare_case


def run(fixtures: Path) -> dict:
    params_path = fixtures / "params.json"
    if not params_path.exists():
        return {"case": "smooth_neck", "iou": 0.0, "hausdorff_mm": 0.0, "passed": False}
    spec = json.loads(params_path.read_text(encoding="utf-8")).get("smooth_neck")
    if not spec:
        return {"case": "smooth_neck", "iou": 0.0, "hausdorff_mm": 0.0, "passed": False}
    inp = fixtures / spec["input"]
    ref = fixtures / spec["reference"]
    if not inp.exists():
        return {"case": "smooth_neck", "iou": 0.0, "hausdorff_mm": 0.0, "passed": False}
    return compare_case(
        name="smooth_neck",
        input_stl=inp,
        reference_stl=ref,
        change=spec["change"],
        out_dir=fixtures / "_point_change_out/smooth_neck",
        iou_min=float(spec.get("iou_min", 0.95)),
    )
