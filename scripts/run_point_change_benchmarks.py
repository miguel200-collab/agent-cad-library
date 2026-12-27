#!/usr/bin/env python3
"""Run point-change benchmarks and write docs/benchmarks_report.json."""

from __future__ import annotations

import cProfile
import io
import json
import os
import pstats
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from agent_cad_library.point_change.mesh_geom import (
    body_count_welded,
    is_watertight_welded,
    weld_mesh,
)
from agent_cad_library.point_change.mesh_io import (
    mesh_to_canonical,
    pack_stl_binary,
    write_3mf_deterministic,
)
from agent_cad_library.point_change.op_cache import clear_cache
from agent_cad_library.point_change.ops.registry import run_op
from agent_cad_library.point_change.selection import SelectionSpec
from agent_cad_library.point_change.unchanged import prove_unchanged_region

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from fixtures.mesh_generators import subdivided_sphere, uv_sphere

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "docs" / "benchmarks_report.json"
SEL = SelectionSpec(
    axis_aligned_box=((-3.0, -3.0, 4.0), (3.0, 3.0, 11.0)),
    transition_band_mm=1.0,
)
OPS = (
    ("fillet_region", {"radius_mm": 0.4}),
    ("local_offset", {"thickness_mm": 0.4}),
    ("boolean", {"mode": "difference", "box": {"min": [-2, -2, 6], "max": [2, 2, 9]}}),
    ("blend_smooth", {"refine_mm": 1.0}),
)


def _profile(fn) -> tuple[float, str]:
    pr = cProfile.Profile()
    t0 = time.perf_counter()
    pr.enable()
    fn()
    pr.disable()
    wall = time.perf_counter() - t0
    stream = io.StringIO()
    pstats.Stats(pr, stream=stream).sort_stats("cumulative").print_stats(20)
    return wall, stream.getvalue()


def floor_microbenchmarks() -> dict:
    mesh = subdivided_sphere(5000)
    verts, faces = mesh_to_canonical(mesh)

    def stl_write():
        pack_stl_binary(verts, faces)

    def threemf_write():
        write_3mf_deterministic(verts, faces, OUT.parent / "_bench_tmp.3mf")

    def hash_read():
        import hashlib

        hashlib.sha256(verts.tobytes()).hexdigest()

    import manifold3d as mf

    solid = mf.Manifold(mf.Mesh64(vert_properties=np.asarray(verts, dtype=np.float64), tri_verts=faces))

    def bool_union():
        # Force evaluation. A Manifold boolean can stay lazy until the mesh is read.
        (solid + solid.translate([1, 0, 0])).volume()

    def sphere_offset():
        solid.minkowski_sum(mf.Manifold.sphere(0.4, 16)).volume()

    rows = {}
    for name, fn in [
        ("stl_pack", stl_write),
        ("3mf_write", threemf_write),
        ("sha256_verts", hash_read),
        ("manifold_union", bool_union),
        ("manifold_minkowski", sphere_offset),
    ]:
        times = []
        for _ in range(3):
            t0 = time.perf_counter()
            fn()
            times.append(time.perf_counter() - t0)
        rows[name] = {"wall_s": round(float(np.median(times)), 4)}
    tmp = OUT.parent / "_bench_tmp.3mf"
    if tmp.exists():
        tmp.unlink()
    return rows


def _check(mesh, out, op: str) -> dict:
    proof = prove_unchanged_region(mesh, out, SEL)
    bodies = body_count_welded(out)
    voids_ok = bodies == 1
    if bodies > 1 and is_watertight_welded(out):
        parts = list(weld_mesh(out).split(only_watertight=False))
        voids_ok = sum(1 for part in parts if part.volume > 0.0) == 1 and all(part.volume != 0.0 for part in parts)
    ok = bool(is_watertight_welded(out) and voids_ok and proof["passed"] and proof["triangles_checked"] > 0)
    if not ok:
        raise RuntimeError(f"{op} failed checks: watertight={is_watertight_welded(out)} bodies={bodies} proof={proof}")
    return {
        "watertight": True,
        "bodies": int(bodies),
        "proof_triangles": int(proof["triangles_checked"]),
        "out_faces": int(len(out.faces)),
    }


def main(quick: bool = False) -> int:
    cache = tempfile.mkdtemp(prefix="point-change-bench-")
    os.environ["POINT_CHANGE_CACHE"] = cache
    clear_cache()
    # Icosphere subdivision jumps by 4. These requests land on 5120, 81920,
    # 327680, and 1310720 faces. 500000 repeats 327680, so it is omitted.
    # The ~2M row is a UV sphere of 1,954,400 faces. The next icosphere is
    # 5,242,880 faces, and a 2,000,000 icosphere request returns 1,310,720.
    sizes = [10_000, 50_000] if quick else [10_000, 50_000, 200_000, 2_000_000]
    op_table = []
    profiles = {}
    meshes = [(subdivided_sphere(target), target) for target in sizes]
    if not quick:
        meshes.append((uv_sphere(), 2_000_000))
    for mesh, target in meshes:
        for op, params in OPS:
            clear_cache()

            def run_one(op=op, params=params, mesh=mesh):
                return run_op(op, mesh, params, SEL)

            t0 = time.perf_counter()
            out, meta = run_one()
            wall = time.perf_counter() - t0
            checks = _check(mesh, out, op)
            row = {
                "triangles": int(len(mesh.faces)),
                "op": op,
                "wall_s": round(wall, 3),
                "kernel": meta.get("kernel"),
                **checks,
            }
            op_table.append(row)
            print(f"{op} {len(mesh.faces)} {wall:.3f}s kernel={meta.get('kernel')}", flush=True)
            if len(mesh.faces) >= 50_000 and op == "fillet_region" and (quick or target == 50_000):
                # Memory clear still reloads the disk entry written by the timed call.
                os.environ["POINT_CHANGE_CACHE"] = tempfile.mkdtemp(prefix="point-change-profile-")
                clear_cache()
                _wall, prof = _profile(lambda: run_op(op, mesh, params, SEL))
                profiles[f"{op}_{len(mesh.faces)}"] = prof
                os.environ["POINT_CHANGE_CACHE"] = cache

    floors = floor_microbenchmarks()
    payload = {
        "op_wall_times": op_table,
        "floor_primitives": floors,
        "profiles": profiles,
        "cache": "disabled by a fresh cache directory and clear_cache before each timed call",
        "note": "See docs/benchmarks.md for ceiling analysis",
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main("--quick" in sys.argv))
