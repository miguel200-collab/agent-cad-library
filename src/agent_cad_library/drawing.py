"""Three-view dimensioned SVG (+ PNG/PDF) with geometry-measured annotations."""

from __future__ import annotations

import os
import re
import tempfile
import textwrap
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from agent_cad_library.geometry_measure import measure_part
from agent_cad_library.svg_checks import analyze_drawing_svg, validate_drawing_layout

PAGE_MARGIN = 10.0
PAGE_W = 200.0
PAGE_H = 200.0

# (x0, y0, x1, y1) layout cells on the 200x200 page
_SINGLE_CELLS: dict[str, tuple[float, float, float, float]] = {
    "front": (10.0, 10.0, 98.0, 100.0),
    "top": (102.0, 10.0, 190.0, 100.0),
    "right": (10.0, 102.0, 98.0, 190.0),
}
_SINGLE_TITLE_BOX = (102.0, 138.0, 190.0, 190.0)

_MULTI_CELLS: dict[str, tuple[float, float, float, float]] = {
    "front": (10.0, 10.0, 190.0, 68.0),
    "top": (10.0, 74.0, 190.0, 122.0),
    "right": (10.0, 126.0, 98.0, 190.0),
}
_MULTI_TITLE_BOX = (102.0, 146.0, 190.0, 190.0)

_SCALE_CANDIDATES = (4.0, 3.5, 3.0, 2.5, 2.0, 1.5, 1.0, 0.75, 0.5, 0.25, 0.1)


def _viewport_for(shape, direction: str):
    from build123d_mcp.tools.render import _viewport_origin_for

    origin, up, look_at = _viewport_origin_for(direction, [(None, shape, None)], 0.0, 0.0)
    return origin, up, look_at


def _view_svg_paths(shape, direction: str, *, scale: float = 1.0, fine: bool = False) -> str:
    from build123d import ExportSVG

    origin, up, look_at = _viewport_for(shape, direction)
    visible, hidden = shape.project_to_viewport(
        viewport_origin=origin, viewport_up=up, look_at=look_at
    )
    if not visible and not hidden:
        raise RuntimeError(f"project_to_viewport returned no edges for view '{direction}'")
    vis_w = max(0.04, (0.20 if fine else 0.35) / scale)
    hid_w = max(0.02, (0.10 if fine else 0.18) / scale)
    exporter = ExportSVG(margin=2, line_weight=vis_w)
    exporter.add_layer(f"{direction}_vis", line_weight=vis_w)
    exporter.add_layer(f"{direction}_hid", line_weight=hid_w)
    if visible:
        exporter.add_shape(visible, layer=f"{direction}_vis")
    if hidden:
        exporter.add_shape(hidden, layer=f"{direction}_hid")
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, f"{direction}.svg")
        exporter.write(path)
        return Path(path).read_text(encoding="utf-8")


def _inner_paths(svg_body: str) -> str:
    root = ET.fromstring(svg_body)
    if root.tag.split("}")[-1] != "svg":
        raise RuntimeError("expected SVG root")
    return "".join(ET.tostring(child, encoding="unicode") for child in root)


def _geometry_bbox_path_coords(inner: str) -> tuple[float, float, float, float]:
    nums: list[tuple[float, float]] = []
    for seg in re.findall(r"[ML]\s*([-\d.eE+]+)[,\s]+([-\d.eE+]+)", inner):
        nums.append((float(seg[0]), float(seg[1])))
    for arc in re.findall(
        r"A\s*([-\d.eE+]+)[,\s]+([-\d.eE+]+)\s+[-\d.eE+]+\s+[01][,\s]+[01]\s+([-\d.eE+]+)[,\s]+([-\d.eE+]+)",
        inner,
    ):
        rx, ry, ex, ey = float(arc[0]), float(arc[1]), float(arc[2]), float(arc[3])
        nums.append((ex, ey))
        # Account for elliptical arc bulge beyond endpoints
        nums.append((ex, ey + ry))
        nums.append((ex, ey - ry))
        nums.append((ex + rx * 0.1, ey))
        nums.append((ex - rx * 0.1, ey))
    for line in re.findall(
        r'<(?:[\w]+:)?line[^>]*\sx1="([^"]+)"\s+y1="([^"]+)"\s+x2="([^"]+)"\s+y2="([^"]+)"',
        inner,
    ):
        nums.append((float(line[0]), float(line[1])))
        nums.append((float(line[2]), float(line[3])))
    for circ in re.findall(
        r'<(?:[\w]+:)?circle[^>]*\bcx="([^"]+)"\s+cy="([^"]+)"\s+r="([^"]+)"',
        inner,
    ):
        cx, cy, r = float(circ[0]), float(circ[1]), float(circ[2])
        nums.extend([(cx - r, cy - r), (cx + r, cy + r)])
    if not nums:
        raise RuntimeError("view geometry has no path coordinates")
    xs = [p[0] for p in nums]
    ys = [p[1] for p in nums]
    return min(xs), min(ys), max(xs), max(ys)


