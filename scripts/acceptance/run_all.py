#!/usr/bin/env python3
"""Run the five acceptance cases and print IoU, Hausdorff, and volume."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.acceptance.case_loop_arms import run as run_loop
from scripts.acceptance.case_rings import run as run_rings
from scripts.acceptance.case_short_base import run as run_short
from scripts.acceptance.case_smooth_neck import run as run_neck
from scripts.acceptance.case_thick_arms import run as run_thick


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local acceptance cases.")
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=None,
        help="Directory with params.json, input meshes, references, and tools.",
    )
    args = parser.parse_args()
    base = args.fixtures
    if base is None:
        env = os.environ.get("PRIVATE_FIXTURES_DIR")
        if not env:
            print("Set --fixtures DIR to the acceptance fixture tree.", file=sys.stderr)
            return 2
        base = Path(env)
    if not (base / "params.json").exists():
        print(f"Missing {base / 'params.json'}", file=sys.stderr)
        return 2
    rows = [
        run_short(base),
        run_rings(base),
        run_thick(base),
        run_loop(base),
        run_neck(base),
    ]
    print("case\tiou\thausdorff_mm\tvolume_delta_mm3\tpassed")
    for row in rows:
        volume = row.get("volume_delta_mm3")
        volume_text = "" if volume is None else f"{float(volume):.2f}"
        print(
            f"{row['case']}\t{row['iou']:.4f}\t{row['hausdorff_mm']:.3f}\t{volume_text}\t{row['passed']}"
        )
    return 0 if all(row["passed"] for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
