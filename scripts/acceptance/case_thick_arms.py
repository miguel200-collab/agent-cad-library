from __future__ import annotations

from pathlib import Path

from scripts.acceptance._util import compare_case


def run(fixtures: Path) -> dict:
    inp = fixtures / "adaptive/adaptive_opener_v2/source/28mm_opener.stl"
    ref = fixtures / "thick/adaptive_opener_v2/adaptive_opener_v3_thick_arms.stl"
    if not inp.exists():
        return {"case": "thick_arms", "iou": 0.0, "hausdorff_mm": 0.0, "passed": False}
    change = {
        "schema_version": 1,
        "op": "add_ring",
        "params": {
            "recipe": "adaptive_opener_thick_arms",
            "inner_w": 24,
            "inner_l": 28,
            "wall": 5.5,
        },
        "selection": {},
        "note": "adaptive opener v3 thick arms",
    }
    return compare_case(
        name="thick_arms",
        input_stl=inp,
        reference_stl=ref,
        change=change,
        out_dir=fixtures / "_point_change_out/thick_arms",
        iou_min=0.95,
    )