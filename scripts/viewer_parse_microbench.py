#!/usr/bin/env python3
"""Standalone microbenchmarks for viewer floor argument (parse / pack bytes)."""

from __future__ import annotations

import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))


def main() -> int:
    import tempfile

    from fixtures.mesh_generators import subdivided_sphere_near

    from agent_cad_library.point_change.mesh_binary import (
        mesh_path_to_binary,
        pack_mesh_binary,
        unpack_mesh_binary,
    )
    from agent_cad_library.point_change.mesh_io import load_mesh, mesh_to_canonical

    rows = []
    for label, tris in [("20k", 20_000), ("327k", 327_680), ("2M-near", 2_000_000)]:
        m = subdivided_sphere_near(tris)
        with tempfile.NamedTemporaryFile(suffix=".stl", delete=False) as fh:
            stl = Path(fh.name)
        m.export(stl)
        raw = stl.read_bytes()
        t0 = time.perf_counter()
        for _ in range(3):
            blob = mesh_path_to_binary(stl)
        pack_ms = (time.perf_counter() - t0) / 3 * 1000
        t1 = time.perf_counter()
        for _ in range(3):
            unpack_mesh_binary(blob)
        unpack_ms = (time.perf_counter() - t1) / 3 * 1000
        v, f = mesh_to_canonical(load_mesh(stl, process=False))
        t2 = time.perf_counter()
        for _ in range(3):
            pack_mesh_binary(v, f)
        pcm_ms = (time.perf_counter() - t2) / 3 * 1000
        stl.unlink(missing_ok=True)
        rows.append(
            {
                "label": label,
                "actual_tris": len(m.faces),
                "stl_bytes": len(raw),
                "pcm_bytes": len(blob),
                "stl_to_pcm_ms": round(pack_ms, 2),
                "pcm_unpack_ms": round(unpack_ms, 2),
                "canonical_pack_ms": round(pcm_ms, 2),
            }
        )
    import json

    print(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())