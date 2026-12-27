from __future__ import annotations

import json
from pathlib import Path

from scripts.acceptance._util import compare_case


def run(fixtures: Path) -> dict:
    params_path = fixtures / "params.json"
    if not params_path.exists():
        return {"case": "short_base", "iou": 0.0, "hausdorff_mm": 0.0, "passed": False}
    spec = json.loads(params_path.read_text(encoding="utf-8")).get("short_base")
    if not spec:
        return {"case": "short_base", "iou": 0.0, "hausdorff_mm": 0.0, "passed": False}
    inp = fixtures / spec["input"]
    ref = fixtures / spec["reference"]
    if not inp.exists():
        return {"case": "short_base", "iou": 0.0, "hausdorff_mm": 0.0, "passed": False}
    return compare_case(
        name="short_base",
        input_stl=inp,
        reference_stl=ref,
        change=spec["change"],
        out_dir=fixtures / "_point_change_out/short_base",
        iou_min=float(spec.get("iou_min", 0.999)),
    )
