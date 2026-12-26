#!/usr/bin/env python3
"""Generate synthetic example meshes and preview PNGs for docs/CI."""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))

from fixtures.mesh_generators import bottle_opener_like, ring_opener_like, shoehorn_like  # noqa: E402

from agent_cad_library.point_change.apply import apply_change  # noqa: E402

OUT = REPO / "tests" / "fixtures" / "generated"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cases = [
        (
            "bottle_opener_like.stl",
            bottle_opener_like(),
            {
                "schema_version": 1,
                "op": "cut_slab",
                "params": {"keep_below_z": 6, "keep_above_z": 14, "shift_mm": 8},
                "selection": {"z_range": {"z_min": 6, "z_max": 14}, "transition_band_mm": 1.0},
            },
        ),
        (
            "ring_opener_like.stl",
            ring_opener_like(),
            {
                "schema_version": 1,
                "op": "fillet_region",
                "params": {"radius_mm": 0.8},
                "selection": {"axis_aligned_box": {"min": [0, -30, 0], "max": [70, 20, 8]}},
            },
        ),
        (
            "shoehorn_like.stl",
            shoehorn_like(),
            {
                "schema_version": 1,
                "op": "mirror",
                "params": {"plane_normal": [1, 0, 0], "union_mirrored_half": False},
                "selection": {},
            },
        ),
    ]
    for stl_name, mesh, change in cases:
        base = OUT / stl_name.replace(".stl", "")
        base.mkdir(exist_ok=True)
        mesh.export(base / "in.stl")
        apply_change(base / "in.stl", change, base / "out", align_bed=True)
    print(f"generated examples under {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())