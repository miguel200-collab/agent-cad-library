"""CLI: point-change apply | replay | list | diff | bench."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from agent_cad_library.point_change.apply import apply_change, apply_change_request
from agent_cad_library.point_change.variants import VariantStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="point-change", description="Point-and-change mesh edits")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_apply = sub.add_parser("apply", help="Apply a change request JSON to a mesh")
    p_apply.add_argument("mesh")
    p_apply.add_argument("request")
    p_apply.add_argument("-o", "--output", required=True)
    p_apply.add_argument("--variant-store", default=None)

    p_list = sub.add_parser("list", help="List variants in store")
    p_list.add_argument("store")
    p_rep = sub.add_parser("replay", help="Replay variant chain")
    p_rep.add_argument("store")
    p_rep.add_argument("variant_id")
    p_rep.add_argument("--mesh", required=True, help="Path resolver: root STL for source hash")
    p_rep.add_argument("-o", "--output")

    p_diff = sub.add_parser("diff", help="Diff two variant records")
    p_diff.add_argument("store")
    p_diff.add_argument("a")
    p_diff.add_argument("b")

    p_bench = sub.add_parser("bench", help="Run benchmark suite")
    p_bench.add_argument("--quick", action="store_true")

    p_view = sub.add_parser("view", help="Local web viewer for mesh picking and edits")
    p_view.add_argument("mesh")
    p_view.add_argument("--host", default="127.0.0.1")
    p_view.add_argument("--port", type=int, default=8765)
    p_view.add_argument("--variant-store", default=None)

    args = parser.parse_args(argv)

    if args.cmd == "apply":
        store = VariantStore(args.variant_store) if args.variant_store else None
        if args.request.endswith(".json"):
            res = apply_change_request(args.mesh, args.request, args.output, variant_store=store)
        else:
            res = apply_change(args.mesh, json.loads(args.request), args.output, variant_store=store)
        print(res["compact"])
        return 0 if res["report_data"].get("passed") else 1

    if args.cmd == "list":
        idx = VariantStore(args.store).list_variants()
        print(json.dumps(idx, indent=2))
        return 0

    if args.cmd == "diff":
        d = VariantStore(args.store).diff_variants(args.a, args.b)
        print(json.dumps(d, indent=2))
        return 0

    if args.cmd == "replay":
        store = VariantStore(args.store)
        out = Path(args.output or ".")
        out.mkdir(parents=True, exist_ok=True)

        def loader(_hash: str) -> Path:
            return Path(args.mesh)

        data = store.replay(args.variant_id, tmp_out=out / "_replay_tmp", mesh_loader=loader)
        (out / "replayed.stl").write_bytes(data)
        print(str(out / "replayed.stl"))
        return 0

    if args.cmd == "bench":
        from scripts.run_point_change_benchmarks import main as bench_main

        return bench_main(quick=args.quick)

    if args.cmd == "view":
        from agent_cad_library.point_change.viewer_server import serve_viewer

        serve_viewer(
            args.mesh,
            host=args.host,
            port=args.port,
            variant_store=args.variant_store,
        )
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())