from __future__ import annotations

from pathlib import Path

from scripts.acceptance._util import compare_case


def run(fixtures: Path) -> dict:
    inp = fixtures / "opener/opener_v3/v3b_wide_tape.stl"
    ref = fixtures / "opener/opener_v3/opener_v3c_short_base.stl"
    if not inp.exists():
        return {"case": "short_base", "iou": 0.0, "hausdorff_mm": 0.0, "passed": False}
    change = {
        "schema_version": 1,
        "op": "cut_slab",
        "params": {"keep_below_z": 8, "keep_above_z": 19, "shift_mm": 12},
        "selection": {"z_range": {"z_min": 8, "z_max": 19}, "transition_band_mm": 1.0},
        "note": "v3c short base",
    }
    return compare_case(
        name="short_base",
        input_stl=inp,
        reference_stl=ref,
        change=change,
        out_dir=fixtures / "_point_change_out/short_base",
        iou_min=0.999,
    )