"""Point-change engine tests on generated meshes."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import trimesh
from fixtures.mesh_generators import bottle_opener_like, ring_opener_like, shoehorn_like

from agent_cad_library.point_change.apply import apply_change
from agent_cad_library.point_change.change_request import (
    expand_change_request,
    validate_change_request,
)
from agent_cad_library.point_change.checks import _overhang_report
from agent_cad_library.point_change.mesh_geom import (
    body_count_welded,
    is_watertight_welded,
    signed_volume_mm3,
    weld_mesh,
)
from agent_cad_library.point_change.mesh_io import file_sha256, load_mesh
from agent_cad_library.point_change.op_cache import STATS, clear_cache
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
    assert set(OP_CASES) | {"clip"} <= set(OP_REGISTRY)


def test_z_range_smooth_does_not_keep_the_closing_cap():
    mesh = weld_mesh(shoehorn_like())
    sel = SelectionSpec(z_range=(0.0, 4.0), transition_band_mm=1.0)
    out, meta = run_op("blend_smooth", mesh, {"refine_mm": 1.0}, sel)
    out = weld_mesh(out)
    assert meta["kernel"] == "manifold3d.smooth_by_normals"
    assert is_watertight_welded(out)
    assert body_count_welded(out) == 1
    assert float(out.bounds[1, 2]) <= float(mesh.bounds[1, 2]) + 0.5
    assert signed_volume_mm3(out) != signed_volume_mm3(mesh)
    proof = prove_unchanged_region(mesh, out, sel)
    assert proof["triangles_checked"] > 0
    assert proof["passed"]


def test_thicken_keeps_a_band_face_whose_centroid_misses_the_box():
    mesh = weld_mesh(ring_opener_like())
    sel = SelectionSpec(axis_aligned_box=((0, -30, 0), (20, -8, 8)), transition_band_mm=3.0)
    out, meta = run_op("local_offset", mesh, {"thickness_mm": 0.6}, sel)
    out = weld_mesh(out)
    assert meta["kernel"] == "manifold3d.minkowski_sum"
    assert is_watertight_welded(out)
    assert body_count_welded(out) == 1
    assert signed_volume_mm3(out) > signed_volume_mm3(mesh)
    proof = prove_unchanged_region(mesh, out, sel)
    assert proof["triangles_checked"] > 0
    assert proof["passed"]


def test_sphere_kernel_smooth_keeps_the_band_seam():
    from fixtures.mesh_generators import subdivided_sphere

    mesh = weld_mesh(subdivided_sphere(5000))
    sel = SelectionSpec(axis_aligned_box=((-3, -3, 4), (3, 3, 11)), transition_band_mm=1.0)
    out, meta = run_op("blend_smooth", mesh, {"refine_mm": 1.0}, sel)
    out = weld_mesh(out)
    assert meta["kernel"] == "manifold3d.smooth_by_normals"
    assert is_watertight_welded(out)
    assert body_count_welded(out) == 1
    proof = prove_unchanged_region(mesh, out, sel)
    assert proof["triangles_checked"] > 0
    assert proof["passed"]


def test_kernel_smooth_drops_an_inverted_clip_sliver():
    mesh = weld_mesh(bottle_opener_like())
    sel = SelectionSpec(z_range=(10, 20), transition_band_mm=1.0)
    out, meta = run_op("blend_smooth", mesh, {"refine_mm": 1.0}, sel)
    out = weld_mesh(out)
    assert meta["kernel"] == "manifold3d.smooth_by_normals"
    assert is_watertight_welded(out)
    assert body_count_welded(out) == 1
    assert signed_volume_mm3(out) > 0
    proof = prove_unchanged_region(mesh, out, sel)
    assert proof["triangles_checked"] > 0
    assert proof["passed"]


def test_restore_rejects_a_second_solid():
    from agent_cad_library.point_change.seam_restore import restore_kernel_mesh

    left = trimesh.creation.box(extents=(4.0, 4.0, 4.0))
    right = trimesh.creation.box(extents=(3.0, 3.0, 3.0))
    right.apply_translation((10.0, 0.0, 0.0))
    both = weld_mesh(trimesh.util.concatenate([left, right]))
    kept = np.zeros(len(both.faces), dtype=bool)
    with pytest.raises(RuntimeError, match="split into"):
        restore_kernel_mesh(both, both, kept, None)


def test_cavity_triangulation_keeps_boundary_edges_with_interior_vertices():
    from agent_cad_library.point_change.seam_restore import _Patch, _triangulate_loop

    # Right-hand cavity from a sphere seam. Unconstrained delaunay drops the
    # boundary edges between 2065 and 9565 when 9561 and 9562 stay inside.
    coords = {
        9324: [-4.001006, -1.051234, 8.938128],
        9560: [-4.001874, -1.508689, 8.857387],
        2065: [-4.0, -2.013637, 8.769652],
        9566: [-4.013935, -1.363837, 8.876903],
        8902: [-4.006762, -1.917859, 8.783151],
        9564: [-4.017956, -1.315553, 8.883408],
        8903: [-4.014803, -1.821292, 8.796162],
        9563: [-4.021976, -1.267269, 8.889913],
        8899: [-4.022844, -1.724724, 8.809172],
        9565: [-4.025997, -1.218985, 8.896419],
        8900: [-4.030885, -1.628156, 8.822183],
        9559: [-4.030017, -1.170701, 8.902924],
        9558: [-4.034038, -1.122417, 8.909429],
        9325: [-4.038058, -1.074134, 8.915934],
        9561: [-4.005894, -1.460405, 8.863892],
        9562: [-4.009915, -1.412121, 8.870397],
    }
    ids = sorted(coords)
    index = {vid: i for i, vid in enumerate(ids)}
    verts = np.array([coords[vid] for vid in ids], dtype=np.float64)
    patch = _Patch(verts, np.zeros((0, 3), dtype=np.int64))
    loop = [index[vid] for vid in (9324, 9560, 2065, 9566, 8902, 9564, 8903, 9563, 8899, 9565, 8900, 9559, 9558, 9325)]
    interior = [index[9561], index[9562]]
    tris = _triangulate_loop(patch, loop, interior, [0, 1])
    assert tris is not None
    edges = set()
    used = set()
    for a, b, c in tris:
        used.update((a, b, c))
        for u, v in ((a, b), (b, c), (c, a)):
            edges.add((u, v) if u < v else (v, u))
    ring = loop + [loop[0]]
    for a, b in zip(ring, ring[1:]):
        assert ((a, b) if a < b else (b, a)) in edges
    assert index[9561] in used
    assert index[9562] in used


def test_sphere_fillet_restores_a_seam_vertex_inside_the_cavity():
    from fixtures.mesh_generators import subdivided_sphere

    mesh = weld_mesh(subdivided_sphere(20000))
    sel = SelectionSpec(axis_aligned_box=((-3, -3, 4), (3, 3, 11)), transition_band_mm=1.0)
    out, _meta = run_op("fillet_region", mesh, {"radius_mm": 0.4}, sel)
    out = weld_mesh(out)
    assert is_watertight_welded(out)
    assert body_count_welded(out) == 1
    proof = prove_unchanged_region(mesh, out, sel)
    assert proof["triangles_checked"] > 0
    assert proof["passed"]


def test_clip_caps_the_cut_and_keeps_the_far_side():
    mesh = weld_mesh(bottle_opener_like())
    # Discarded triangles sit below z=20. The kept top must stay bit-identical
    # outside that selection and its band.
    sel = SelectionSpec(z_range=(-1, 20), transition_band_mm=1.0)
    out, meta = run_op("clip", mesh, {"origin": [0, 0, 20], "normal": [0, 0, 1]}, sel)
    out = weld_mesh(out)
    assert meta["kernel"] == "manifold3d.trim_by_plane"
    assert is_watertight_welded(out)
    assert body_count_welded(out) == 1
    assert out.is_winding_consistent
    assert abs(signed_volume_mm3(out)) < abs(signed_volume_mm3(mesh))
    proof = prove_unchanged_region(mesh, out, sel)
    assert proof["triangles_checked"] > 0
    assert proof["passed"]


def test_seam_insert_uses_closest_edge_not_first_nearby_edge():
    from agent_cad_library.point_change.seam_restore import _Patch

    # The point lies in face (0, 1, 2), 1e-6 mm from edge 0-1. The decoy edge
    # 3-4 is 2e-4 mm away. Snapping to the first edge within 0.002 mm misses vertex 2.
    verts = np.array(
        [
            [0.0, 0.0, 0.0],
            [0.0, 10.0, 0.0],
            [6.0, 5.0, 0.0],
            [-0.0002, 0.0, 0.0],
            [-0.0002, 10.0, 0.0],
            [-4.0, 5.0, 0.0],
        ],
        dtype=np.float64,
    )
    faces = np.array([[3, 4, 5], [0, 1, 2]], dtype=np.int64)
    patch = _Patch(verts, faces)
    point = np.array([1e-6, 5.0, 0.0])
    idx = patch.insert_point(point)
    assert idx is not None
    incident = [face for face in patch.f if idx in face]
    assert any(2 in face for face in incident)


def test_short_change_request_expands_and_keeps_part_seam():
    short = {
        "op": "thicken",
        "region": {"z_range": [10, 20], "band": 1.0},
        "by": 0.4,
    }
    expanded = expand_change_request(short)
    validate_change_request(expanded)
    assert expanded["op"] == "local_offset"
    assert expanded["params"]["thickness_mm"] == 0.4
    assert expanded["selection"]["z_range"] == {"z_min": 10, "z_max": 20}
    part = {
        "schema_version": 1,
        "op": "mirror",
        "params": {},
        "selection": {"part": "left_arm", "card_hash": "a" * 64},
    }
    validate_change_request(part)
    sel = SelectionSpec.from_dict(part["selection"])
    assert sel.part_name == "left_arm"
    with pytest.raises(PartCardSelectionError):
        sel.ensure_resolved()


def test_op_cache_skips_recompute_and_replay_stays_identical(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("POINT_CHANGE_CACHE", str(tmp_path / "cache"))
    clear_cache()
    mesh = weld_mesh(bottle_opener_like())
    sel = SelectionSpec(z_range=(10, 20), transition_band_mm=1.0)
    params = {"thickness_mm": 0.4}
    first, _meta = run_op("local_offset", mesh, params, sel)
    assert STATS["computes"] == 1
    second, _meta2 = run_op("local_offset", mesh, params, sel)
    assert STATS["hits"] == 1
    assert STATS["computes"] == 1
    assert np.array_equal(np.asarray(first.faces), np.asarray(second.faces))
    assert np.allclose(np.asarray(first.vertices), np.asarray(second.vertices))

    stl = tmp_path / "root.stl"
    bottle_opener_like().export(stl)
    store = VariantStore(tmp_path / "variants")
    change = {
        "op": "thicken",
        "region": {"z_range": [10, 20], "band": 1.0},
        "by": 0.4,
    }
    out = apply_change(stl, change, tmp_path / "out", variant_store=store, align_bed=True)
    assert out["report_data"]["passed"]
    computes_before = STATS["computes"]
    replayed = store.replay(out["variant_id"], tmp_out=tmp_path / "replay", mesh_loader=lambda _h: stl)
    assert replayed == (tmp_path / "out" / "out.stl").read_bytes()
    assert STATS["computes"] == computes_before
    assert STATS["hits"] >= 2
