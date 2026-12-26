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
from agent_cad_library.point_change.unchanged import (
    prove_rigid_region,
    prove_unchanged_byte_identity,
    prove_unchanged_strict,
)
from agent_cad_library.point_change.variants import VariantStore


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

    before = load_mesh(mesh_path, process=False)
    sel = SelectionSpec.from_dict(change.get("selection")).ensure_resolved()
    after, op_meta = run_op(change["op"], before, change.get("params", {}), sel)
    if align_bed:
        after = align_to_bed(after)

    vb, fb = mesh_to_canonical(before)
    va, fa = mesh_to_canonical(after)
    rigid = None
    exclude_mask = None
    rigid_parts: list[dict] = []

    from agent_cad_library.point_change.selection import triangle_mask

    for reg in op_meta.get("rigid_regions", []):
        rsel = SelectionSpec.from_dict(reg.get("selection"))
        T = np.array(reg["transform_4x4"], dtype=np.float64)
        rigid_parts.append(prove_rigid_region(vb, fb, va, fa, rsel, T))
        inside = triangle_mask(vb, fb, rsel, mode="inside")
        exclude_mask = inside if exclude_mask is None else (exclude_mask | inside)

    if rigid_parts:
        rigid = {
            "passed": all(p.get("passed") for p in rigid_parts),
            "regions": rigid_parts,
        }

    if op_meta.get("in_place"):
        unchanged = prove_unchanged_byte_identity(vb, fb, va, fa, sel)
    else:
        unchanged = prove_unchanged_strict(vb, fb, va, fa, sel, exclude_faces=exclude_mask)

    report = run_checks(before, after, sel, unchanged=unchanged, rigid=rigid)
    report["op"] = change["op"]
    report["params"] = change.get("params", {})
    report["source_file_sha256"] = src_hash
    report["note"] = change.get("note")

    stl_path = output_dir / "out.stl"
    threemf_path = output_dir / "out.3mf"
    report_path = output_dir / "report.json"
    preview_path = output_dir / "preview.png"
    v, f = mesh_to_canonical(after)
    write_stl_deterministic(v, f, stl_path)
    write_3mf_deterministic(v, f, threemf_path)
    write_report_json(report, str(report_path))
    write_ghost_preview(before, after, preview_path)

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