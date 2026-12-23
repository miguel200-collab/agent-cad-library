"""Dimensioned drawing for threaded-collar (ungrooved ring-groove layout)."""

from __future__ import annotations

from pathlib import Path

from agent_cad_library.drawing import render_dimensioned_drawing
from agent_cad_library.geometry_measure import measure_part
from agent_cad_library.model_store import load_model_into_session
from agent_cad_library.svg_checks import analyze_drawing_svg, validate_drawing_layout

REPO = Path(__file__).resolve().parents[1]
MODELS = REPO / "models"


class _DummySession:
    def register_object(self, name: str, shape) -> None:
        del name, shape


def test_threaded_collar_dimensioned_drawing(tmp_path: Path):
    shape, _ = load_model_into_session(_DummySession(), MODELS, "threaded-collar", {})
    measured = measure_part(shape)
    assert measured["groove_width_mm"] is None
    assert measured["groove_depth_mm"] is None
    assert measured["groove_from_top_mm"] is None

    out = tmp_path / "threaded-collar.png"
    result = render_dimensioned_drawing(shape, out, title="Threaded collar")
    svg_path = out.with_suffix(".svg")
    analysis = analyze_drawing_svg(svg_path)
    assert analysis["geometry_paths"] >= 1
    assert analysis["dim_lines"] >= 2
    assert result["svg_contains_diameter"] is True
    validate_drawing_layout(
        svg_path,
        groove_from_top_mm=measured.get("groove_from_top_mm"),
        measured=measured,
    )