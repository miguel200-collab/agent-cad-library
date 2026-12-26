from __future__ import annotations

from pathlib import Path

from scripts.acceptance._util import compare_case


def run(fixtures: Path) -> dict:
    inp = fixtures / "shoehorn/shoehorn_v3/shoehorn_v3b.stl"
    ref = fixtures / "shoehorn/shoehorn_v3/shoehorn_v3c.stl"
    if not inp.exists():
        return {"case": "smooth_neck", "iou": 0.0, "hausdorff_mm": 0.0, "passed": False}
    change = {
        "schema_version": 1,
        "op": "blend_smooth",
        "params": {
            "recipe": "shoehorn_v3c",
            "z0": -49.0,
            "z1": -84.5,
            "envelope_kmax": 4.0,
        },
        "selection": {"z_range": {"z_min": -84.5, "z_max": -49.0}, "transition_band_mm": 2.0},
        "note": "shoehorn v3c neck blend",
    }
    return compare_case(
        name="smooth_neck",
        input_stl=inp,
        reference_stl=ref,
        change=change,
        out_dir=fixtures / "_point_change_out/smooth_neck",
        iou_min=0.95,
    )