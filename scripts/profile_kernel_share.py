#!/usr/bin/env python3
"""Print fillet, offset, and smooth wall time and kernel share."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

import manifold3d as mf

from agent_cad_library.point_change.mesh_geom import body_count_welded, is_watertight_welded
from agent_cad_library.point_change.op_cache import clear_cache
from agent_cad_library.point_change.ops.registry import run_op
from agent_cad_library.point_change.selection import SelectionSpec
from agent_cad_library.point_change.unchanged import prove_unchanged_region

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from fixtures.mesh_generators import subdivided_sphere, uv_sphere

SEL = SelectionSpec(
    axis_aligned_box=((-3.0, -3.0, 4.0), (3.0, 3.0, 11.0)),
    transition_band_mm=1.0,
)
OPS = (
    ("fillet_region", {"radius_mm": 0.4}),
    ("local_offset", {"thickness_mm": 0.4}),
    ("blend_smooth", {"refine_mm": 1.0}),
)
KERNEL_NAMES = (
    "minkowski_sum",
    "smooth_by_normals",
    "refine_to_length",
    "xor",
    "sub",
    "add",
    "to_manifold",
    "from_manifold",
)


def _mesh(faces: int):
    if faces >= 1_900_000:
        return uv_sphere()
    return subdivided_sphere(faces)


def main() -> int:
    parser = argparse.ArgumentParser(description="Profile kernel share for local edits.")
    parser.add_argument("--faces", type=int, default=50_000, help="Face target. 1900000 or more uses the UV sphere.")
    parser.add_argument("--runs", type=int, default=1)
    args = parser.parse_args()

    import agent_cad_library.point_change.local_edit as local_edit
    import agent_cad_library.point_change.op_cache as op_cache

    times: dict[str, float] = {}

    def wrap(name, fn):
        def inner(*a, **k):
            t0 = time.perf_counter()
            out = fn(*a, **k)
            times[name] = times.get(name, 0.0) + (time.perf_counter() - t0)
            return out

        return inner

    local_edit.to_manifold = wrap("to_manifold", local_edit.to_manifold)
    local_edit.from_manifold = wrap("from_manifold", local_edit.from_manifold)
    op_cache.store = wrap("cache_store", op_cache.store)
    for meth in ("minkowski_sum", "smooth_by_normals", "refine_to_length"):
        setattr(mf.Manifold, meth, wrap(meth, getattr(mf.Manifold, meth)))
    mf.Manifold.__xor__ = wrap("xor", mf.Manifold.__xor__)
    mf.Manifold.__sub__ = wrap("sub", mf.Manifold.__sub__)
    mf.Manifold.__add__ = wrap("add", mf.Manifold.__add__)

    mesh = _mesh(args.faces)
    print(f"faces\t{len(mesh.faces)}")
    print("op\trun\twall_s\tkernel_s\tio_s\tshare\tok")
    failed = False
    for op, params in OPS:
        for run in range(args.runs):
            times.clear()
            os.environ["POINT_CHANGE_CACHE"] = tempfile.mkdtemp(prefix="point-change-profile-")
            clear_cache()
            t0 = time.perf_counter()
            out, _meta = run_op(op, mesh, params, SEL)
            wall = time.perf_counter() - t0
            proof = prove_unchanged_region(mesh, out, SEL)
            ok = bool(
                is_watertight_welded(out)
                and body_count_welded(out) == 1
                and proof["passed"]
                and proof["triangles_checked"] > 0
            )
            kernel = sum(times.get(name, 0.0) for name in KERNEL_NAMES)
            io = times.get("cache_store", 0.0)
            share = (kernel + io) / wall if wall else 0.0
            print(f"{op}\t{run}\t{wall:.3f}\t{kernel:.3f}\t{io:.3f}\t{share:.3f}\t{ok}")
            if not ok:
                failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
