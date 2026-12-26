#!/usr/bin/env python3
"""Run point-change benchmarks and write docs/benchmarks_report.json."""

from __future__ import annotations

import cProfile
import io
import json
import pstats
import sys
import time
from pathlib import Path

import numpy as np

from agent_cad_library.point_change.mesh_io import (
    mesh_to_canonical,
    pack_stl_binary,
    write_3mf_deterministic,
)
from agent_cad_library.point_change.ops.registry import run_op
from agent_cad_library.point_change.selection import SelectionSpec

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from fixtures.mesh_generators import subdivided_sphere

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "docs" / "benchmarks_report.json"


def _profile(fn) -> tuple[float, str]:
    pr = cProfile.Profile()
    t0 = time.perf_counter()
    pr.enable()
    fn()
    pr.disable()
    wall = time.perf_counter() - t0
    s = io.StringIO()
    pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(15)
    return wall, s.getvalue()


def floor_microbenchmarks() -> dict:
    m = subdivided_sphere(5000)
    v, f = mesh_to_canonical(m)

    def stl_write():
        pack_stl_binary(v, f)

    def threemf_write():
        write_3mf_deterministic(v, f, OUT.parent / "_bench_tmp.3mf")

    def hash_read():
        import hashlib

        hashlib.sha256(v.tobytes()).hexdigest()

    import manifold3d as mf

    man = mf.Manifold(mf.Mesh(vert_properties=v, tri_verts=f))

    def bool_union():
        man + man.translate([1, 0, 0])

    rows = {}
    for name, fn in [
        ("stl_pack", stl_write),
        ("3mf_write", threemf_write),
        ("sha256_verts", hash_read),
        ("manifold_union", bool_union),
    ]:
        times = []
        for _ in range(3):
            t0 = time.perf_counter()
            fn()
            times.append(time.perf_counter() - t0)
        rows[name] = {"wall_s": round(float(np.median(times)), 4)}
    return rows


def main(quick: bool = False) -> int:
    sizes = [10_000, 50_000] if quick else [10_000, 50_000, 200_000, 500_000]
    op_table = []
    profiles = {}
    for target in sizes:
        m = subdivided_sphere(target)
        sel = SelectionSpec(
            axis_aligned_box=((float(m.bounds[0, 0]), -5, float(m.bounds[0, 2])), (float(m.bounds[1, 0]), 5, float(m.bounds[1, 2]))),
            transition_band_mm=1.0,
        )

        def run_fillet():
            run_op("fillet_region", m, {"radius_mm": 0.4, "iterations": 2}, sel)

        wall, prof = _profile(run_fillet)
        op_table.append({"triangles": len(m.faces), "op": "fillet_region", "wall_s": round(wall, 3)})
        profiles[f"fillet_{len(m.faces)}"] = prof

    floors = floor_microbenchmarks()
    payload = {
        "op_wall_times": op_table,
        "floor_primitives": floors,
        "profiles": profiles,
        "note": "See docs/benchmarks.md for ceiling analysis",
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main("--quick" in sys.argv))