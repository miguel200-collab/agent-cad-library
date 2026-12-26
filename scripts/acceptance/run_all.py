#!/usr/bin/env python3
"""Run five local acceptance cases when PRIVATE_FIXTURES_DIR is set."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.acceptance.case_short_base import run as run_short
from scripts.acceptance.case_rings import run as run_rings
from scripts.acceptance.case_thick_arms import run as run_thick
from scripts.acceptance.case_loop_arms import run as run_loop
from scripts.acceptance.case_smooth_neck import run as run_neck


def main() -> int:
    base = os.environ.get("PRIVATE_FIXTURES_DIR", os.environ.get("POTETO_PRIVATE_FIXTURES"))
    if not base:
        print("SKIP: set PRIVATE_FIXTURES_DIR to uploaded fixture tree")
        return 0
    base = Path(base)
    rows = [
        run_short(base),
        run_rings(base),
        run_thick(base),
        run_loop(base),
        run_neck(base),
    ]
    print("case\tiou\thausdorff_mm\tpassed")
    for r in rows:
        print(f"{r['case']}\t{r['iou']:.4f}\t{r['hausdorff_mm']:.3f}\t{r['passed']}")
    return 0 if all(r["passed"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())