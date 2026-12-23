"""Smoke tests for the bundled example models (nut + threaded collar)."""

from __future__ import annotations

import pathlib

from agent_cad_library.geometry_measure import measure_part
from agent_cad_library.mesh_sandbox import enable_mesh_sandbox
from agent_cad_library.model_store import load_model_into_session

REPO = pathlib.Path(__file__).resolve().parents[1]
MODELS = REPO / "models"


class _DummySession:
    def register_object(self, name: str, shape) -> None:
        del name, shape


def test_nut_m10_finger_builds_watertight_mesh():
    enable_mesh_sandbox()
    shape, _ = load_model_into_session(_DummySession(), MODELS, "nut_m10_finger", {})
    mesh = shape.to_trimesh()
    assert mesh.is_watertight
    assert len(mesh.split(only_watertight=False)) == 1
    assert mesh.volume > 100.0


def test_threaded_collar_brep_solid_and_bbox():
    shape, _ = load_model_into_session(_DummySession(), MODELS, "threaded-collar", {})
    m = measure_part(shape)
    assert m["diameter_mm"] is not None
    assert 15.0 <= m["diameter_mm"] <= 17.0
    assert float(shape.volume) > 500.0