def _path_to_page(
    x: float, y: float, vtx: float, vty: float, scale: float = 1.0
) -> tuple[float, float]:
    """Map export path Y (Z-up model) to SVG page Y (down, with single Y flip in ExportSVG)."""
    return vtx + x * scale, vty - y * scale


def _page_bbox_from_path_bbox(
    mnx: float,
    mny: float,
    mxx: float,
    mxy: float,
    vtx: float,
    vty: float,
    scale: float = 1.0,
) -> tuple[float, float, float, float]:
    pts = [
        _path_to_page(x, y, vtx, vty, scale=scale)
        for x, y in ((mnx, mny), (mxx, mny), (mnx, mxy), (mxx, mxy))
    ]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _format_diameter(d: float) -> str:
    return f"Ø{d:.2f}"


def _format_scale(scale: float) -> str:
    if scale >= 1.0:
        return f"Scale {scale:g}:1"
    inv = 1.0 / scale
    return f"Scale 1:{inv:g}"


def _choose_scale(
    bboxes: dict[str, tuple[float, float, float, float]],
    cells: dict[str, tuple[float, float, float, float]],
    *,
    multi_body: bool,
    views: tuple[str, ...] = ("front", "top"),
) -> float:
    pads = {
        "front": (24.0, 22.0, 9.0, 11.0) if not multi_body else (6.0, 6.0, 10.0, 4.0),
        "top": (6.0, 6.0, 10.0, 4.0),
        "right": (6.0, 6.0, 10.0, 4.0),
    }
    max_scale = float("inf")
    for name in views:
        mnx, mny, mxx, mxy = bboxes[name]
        x0, y0, x1, y1 = cells[name]
        pl, pr, pt, pb = pads[name]
        avail_w = max(1.0, (x1 - x0) - pl - pr)
        avail_h = max(1.0, (y1 - y0) - pt - pb)
        w = max(1e-3, mxx - mnx)
        h = max(1e-3, mxy - mny)
        max_scale = min(max_scale, avail_w / w, avail_h / h)
    for cand in _SCALE_CANDIDATES:
        if cand <= max_scale + 1e-6:
            return cand
    return max(0.05, round(max_scale, 2))


def _arrow_def() -> str:
    return """
    <defs>
      <marker id="arrow" markerWidth="5" markerHeight="5" refX="2.5" refY="2.5" orient="auto">
        <path d="M0,0 L5,2.5 L0,5 z" fill="#165"/>
      </marker>
    </defs>
    """


def _dim_line_page(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    label: str,
    *,
    label_x: float | None = None,
    label_y: float | None = None,
    label_dx: float = 0,
    label_dy: float = -3,
    dim_kind: str = "",
) -> str:
    horiz = abs(x2 - x1) >= abs(y2 - y1)
    mx = (x1 + x2) / 2 + label_dx if label_x is None else label_x
    my = (y1 + y2) / 2 + label_dy if label_y is None else label_y
    angle = 0.0 if horiz else -90.0
    kind = f' data-dim="{dim_kind}"' if dim_kind else ""
    label_kind = f' data-dim="{dim_kind}-label"' if dim_kind else ""
    return (
        f'<line class="dim-line dim-arrow"{kind} x1="{x1:.3f}" y1="{y1:.3f}" x2="{x2:.3f}" '
        f'y2="{y2:.3f}" stroke="#165" stroke-width="0.25" marker-end="url(#arrow)" '
        f'marker-start="url(#arrow)"/>'
        f'<text class="dim-text"{label_kind} x="{mx:.3f}" y="{my:.3f}" font-size="2.4" '
        f'text-anchor="middle" transform="rotate({angle:.1f} {mx:.3f} {my:.3f})">'
        f"{escape(label)}</text>"
    )


