from __future__ import annotations

from pathlib import Path

from scripts.acceptance._util import compare_case


def run(fixtures: Path) -> dict:
    inp = fixtures / "adaptive/adaptive_opener_v2/source/28mm_opener.stl"
    ref = fixtures / "loop/adaptive_opener_v2/adaptive_opener_v4_loop_arms.stl"
    if not inp.exists():
        return {"case": "loop_arms", "iou": 0.0, "hausdorff_mm": 0.0, "passed": False}
    change = {
        "schema_version": 1,
        "op": "add_ring",
        "params": {
            "recipe": "adaptive_opener_loop_arms",
            "inner_w": 24,
            "inner_l": 28,
            "wall": 5.5,
        },
        "selection": {},
        "note": "adaptive opener v4 loop arms",
    }
    return compare_case(
        name="loop_arms",
        input_stl=inp,
        reference_stl=ref,
        change=change,
        out_dir=fixtures / "_point_change_out/loop_arms",
        iou_min=0.95,
    )