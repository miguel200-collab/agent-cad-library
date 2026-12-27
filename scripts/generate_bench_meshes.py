#!/usr/bin/env python3
"""Write procedural benchmark STLs under bench_meshes/ (repo-local, generated)."""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
OUT = REPO / "bench_meshes"


def main() -> int:
    from fixtures.mesh_generators import subdivided_sphere, subdivided_sphere_near

    OUT.mkdir(exist_ok=True)
    subdivided_sphere_near(2_000_000).export(OUT / "sphere_2m.stl")
    subdivided_sphere(5_242_880).export(OUT / "sphere_5_24m.stl")
    print(f"Wrote {OUT}/sphere_2m.stl and sphere_5_24m.stl")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())