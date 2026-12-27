"""Apply a change request to a mesh with checks and deterministic exports."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from agent_cad_library.point_change.change_request import (
    normalize_change_request,
    validate_change_request,
)
from agent_cad_library.point_change.checks import report_compact, run_checks, write_report_json
from agent_cad_library.point_change.mesh_geom import triangle_soup, weld_mesh
from agent_cad_library.point_change.mesh_io import (
    align_to_bed,
    file_sha256,
    load_mesh,
    mesh_to_canonical,
    write_3mf_deterministic,
    write_stl_deterministic,
)
from agent_cad_library.point_change.ops.registry import run_op
from agent_cad_library.point_change.preview import write_ghost_preview
from agent_cad_library.point_change.selection import SelectionSpec
from agent_cad_library.point_change.unchanged import prove_unchanged_region
from agent_cad_library.point_change.variants import VariantStore


def _steps(change: dict[str, Any]) -> list[dict[str, Any]]:
    if change.get("ops"):
        return list(change["ops"])
    return [
        {
            "op": change["op"],
            "params": change.get("params", {}),
            "selection": change.get("selection", {}),
        }
    ]


def apply_change(
    mesh_path: str | Path,
    change: dict[str, Any],
    output_dir: str | Path,
    *,
    variant_store: VariantStore | None = None,
    align_bed: bool = True,
) -> dict[str, Any]:
    mesh_path = Path(mesh_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    src_hash = file_sha256(mesh_path)
    change = normalize_change_request(change, source_hash=src_hash)
    validate_change_request(change)
    declared = change.get("source_file_sha256")
    if declared and declared != src_hash:
        raise ValueError(
            f"source_file_sha256 mismatch: request has {declared}, file is {src_hash}"
        )

    before = load_mesh(mesh_path, process=False)
    source_soup = before.metadata.get("source_triangles")
    if source_soup is None:
        source_soup = triangle_soup(before)

    current = before
    step_meta: list[dict[str, Any]] = []
    step_proofs: list[dict[str, Any]] = []
    last_sel = SelectionSpec.from_dict(change.get("selection")).ensure_resolved()
    step_input_soup = source_soup
    for step in _steps(change):
        sel = SelectionSpec.from_dict(step.get("selection", change.get("selection"))).ensure_resolved()
        sel = sel.resolve_face_ids(current)
        last_sel = sel
        current, meta = run_op(step["op"], current, step.get("params", {}), sel)
        current = weld_mesh(current)
        proof = prove_unchanged_region(
            step_input_soup,
            triangle_soup(current),
            sel,
            rigid_regions=meta.get("rigid_regions", []),
        )
        step_proofs.append(proof)
        step_meta.append({"op": step["op"], "meta": meta, "unchanged": proof})
        step_input_soup = triangle_soup(current)

    after_edit = weld_mesh(current)
    # Each step proves against its own input. The report keeps the last proof and the step list.
    unchanged = dict(step_proofs[-1])
    unchanged["steps"] = step_proofs
    unchanged["passed"] = all(p.get("passed") for p in step_proofs)
    rigid_regions = []
    for item in step_meta:
        rigid_regions.extend(item["meta"].get("rigid_regions", []))
    rigid = None
    if rigid_regions:
        rigid = {
            "passed": all(r.get("passed") for r in unchanged.get("rigid_regions", [])),
            "regions": unchanged.get("rigid_regions", []),
        }

    export_mesh = after_edit
    export_transform = np.eye(4)
    if align_bed:
        mn = export_mesh.bounds[0].copy()
        export_mesh = align_to_bed(export_mesh)
        export_transform[:3, 3] = -mn

    report = run_checks(before, after_edit, last_sel, unchanged=unchanged, rigid=rigid)
    report["op"] = change.get("op")
    report["ops"] = [s["op"] for s in _steps(change)]
    report["params"] = change.get("params", {})
    report["source_file_sha256"] = src_hash
    report["note"] = change.get("note")
    report["export_transform_4x4"] = export_transform.tolist()
    report["step_meta"] = step_meta

    stl_path = output_dir / "out.stl"
    threemf_path = output_dir / "out.3mf"
    report_path = output_dir / "report.json"
    preview_path = output_dir / "preview.png"
    v, f = mesh_to_canonical(export_mesh)
    write_stl_deterministic(v, f, stl_path)
    write_3mf_deterministic(v, f, threemf_path)
    write_report_json(report, str(report_path))
    write_ghost_preview(before, export_mesh, preview_path)

    result = {
        "stl": str(stl_path),
        "3mf": str(threemf_path),
        "report": str(report_path),
        "preview": str(preview_path),
        "report_data": report,
        "compact": report_compact(report),
    }

    if variant_store is not None:
        vid = variant_store.record(
            parent_id=change.get("parent_variant_id"),
            source_hash=src_hash,
            change_request=change,
            report=report,
            outputs={"stl": str(stl_path), "3mf": str(threemf_path), "preview": str(preview_path)},
        )
        result["variant_id"] = vid
    return result


def apply_change_request(
    mesh_path: str | Path,
    request_path: str | Path,
    output_dir: str | Path,
    **kwargs: Any,
) -> dict[str, Any]:
    import json

    with open(request_path, encoding="utf-8") as fh:
        doc = json.load(fh)
    return apply_change(mesh_path, doc, output_dir, **kwargs)