def _front_dimensions_page(
    m: dict[str, Any],
    mnx: float,
    mny: float,
    mxx: float,
    mxy: float,
    vtx: float,
    vty: float,
    scale: float,
) -> str:
    """Dimensions in page SVG coordinates; values are always true mm."""
    d = float(m["diameter_mm"])
    h = float(m["height_mm"])
    r = d / 2
    cx_path = (mnx + mxx) / 2

    px0, py_top, px1, py_bot = _page_bbox_from_path_bbox(
        mnx, mny, mxx, mxy, vtx, vty, scale=scale
    )
    cx = (px0 + px1) / 2
    out: list[str] = []

    # Diameter below front view
    dim_y = py_bot + 4.5
    out.append(
        _dim_line_page(
            px0,
            dim_y,
            px1,
            dim_y,
            _format_diameter(d),
            label_x=cx,
            label_y=dim_y + 4.0,
            dim_kind="diameter",
        )
    )

    # Overall height on far left (clear of groove-width dim)
    x_h = px0 - 16.5
    out.append(
        _dim_line_page(
            x_h,
            py_top,
            x_h,
            py_bot,
            f"{h:.2f} mm",
            label_x=x_h - 2.6,
            label_y=(py_top + py_bot) / 2,
            dim_kind="height",
        )
    )

    gw, gd, gft = m.get("groove_width_mm"), m.get("groove_depth_mm"), m.get("groove_from_top_mm")
    if gw and gd and gft is not None:
        groove_top_path = mxy - float(gft)
        groove_bot_path = groove_top_path - float(gw)
        _, gy_top = _path_to_page(cx_path, groove_top_path, vtx, vty, scale=scale)
        _, gy_bot = _path_to_page(cx_path, groove_bot_path, vtx, vty, scale=scale)
        gy_mid = (gy_top + gy_bot) / 2

        # Groove-width arrow left of the post; label strictly off the post outline
        gw_span = float(gw) * scale
        x_gw_right = px0 - 3.5
        x_gw_left = x_gw_right - gw_span
        out.append(
            _dim_line_page(
                x_gw_left,
                gy_mid,
                x_gw_right,
                gy_mid,
                f"{float(gw):.2f} mm",
                label_x=px0 - 8.2,
                label_y=gy_mid - 2.8,
                dim_kind="groove-width",
            )
        )

        # Groove-from-top vertical arrow on right side
        x_rt = px1 + 5.5
        out.append(
            _dim_line_page(
                x_rt,
                py_top,
                x_rt,
                gy_top,
                f"{float(gft):.2f} mm",
                label_x=x_rt + 3.2,
                label_y=(py_top + gy_top) / 2,
                dim_kind="groove-from-top",
            )
        )

        # Groove-depth arrow inside groove band; label clearly below groove-from-top arrow & label
        r_in = r - float(gd)
        x_inner, _ = _path_to_page(r_in, groove_top_path, vtx, vty, scale=scale)
        x_outer = px1
        out.append(
            _dim_line_page(
                x_inner,
                gy_mid,
                x_outer,
                gy_mid,
                f"{float(gd):.2f} mm",
                label_x=px1 + 8.5,
                label_y=gy_bot + 5.5,
                dim_kind="groove-depth",
            )
        )

    return "".join(out)


def _has_ring_groove_dims(m: dict[str, Any]) -> bool:
    """True when measure_part found an annular ring groove (front view gets extra dims)."""
    return bool(
        m.get("groove_width_mm")
        and m.get("groove_depth_mm")
        and m.get("groove_from_top_mm") is not None
    )


