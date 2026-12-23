"""Regression guards for drawing layout, STL checks, ladder steps, and worker mode."""

from __future__ import annotations

import re
from pathlib import Path

from post_model import POST_CODE

from agent_cad_library.drawing import render_dimensioned_drawing
from agent_cad_library.geometry_measure import measure_part
from agent_cad_library.stl_checks import assert_stl_watertight
from agent_cad_library.svg_checks import validate_drawing_layout

REPO = Path(__file__).resolve().parents[1]
E2E = REPO / "tests" / "test_mcp_stdio_e2e.py"


def _make(**kwargs):
    ns: dict = {}
    exec(POST_CODE, ns)
    return ns["make"](**kwargs)


def test_e2e_must_call_assert_stl_watertight_helper():
    src = E2E.read_text(encoding="utf-8")
    assert src.count("assert_stl_watertight") >= 1


def test_stl_checks_helper_raises_when_not_watertight(tmp_path):
    stl = tmp_path / "open.stl"
    stl.write_text("solid x\nendsolid x\n", encoding="utf-8")
    try:
        assert_stl_watertight(str(stl))
    except AssertionError:
        return
    raise AssertionError("expected assert_stl_watertight to fail on junk STL")


def test_drawing_requires_arrow_markers(tmp_path):
    shape = _make(diameter=10.2)
    out = tmp_path / "post.png"
    render_dimensioned_drawing(shape, out, title="Post")
    svg = out.with_suffix(".svg").read_text(encoding="utf-8")
    assert 'marker-end="url(#arrow)"' in svg
    bad = svg.replace('marker-end="url(#arrow)"', "").replace('marker-start="url(#arrow)"', "")
    bad_path = tmp_path / "no-arrows.svg"
    bad_path.write_text(bad, encoding="utf-8")
    m = measure_part(shape)
    try:
        validate_drawing_layout(
            bad_path, groove_from_top_mm=m.get("groove_from_top_mm"), measured=m
        )
    except ValueError as exc:
        assert "arrow" in str(exc).lower()
        return
    raise AssertionError("validate_drawing_layout should fail without arrow markers")


def test_view_geometry_must_not_double_flip_y(tmp_path):
    shape = _make(diameter=10.2)
    out = tmp_path / "post.png"
    render_dimensioned_drawing(shape, out, title="Post")
    svg = out.with_suffix(".svg").read_text(encoding="utf-8")
    assert not re.search(
        r'view-geometry" transform="translate\([^)]+\) scale\(1,-1\)"',
        svg,
    )


def test_mcp_e2e_asserts_worker_subprocess():
    src = E2E.read_text(encoding="utf-8")
    assert "_assert_mcp_server_worker_mode" in src
    assert "expect_worker=True" in src or "expect_worker: bool = True" in src


def test_dim_label_mismatch_fails_validation(tmp_path):
    shape = _make(diameter=10.2)
    m = measure_part(shape)
    out = tmp_path / "post.png"
    render_dimensioned_drawing(shape, out, title="Post")
    svg_path = out.with_suffix(".svg")
    text = svg_path.read_text(encoding="utf-8")
    text = re.sub(
        r'(data-dim="groove-from-top-label"[^>]*>)[\d.]+ mm',
        r"\g<1>99.99 mm",
        text,
        count=1,
    )
    bad = tmp_path / "bad-label.svg"
    bad.write_text(text, encoding="utf-8")
    try:
        validate_drawing_layout(
            bad, groove_from_top_mm=m["groove_from_top_mm"], measured=m
        )
    except ValueError as exc:
        assert "groove-from-top" in str(exc) or "label" in str(exc)
        return
    raise AssertionError("expected label mismatch to fail validation")


def test_overlapping_rotated_text_fails_validation(tmp_path):
    shape = _make(diameter=10.2)
    m = measure_part(shape)
    out = tmp_path / "post.png"
    render_dimensioned_drawing(shape, out, title="Post")
    svg_path = out.with_suffix(".svg")
    text = svg_path.read_text(encoding="utf-8")
    gft_match = re.search(
        r'<text class="dim-text" data-dim="groove-from-top-label" x="([^"]+)" y="([^"]+)"',
        text,
    )
    assert gft_match
    gx, gy = float(gft_match.group(1)), float(gft_match.group(2))
    text = re.sub(
        r'(<text class="dim-text" data-dim="groove-depth-label" )x="[^"]+" y="[^"]+"([^>]*transform="rotate\()[^)]+(\)")',
        rf'\g<1>x="{gx:.3f}" y="{gy:.3f}"\g<2>0.0 {gx:.3f} {gy:.3f}\g<3>',
        text,
        count=1,
    )
    bad = tmp_path / "overlap-text.svg"
    bad.write_text(text, encoding="utf-8")
    try:
        validate_drawing_layout(bad, groove_from_top_mm=m["groove_from_top_mm"], measured=m)
    except ValueError as exc:
        assert "overlapping text" in str(exc).lower()
        return
    raise AssertionError("expected overlapping text boxes to fail validation")


def test_text_overlapping_geometry_fails_validation(tmp_path):
    shape = _make(diameter=10.2)
    m = measure_part(shape)
    out = tmp_path / "post.png"
    result = render_dimensioned_drawing(shape, out, title="Post")
    fx0, fy0, fx1, fy1 = result["view_boxes"]["front"]
    fcx, fcy = (fx0 + fx1) / 2, (fy0 + fy1) / 2
    svg_path = out.with_suffix(".svg")
    text = svg_path.read_text(encoding="utf-8")
    text = re.sub(
        r'(<text class="dim-text" data-dim="groove-width-label" )x="[^"]+" y="[^"]+"([^>]*transform="rotate\()[^)]+(\)")',
        rf'\g<1>x="{fcx:.3f}" y="{fcy:.3f}"\g<2>0.0 {fcx:.3f} {fcy:.3f}\g<3>',
        text,
        count=1,
    )
    bad = tmp_path / "overlap-geom.svg"
    bad.write_text(text, encoding="utf-8")
    try:
        validate_drawing_layout(bad, groove_from_top_mm=m["groove_from_top_mm"], measured=m)
    except ValueError as exc:
        assert "overlaps" in str(exc).lower() and "geometry" in str(exc).lower()
        return
    raise AssertionError("expected text overlapping view geometry to fail validation")


def test_front_view_fills_at_least_30_percent_of_cell_and_prints_scale(tmp_path):
    shape = _make(diameter=10.2)
    out = tmp_path / "post.png"
    result = render_dimensioned_drawing(shape, out, title="Post")
    assert result["front_cell_fill"] >= 0.30, f"front fill {result['front_cell_fill']:.3f} < 0.30"
    svg = out.with_suffix(".svg").read_text(encoding="utf-8")
    assert re.search(r"Scale [\d.]+:1", svg), "expected Scale N:1 in title block"