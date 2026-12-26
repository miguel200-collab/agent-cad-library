"""Poteto point-and-change engine tests on generated meshes."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import trimesh

from agent_cad_library.point_change.apply import apply_change
from agent_cad_library.point_change.change_request import validate_change_request
from agent_cad_library.point_change.selection import PartCardSelectionError, SelectionSpec
from agent_cad_library.point_change.mesh_io import load_mesh, write_stl_deterministic
from agent_cad_library.point_change.mesh_io import mesh_to_canonical
from agent_cad_library.point_change.ops.registry import OP_REGISTRY, run_op
from agent_cad_library.point_change.unchanged import prove_unchanged_strict
from agent_cad_library.point_change.variants import VariantStore
from fixtures.mesh_generators import bottle_opener_like, ring_opener_like, shoehorn_like

pytestmark = pytest.mark.timeout(120)


@pytest.mark.parametrize("op", sorted(OP_REGISTRY))
def test_each_op_runs(op: str, tmp_path: Path):
    mesh = bottle_opener_like()
    stl = tmp_path / "in.stl"
    mesh.export(stl)
    params: dict = {
        "cut_slab": {"keep_below_z": 6, "keep_above_z": 14, "shift_mm": 6},
        "local_offset": {"thickness_mm": 0.8},
        "blend_smooth": {"z0": 8, "z1": 16, "dz": 1.0, "x_count": 40},
        "add_ring": {"recipe": "adaptive_opener_rings"},
        "fillet_region": {"radius_mm": 0.6},
        "mirror": {"plane_normal": [1, 0, 0], "union_mirrored_half": True},
    }[op]
    sel = SelectionSpec(z_range=(8, 16), transition_band_mm=1.0)
    if op == "add_ring":
        mesh = ring_opener_like()
        mesh.export(stl)
        sel = SelectionSpec()
    out, _meta = run_op(op, mesh, params, sel)
    assert len(out.faces) > 0


def test_apply_deterministic_stl_3mf(tmp_path: Path):
    stl = tmp_path / "in.stl"
    bottle_opener_like().export(stl)
    change = {
        "schema_version": 1,
        "op": "cut_slab",
        "params": {"keep_below_z": 6, "keep_above_z": 14, "shift_mm": 6},
        "selection": {"z_range": {"z_min": 6, "z_max": 14}, "transition_band_mm": 1.0},
        "note": "test",
    }
    o1 = tmp_path / "run1"
    o2 = tmp_path / "run2"
    apply_change(stl, change, o1)
    apply_change(stl, change, o2)
    assert (o1 / "out.stl").read_bytes() == (o2 / "out.stl").read_bytes()
    assert (o1 / "out.3mf").read_bytes() == (o2 / "out.3mf").read_bytes()


def test_unchanged_region_and_mutant_caught(tmp_path: Path):
    mesh = bottle_opener_like()
    stl = tmp_path / "in.stl"
    mesh.export(stl)
    sel = SelectionSpec(z_range=(10, 20), transition_band_mm=0.5)
    before = load_mesh(stl)
    after, _ = run_op(
        "cut_slab",
        before,
        {"keep_below_z": 6, "keep_above_z": 22, "shift_mm": 5},
        sel,
    )
    vb, fb = mesh_to_canonical(before)
    va, fa = mesh_to_canonical(after)
    rep = prove_unchanged_strict(vb, fb, va, fa, sel)
    assert rep.get("samples", 0) > 0 or rep.get("triangles_in_strict_outside", 0) > 0

    mutated = after.copy()
    mutated.vertices[0] += [0.2, 0, 0]
    vm, fm = mesh_to_canonical(mutated)
    bad = prove_unchanged_strict(vb, fb, vm, fm, sel)
    assert not bad["passed"]


def test_variant_replay_byte_identical(tmp_path: Path):
    stl = tmp_path / "root.stl"
    bottle_opener_like().export(stl)
    store = VariantStore(tmp_path / "variants")
    change = {
        "schema_version": 1,
        "op": "fillet_region",
        "params": {"radius_mm": 0.5},
        "selection": {"axis_aligned_box": {"min": [0, 0, 0], "max": [60, 100, 30]}},
    }
    out = apply_change(stl, change, tmp_path / "out", variant_store=store)
    vid = out["variant_id"]
    ref_bytes = (tmp_path / "out" / "out.stl").read_bytes()
    replayed = store.replay(vid, tmp_out=tmp_path / "replay", mesh_loader=lambda _h: stl)
    assert replayed == ref_bytes


def test_selection_schema_accepts_future_part_reference():
    doc = {
        "schema_version": 1,
        "op": "mirror",
        "params": {},
        "selection": {
            "part": "left_arm",
            "card_hash": "a" * 64,
            "transition_band_mm": 1.0,
        },
    }
    validate_change_request(doc)
    sel = SelectionSpec.from_dict(doc["selection"])
    assert sel.part_name == "left_arm"
    with pytest.raises(PartCardSelectionError):
        sel.ensure_resolved()


def test_check_report_and_preview_exist(tmp_path: Path):
    stl = tmp_path / "in.stl"
    shoehorn_like().export(stl)
    change = {
        "schema_version": 1,
        "op": "mirror",
        "params": {"plane_normal": [0, 1, 0], "union_mirrored_half": False},
        "selection": {},
    }
    res = apply_change(stl, change, tmp_path / "o")
    report = json.loads(Path(res["report"]).read_text())
    assert "watertight" in report
    assert "overhang" in report
    assert Path(res["preview"]).stat().st_size > 1000