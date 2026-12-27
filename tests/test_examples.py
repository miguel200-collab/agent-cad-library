"""Public change-request examples on the committed generated meshes."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import trimesh

from agent_cad_library.point_change.apply import apply_change
from agent_cad_library.point_change.mesh_geom import (
    body_count_welded,
    is_watertight_welded,
    weld_mesh,
)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from point_change_metrics import voxel_iou

REPO = Path(__file__).resolve().parents[1]
EXAMPLES = (
    ("short_base", "bottle_opener_like"),
    ("rings", "ring_opener_like"),
    ("thick_arms", "ring_opener_like"),
    ("loop_arms", "ring_opener_like"),
    ("smooth_neck", "shoehorn_like"),
)


@pytest.mark.parametrize(("name", "fixture"), EXAMPLES)
def test_example_matches_generated_reference(name: str, fixture: str, tmp_path: Path):
    source = REPO / "tests" / "fixtures" / "generated" / fixture / "in.stl"
    request = json.loads((REPO / "examples" / "change_requests" / f"{name}.json").read_text(encoding="utf-8"))
    reference = trimesh.load(REPO / "examples" / "references" / f"{name}.stl", force="mesh")
    result = apply_change(source, request, tmp_path / name, align_bed=False)
    got = weld_mesh(trimesh.load(result["stl"], force="mesh"))
    ref = weld_mesh(reference)
    assert result["report_data"]["passed"]
    assert is_watertight_welded(got)
    assert body_count_welded(got) == 1
    assert int(got.euler_number) == int(ref.euler_number)
    assert voxel_iou(got, ref, pitch=0.4) >= 0.99
