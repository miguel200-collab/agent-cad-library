"""Point-change engine tests on generated meshes."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import trimesh
from fixtures.mesh_generators import bottle_opener_like, ring_opener_like, shoehorn_like

from agent_cad_library.point_change.apply import apply_change
from agent_cad_library.point_change.change_request import validate_change_request
from agent_cad_library.point_change.checks import _overhang_report
from agent_cad_library.point_change.mesh_geom import (
    body_count_welded,
    is_watertight_welded,
    signed_volume_mm3,
    weld_mesh,
)
from agent_cad_library.point_change.mesh_io import file_sha256, load_mesh
from agent_cad_library.point_change.ops.registry import OP_REGISTRY, run_op
from agent_cad_library.point_change.selection import PartCardSelectionError, SelectionSpec
from agent_cad_library.point_change.unchanged import prove_unchanged_region
from agent_cad_library.point_change.variants import VariantStore

pytestmark = pytest.mark.timeout(180)

OP_CASES = {
    "cut_slab": (
        bottle_opener_like,
        {"keep_below_z": 6, "keep_above_z": 14, "shift_mm": 8},
        SelectionSpec(z_range=(6, 14), transition_band_mm=1.0),
    ),
    "local_offset": (
        bottle_opener_like,
        {"thickness_mm": 0.4},
        SelectionSpec(z_range=(10, 20), transition_band_mm=1.0),
    ),
    "blend_smooth": (
        bottle_opener_like,
        {"iterations": 4, "strength": 0.3},
        SelectionSpec(z_range=(10, 20), transition_band_mm=1.0),
    ),
    "add_ring": (
        ring_opener_like,
        {"center": [10, -20, 3], "major_radius_mm": 6, "tube_radius_mm": 1.2},
        SelectionSpec(axis_aligned_box=((0, -30, 0), (20, -8, 8)), transition_band_mm=2.0),
    ),
    "fillet_region": (
        bottle_opener_like,
        {"radius_mm": 0.6, "iterations": 3},
        SelectionSpec(z_range=(10, 20), transition_band_mm=1.0),
    ),
    "mirror": (
        shoehorn_like,
        {"plane_normal": [1, 0, 0], "union_mirrored_half": False},
        SelectionSpec(z_range=(-100, 100), transition_band_mm=0.0),
    ),
    "loft": (
        bottle_opener_like,
        {
            "union": True,
            "rings": [
                [[18, 68, 36], [26, 68, 36], [26, 76, 36], [18, 76, 36]],
                [[18, 68, 42], [26, 68, 42], [26, 76, 42], [18, 76, 42]],
            ],
        },
        SelectionSpec(axis_aligned_box=((14, 64, 34), (30, 80, 44)), transition_band_mm=2.0),
    ),
    "extrude": (
        bottle_opener_like,
        {"polygon_xy": [[18, 68], [26, 68], [26, 76], [18, 76]], "z0": 36, "z1": 42, "union": True},
        SelectionSpec(axis_aligned_box=((14, 64, 34), (30, 80, 44)), transition_band_mm=2.0),
    ),
    "boolean": (
        bottle_opener_like,
        {"mode": "difference", "box": {"min": [22, 42, 26], "max": [28, 48, 30]}},
        SelectionSpec(axis_aligned_box=((20, 40, 24), (30, 50, 32)), transition_band_mm=1.0),
    ),
}


@pytest.mark.parametrize("op", sorted(OP_CASES))
def test_each_op_changes_geometry_and_stays_printable(op: str):
    factory, params, sel = OP_CASES[op]
    mesh = weld_mesh(factory())
    before_vol = abs(signed_volume_mm3(mesh))
    before_ext = mesh.extents.copy()
    out, _meta = run_op(op, mesh, params, sel)
    out = weld_mesh(out)
    assert is_watertight_welded(out)
    assert body_count_welded(out) == 1
    assert out.is_winding_consistent
    after_vol = abs(signed_volume_mm3(out))
    if op == "mirror":
        assert after_vol == pytest.approx(before_vol, rel=1e-4)
        assert out.extents == pytest.approx(before_ext, rel=1e-4)
    else:
        assert after_vol != pytest.approx(before_vol, rel=1e-6)
    proof = prove_unchanged_region(mesh, out, sel, rigid_regions=_meta.get("rigid_regions"))
    assert proof["triangles_checked"] > 0
    assert proof["passed"]


def test_apply_deterministic_stl_3mf(tmp_path: Path):
    stl = tmp_path / "in.stl"
    bottle_opener_like().export(stl)
    change = {
        "schema_version": 1,
        "op": "cut_slab",
        "params": {"keep_below_z": 6, "keep_above_z": 14, "shift_mm": 8},
        "selection": {"z_range": {"z_min": 6, "z_max": 14}, "transition_band_mm": 1.0},
        "note": "test",
    }
    apply_change(stl, change, tmp_path / "run1", align_bed=False)
    apply_change(stl, change, tmp_path / "run2", align_bed=False)
    assert (tmp_path / "run1" / "out.stl").read_bytes() == (tmp_path / "run2" / "out.stl").read_bytes()
    assert (tmp_path / "run1" / "out.3mf").read_bytes() == (tmp_path / "run2" / "out.3mf").read_bytes()


def test_welded_volume_is_signed_not_hull(tmp_path: Path):
    mesh = bottle_opener_like()
    stl = tmp_path / "in.stl"
    mesh.export(stl)
    loaded = load_mesh(stl)
    assert abs(signed_volume_mm3(loaded)) == pytest.approx(154000.0, rel=1e-4)
    assert abs(loaded.convex_hull.volume) != pytest.approx(154000.0, rel=1e-3)


def test_unchanged_proof_fails_on_empty_selection_and_outside_box(tmp_path: Path):
    mesh = bottle_opener_like()
    stl = tmp_path / "in.stl"
    mesh.export(stl)
    before = load_mesh(stl)
    sel = SelectionSpec(z_range=(10, 20), transition_band_mm=0.5)
    after, meta = run_op(
        "local_offset",
        before,
        {"thickness_mm": 0.4},
        sel,
    )
    baseline = prove_unchanged_region(before, after, sel, rigid_regions=meta.get("rigid_regions"))
    assert baseline["passed"]
    assert baseline["triangles_checked"] > 0

    empty = prove_unchanged_region(before, after, SelectionSpec())
    assert empty["passed"] is False
    assert empty["triangles_checked"] == 0

    # Vertex 0 of the welded bottle sits on the pad, outside the Z selection.
    assert before.vertices[0, 2] < 9.0
    mutated = after.copy()
    mutated.vertices[0] += [0.2, 0, 0]
    bad = prove_unchanged_region(before, mutated, sel)
    assert bad["passed"] is False

    box = trimesh.creation.box([4, 4, 3]).apply_translation([80, 80, 1.5])
    boxed = trimesh.util.concatenate([after, box])
    boxed_proof = prove_unchanged_region(before, boxed, sel)
    assert boxed_proof["passed"] is False


def test_variant_replay_byte_identical(tmp_path: Path):
    stl = tmp_path / "root.stl"
    bottle_opener_like().export(stl)
    store = VariantStore(tmp_path / "variants")
    change = {
        "schema_version": 1,
        "op": "fillet_region",
        "params": {"radius_mm": 0.5, "iterations": 2},
        "selection": {"z_range": {"z_min": 10, "z_max": 20}, "transition_band_mm": 1.0},
    }
    out = apply_change(stl, change, tmp_path / "out", variant_store=store, align_bed=True)
    assert out["report_data"]["passed"]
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


def test_oriented_box_selects_rotated_region():
    sel = SelectionSpec.from_dict(
        {
            "oriented_box": {
                "center": [0, 0, 0],
                "half_extents": [1, 2, 3],
                "axes": [[0, 1, 0], [-1, 0, 0], [0, 0, 1]],
            }
        }
    )
    from agent_cad_library.point_change.selection import vertex_inside_mask

    pts = np.array([[0.0, 0.0, 0.0], [1.5, 0.0, 0.0], [0.0, 1.5, 0.0]])
    mask = vertex_inside_mask(pts, sel)
    assert mask.tolist() == [True, True, False]


def test_source_hash_mismatch_raises(tmp_path: Path):
    stl = tmp_path / "in.stl"
    bottle_opener_like().export(stl)
    change = {
        "schema_version": 1,
        "source_file_sha256": "0" * 64,
        "op": "mirror",
        "params": {"plane_normal": [1, 0, 0]},
        "selection": {"z_range": {"z_min": -100, "z_max": 100}},
    }
    with pytest.raises(ValueError, match="source_file_sha256"):
        apply_change(stl, change, tmp_path / "o", align_bed=False)
    assert file_sha256(stl) != "0" * 64


def test_overhang_excludes_bed_contact():
    box = trimesh.creation.box([10, 10, 4]).apply_translation([0, 0, 2])
    report = _overhang_report(box, angle_deg=45.0, bed_contact_z_max=0.05)
    assert report["bed_contact_area_mm2"] == pytest.approx(100.0, rel=1e-3)
    assert report["overhang_area_mm2"] == pytest.approx(0.0, abs=1e-6)


def test_check_report_and_preview_exist(tmp_path: Path):
    stl = tmp_path / "in.stl"
    shoehorn_like().export(stl)
    change = {
        "schema_version": 1,
        "op": "mirror",
        "params": {"plane_normal": [0, 1, 0], "union_mirrored_half": False},
        "selection": {"z_range": {"z_min": -100, "z_max": 100}},
    }
    res = apply_change(stl, change, tmp_path / "o", align_bed=False)
    report = json.loads(Path(res["report"]).read_text())
    assert report["passed"] is True
    assert report["watertight"] is True
    assert report["volume_method"] == "signed_divergence_after_weld"
    assert Path(res["preview"]).stat().st_size > 1000


def test_registry_covers_generic_ops():
    assert set(OP_CASES) <= set(OP_REGISTRY)
