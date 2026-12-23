"""Drawing dimensions and face-measured ring groove geometry."""

from __future__ import annotations

from pathlib import Path

import pytest
from post_model import POST_CODE

from agent_cad_library.drawing import (
    _min_front_dim_lines,
    render_dimensioned_drawing,
)
from agent_cad_library.geometry_measure import measure_part
from agent_cad_library.svg_checks import analyze_drawing_svg, validate_drawing_layout


def _make(**kwargs):
    ns: dict = {}
    exec(POST_CODE, ns)
    return ns["make"](**kwargs)


def test_non_unit_groove_measured_and_dimensioned(tmp_path: Path):
    shape = _make(
        diameter=10.0,
        height=20.0,
        groove_width=1.5,
        groove_depth=0.5,
        groove_from_top=3.0,
    )
    m = measure_part(shape)
    assert abs(m["groove_width_mm"] - 1.5) < 0.06
    assert abs(m["groove_depth_mm"] - 0.5) < 0.06
    assert abs(m["groove_from_top_mm"] - 3.0) < 0.06

    out = tmp_path / "post-variant.png"
    result = render_dimensioned_drawing(shape, out, title="Groove variant")
    svg_path = out.with_suffix(".svg")
    analysis = analyze_drawing_svg(svg_path)
    assert analysis["geometry_paths"] >= 1
    assert analysis["dim_lines"] >= 4
    assert analysis["dim_arrows"] >= analysis["dim_lines"]
    text = analysis["text"]
    assert "1.50" in text
    assert "0.50" in text
    validate_drawing_layout(svg_path, groove_from_top_mm=3.0, measured=m)
    assert result["svg_contains_diameter"] is True


@pytest.mark.parametrize(
    ("measured", "expected_min"),
    [
        (
            {
                "groove_width_mm": 1.0,
                "groove_depth_mm": 1.0,
                "groove_from_top_mm": 5.0,
            },
            3,
        ),
        (
            {
                "groove_width_mm": None,
                "groove_depth_mm": None,
                "groove_from_top_mm": None,
            },
            2,
        ),
    ],
)
def test_min_front_dim_lines_for_groove_vs_plain(measured: dict, expected_min: int):
    assert _min_front_dim_lines(measured) == expected_min


def test_grooved_post_drawing_has_at_least_three_front_dim_lines(tmp_path: Path):
    shape = _make(diameter=10.0)
    m = measure_part(shape)
    assert _min_front_dim_lines(m) == 3
    out = tmp_path / "grooved-post.png"
    render_dimensioned_drawing(shape, out, title="Grooved post")
    analysis = analyze_drawing_svg(out.with_suffix(".svg"))
    assert analysis["dim_lines"] >= 3


def test_ring_groove_drawing_layout_default_post(tmp_path: Path):
    shape = _make(diameter=10.2)
    m = measure_part(shape)
    out = tmp_path / "post.png"
    render_dimensioned_drawing(shape, out, title="Post d=10.2")
    validate_drawing_layout(
        out.with_suffix(".svg"), groove_from_top_mm=5.0, measured=m
    )