def _min_front_dim_lines(measured: dict[str, Any]) -> int:
    """Minimum front-view dimension lines before rejecting the drawing."""
    return 3 if _has_ring_groove_dims(measured) else 2


def _title_block_lines(
    m: dict[str, Any], notes: list[str], multi_body: bool, scale: float
) -> list[str]:
    scale_line = _format_scale(scale)
    if multi_body:
        return [scale_line] + notes[:5]
    lines = [scale_line, _format_diameter(float(m["diameter_mm"])), f"H {m['height_mm']:.2f} mm"]
    if m.get("groove_width_mm") and m.get("groove_depth_mm"):
        gtop = m.get("groove_from_top_mm")
        gtop_s = f", {gtop:.2f} mm from top" if gtop is not None else ""
        lines.append(
            f"Groove {float(m['groove_width_mm']):.2f}×{float(m['groove_depth_mm']):.2f} mm ring{gtop_s}"
        )
    return lines + notes


def render_dimensioned_drawing(
    shape,
    path: Path,
    *,
    title: str,
    notes: list[str] | None = None,
    multi_body: bool = False,
) -> dict[str, Any]:
    notes = notes or []
    measured = measure_part(shape, multi_body=multi_body)
    cells = _MULTI_CELLS if multi_body else _SINGLE_CELLS
    title_box = _MULTI_TITLE_BOX if multi_body else _SINGLE_TITLE_BOX

    # First pass at 1:1 to measure projected view extents
    raw_bboxes: dict[str, tuple[float, float, float, float]] = {}
    for name in ("front", "top", "right"):
        body = _view_svg_paths(shape, name, scale=1.0, fine=multi_body)
        inner = _inner_paths(body)
        raw_bboxes[name] = _geometry_bbox_path_coords(inner)

    scale = _choose_scale(raw_bboxes, cells, multi_body=multi_body, views=("front", "top"))
    iso_scale = _choose_scale(raw_bboxes, cells, multi_body=multi_body, views=("right",))
    iso_scale = min(scale, iso_scale)
    title_lines = _title_block_lines(measured, notes, multi_body, scale)

    view_fragments: list[str] = []
    dim_fragments: list[str] = []
    view_boxes: dict[str, tuple[float, float, float, float]] = {}

    # Shift front view horizontally inside its cell so left/right dim columns both fit
    label_offsets = {
        "front": (24.0, 22.0, 9.0, 11.0) if not multi_body else (6.0, 6.0, 10.0, 4.0),
        "top": (6.0, 6.0, 10.0, 4.0),
        "right": (6.0, 6.0, 10.0, 4.0),
    }

    for name in ("front", "top", "right"):
        v_scale = iso_scale if name == "right" else scale
        body = _view_svg_paths(shape, name, scale=v_scale, fine=multi_body)
        inner = _inner_paths(body)
        mnx, mny, mxx, mxy = _geometry_bbox_path_coords(inner)
        x0, y0, x1, y1 = cells[name]
        pl, pr, pt, pb = label_offsets[name]
        cx_cell = x0 + pl + ((x1 - x0) - pl - pr) / 2
        cy_cell = y0 + pt + ((y1 - y0) - pt - pb) / 2
        vtx = cx_cell - ((mnx + mxx) / 2) * v_scale
        vty = cy_cell + ((mny + mxy) / 2) * v_scale

        pbb = _page_bbox_from_path_bbox(mnx, mny, mxx, mxy, vtx, vty, scale=v_scale)
        view_boxes[name] = pbb
        label_x = (pbb[0] + pbb[2]) / 2
        label_y = pbb[1] - 4.0
        view_title = (
            f"RIGHT ({iso_scale:g}:1)"
            if name == "right" and abs(iso_scale - scale) > 1e-3
            else name.upper()
        )

        view_fragments.append(
            f'<g class="view-{name}" data-vtx="{vtx:.2f}" data-vty="{vty:.2f}" data-scale="{v_scale:.4f}">'
            f'<text class="view-label" x="{label_x:.2f}" y="{label_y:.2f}" font-size="3.2" '
            f'text-anchor="middle" font-weight="bold">{view_title}</text>'
            f'<g class="view-geometry" transform="translate({vtx:.3f},{vty:.3f}) scale({v_scale:.4f})">'
            f"{inner}</g></g>"
        )
        if name == "front" and not multi_body:
            dim_fragments.append(
                f'<g class="drawing-dims" data-view="front">'
                f"{_front_dimensions_page(measured, mnx, mny, mxx, mxy, vtx, vty, v_scale)}</g>"
            )

    tx0, ty0, tx1, ty1 = title_box
    tb_w = tx1 - tx0
    tb_h = min(ty1 - ty0, max(24.0, 12.0 + len(title_lines[:8]) * 4.8))
    tb_y = ty1 - tb_h
    title_block = textwrap.dedent(
        f"""
        <rect x="{tx0:.1f}" y="{tb_y:.1f}" width="{tb_w:.1f}" height="{tb_h:.1f}"
              fill="none" stroke="#333" stroke-width="0.3"/>
        <text x="{tx0 + 2.5:.1f}" y="{tb_y + 5.5:.1f}" font-size="3.5" font-weight="bold">{escape(title)}</text>
        """
    ).strip()
    for i, line in enumerate(title_lines[:8]):
        title_block += (
            f'<text x="{tx0 + 2.5:.1f}" y="{tb_y + 11.5 + i * 4.6:.1f}" '
            f'font-size="2.6">{escape(line)}</text>'
        )

    svg = f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{PAGE_W}" height="{PAGE_H}" viewBox="0 0 {PAGE_W} {PAGE_H}">
  <style>text {{ font-family: sans-serif; fill: #111; }}</style>
  {_arrow_def()}
  <rect width="100%" height="100%" fill="#fff"/>
  {''.join(view_fragments)}
  {''.join(dim_fragments)}
  {title_block}
</svg>
"""
    path = Path(path)
    suffix = path.suffix.lower()
    svg_path = path if suffix == ".svg" else path.with_suffix(".svg")
    svg_path.write_text(svg, encoding="utf-8")
    written = [str(svg_path)]

    analysis = analyze_drawing_svg(svg_path)
    if analysis["geometry_paths"] < 1:
        raise RuntimeError("written drawing has no geometry paths in view groups")
    min_dim_lines = _min_front_dim_lines(measured)
    if not multi_body and analysis["dim_lines"] < min_dim_lines:
        raise RuntimeError("written drawing missing dimension lines on front view")

    if not multi_body:
        validate_drawing_layout(
            svg_path,
            groove_from_top_mm=measured.get("groove_from_top_mm"),
            measured=measured,
        )

    if suffix in (".png", ".pdf") or suffix == "":
        import resvg_py

        out_png = path if suffix == ".png" else path.with_suffix(".png")
        png = bytes(resvg_py.svg_to_bytes(svg_string=svg, width=1600, background="#ffffff"))
        out_png.write_bytes(png)
        written.append(str(out_png))

    if suffix == ".pdf":
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas

        c = canvas.Canvas(str(path), pagesize=A4)
        c.setFont("Helvetica", 12)
        c.drawString(40, 800, title)
        y = 780
        for line in title_lines[:6]:
            c.drawString(40, y, line)
            y -= 14
        c.save()
        written.append(str(path))

    fx0, fy0, fx1, fy1 = view_boxes["front"]
    cx0, cy0, cx1, cy1 = cells["front"]
    front_cell_fill = ((fx1 - fx0) * (fy1 - fy0)) / ((cx1 - cx0) * (cy1 - cy0))
    diam_str = _format_diameter(float(measured["diameter_mm"])) if measured.get("diameter_mm") else ""
    return {
        "written": written,
        "measured": measured,
        "svg_analysis": analysis,
        "view_boxes": view_boxes,
        "view_cells": cells,
        "scale": scale,
        "front_cell_fill": round(front_cell_fill, 4),
        "svg_contains_diameter": diam_str in svg if diam_str else True,
    }
