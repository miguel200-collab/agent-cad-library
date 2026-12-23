"""Ladder export: watertight STL per step and extruded Text labels (not Box fallback)."""

from __future__ import annotations

import tempfile

import trimesh
from build123d import Compound, Location
from post_model import POST_CODE

from agent_cad_library.ladder import (
    _label_solid,
    _stl_write_compound,
    build_fit_ladder,
    ladder_mesh_step_count,
)


def test_each_ladder_step_exports_watertight_stl():
    ns: dict = {}
    exec(POST_CODE, ns)
    post = ns["make"](diameter=10.2)
    steps = [
        {"label": "+0.1%", "percent": 0.1},
        {"label": "+0.2%", "percent": 0.2},
        {"label": "+0.3%", "percent": 0.3},
    ]
    compound = build_fit_ladder(post, steps)
    with tempfile.NamedTemporaryFile(suffix=".stl") as tmp:
        _stl_write_compound(compound, tmp.name)
        assert ladder_mesh_step_count(tmp.name) == 3

    for child in compound.children:
        with tempfile.NamedTemporaryFile(suffix=".stl") as tmp:
            _stl_write_compound(Compound(children=[child]), tmp.name)
            mesh = trimesh.load(tmp.name, force="mesh")
            assert mesh.is_watertight


def test_ladder_mesh_step_count_two_and_four_steps():
    ns: dict = {}
    exec(POST_CODE, ns)
    post = ns["make"](diameter=10.2)
    for n, percents in ((2, [0.1, 0.2]), (4, [0.1, 0.2, 0.3, 0.4])):
        steps = [{"label": f"+{p}%", "percent": p} for p in percents]
        compound = build_fit_ladder(post, steps)
        with tempfile.NamedTemporaryFile(suffix=".stl") as tmp:
            _stl_write_compound(compound, tmp.name)
            assert ladder_mesh_step_count(tmp.name) == n


def test_ladder_labels_use_extruded_text():
    tag = _label_solid("+0.1%", 2.0, Location((0, 0, 0)), (2, 1, 0.4))
    assert getattr(tag, "_agent_label_is_text", False) is True
    assert len(list(tag.faces())) > 6


def test_every_ladder_step_has_engraved_label():
    ns: dict = {}
    exec(POST_CODE, ns)
    post = ns["make"](diameter=10.2)
    steps = [
        {"label": "+0.1%", "percent": 0.1},
        {"label": "+0.2%", "percent": 0.2},
        {"label": "+0.3%", "percent": 0.3},
    ]
    unlabeled = build_fit_ladder(post, steps, labels=False)
    labeled = build_fit_ladder(post, steps, labels=True)
    assert len(labeled.children) == len(steps)
    for step, plain, tagged in zip(steps, unlabeled.children, labeled.children, strict=True):
        assert getattr(tagged, "_agent_label", None) == step["label"]
        assert len(list(tagged.faces())) > len(list(plain.faces())) + 10
        assert abs(float(tagged.volume) - float(plain.volume)) > 0.05