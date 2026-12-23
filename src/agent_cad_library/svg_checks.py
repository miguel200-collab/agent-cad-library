"""Parse written drawing SVG for test assertions and layout validation."""

from __future__ import annotations

import io
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

_PATH_TAG = re.compile(r"<(?:[\w]+:)?path\b")
_DIM_LINE_RE = re.compile(
    r'<line class="dim-line[^"]*"(?:\s+data-dim="([^"]+)")?[^>]*x1="([^"]+)" y1="([^"]+)" '
    r'x2="([^"]+)" y2="([^"]+)"'
)
_DIM_TEXT_RE = re.compile(
    r'<text class="dim-text"(?:\s+data-dim="([^"]+)")?[^>]*x="([^"]+)" y="([^"]+)" '
    r'font-size="([^"]+)"([^>]*)>([^<]*)</text>'
)
_VIEW_LABEL_RE = re.compile(
    r'<text class="view-label"[^>]*x="([^"]+)" y="([^"]+)" font-size="([^"]+)"([^>]*)>([^<]*)</text>'
)
_ROTATE_RE = re.compile(r'rotate\(\s*([-\d.]+)(?:\s+([-\d.]+)\s+([-\d.]+))?\s*\)')
_MARKER_ARROW = re.compile(r'marker-(?:start|end)="url\(#arrow\)"')
_FLOAT_IN_LABEL = re.compile(r"([\d.]+)")


def _local_tag(tag: str) -> str:
    return tag.split("}")[-1] if "}" in tag else tag


def _geometry_path_count(svg_text: str) -> int:
    root = ET.fromstring(svg_text)
    count = 0
    for group in root.iter():
        if _local_tag(group.tag) != "g":
            continue
        if group.get("class") != "view-geometry":
            continue
        for elem in group.iter():
            if _local_tag(elem.tag) == "path":
                count += 1
    return count


def _parse_dim_lines(svg_text: str) -> list[dict[str, float | str]]:
    out: list[dict[str, float | str]] = []
    for m in _DIM_LINE_RE.finditer(svg_text):
        kind = m.group(1) or ""
        x1, y1, x2, y2 = (float(m.group(i)) for i in range(2, 6))
        out.append({"kind": kind, "x1": x1, "y1": y1, "x2": x2, "y2": y2})
    return out


def _parse_rotation(attrs: str) -> tuple[float, float | None, float | None]:
    rm = _ROTATE_RE.search(attrs)
    if not rm:
        return 0.0, None, None
    angle = float(rm.group(1))
    rx = float(rm.group(2)) if rm.group(2) is not None else None
    ry = float(rm.group(3)) if rm.group(3) is not None else None
    return angle, rx, ry


def _parse_dim_texts(svg_text: str) -> list[dict[str, float | str]]:
    out: list[dict[str, float | str]] = []
    for m in _DIM_TEXT_RE.finditer(svg_text):
        kind = m.group(1) or ""
        x, y, fs = float(m.group(2)), float(m.group(3)), float(m.group(4))
        angle, rx, ry = _parse_rotation(m.group(5) or "")
        label = m.group(6)
        item: dict[str, float | str] = {
            "kind": kind,
            "x": x,
            "y": y,
            "font_size": fs,
            "angle": angle,
            "label": label,
        }
        if rx is not None and ry is not None:
            item["rx"] = rx
            item["ry"] = ry
        out.append(item)
    return out


def _parse_view_labels(svg_text: str) -> list[dict[str, float | str]]:
    out: list[dict[str, float | str]] = []
    for m in _VIEW_LABEL_RE.finditer(svg_text):
        x, y, fs = float(m.group(1)), float(m.group(2)), float(m.group(3))
        angle, rx, ry = _parse_rotation(m.group(4) or "")
        label = m.group(5)
        item: dict[str, float | str] = {
            "kind": f"view-label-{label.lower()}",
            "x": x,
            "y": y,
            "font_size": fs,
            "angle": angle,
            "label": label,
        }
        if rx is not None and ry is not None:
            item["rx"] = rx
            item["ry"] = ry
        out.append(item)
    return out


def _text_bbox(dt: dict[str, float | str], pw: float, ph: float) -> tuple[float, float, float, float]:
    """Axis-aligned page-space bounding box for horizontal or rotated SVG text."""
    del pw, ph
    label = str(dt.get("label", ""))
    fs = float(dt["font_size"])
    cx, cy = float(dt["x"]), float(dt["y"])
    char_w = fs * 0.55
    width = max(char_w, len(label) * char_w)
    height = fs * 1.2
    left = cx - width / 2
    right = cx + width / 2
    top = cy - height * 0.85
    bottom = cy + height * 0.2

    angle = float(dt.get("angle", 0.0) or 0.0)
    if abs(angle) < 1e-3:
        return left, top, right, bottom

    pivot_x = float(dt.get("rx", cx))
    pivot_y = float(dt.get("ry", cy))
    rad = math.radians(angle)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    corners = [
        (left, top),
        (right, top),
        (right, bottom),
        (left, bottom),
    ]
    rxs: list[float] = []
    rys: list[float] = []
    for px, py in corners:
        dx, dy = px - pivot_x, py - pivot_y
        rxs.append(pivot_x + dx * cos_a - dy * sin_a)
        rys.append(pivot_y + dx * sin_a + dy * cos_a)
    return min(rxs), min(rys), max(rxs), max(rys)


def _boxes_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    *,
    pad: float = 0.0,
) -> bool:
    return (
        a[0] - pad < b[2]
        and a[2] + pad > b[0]
        and a[1] - pad < b[3]
        and a[3] + pad > b[1]
    )


def _parse_geom_coords(inner: str) -> list[tuple[float, float]]:
    coords: list[tuple[float, float]] = []
    for seg in re.findall(r"[ML]\s*([-\d.eE+]+)[,\s]+([-\d.eE+]+)", inner):
        coords.append((float(seg[0]), float(seg[1])))
    for arc in re.findall(
        r"A\s*([-\d.eE+]+)[,\s]+([-\d.eE+]+)\s+[-\d.eE+]+\s+[01][,\s]+[01]\s+([-\d.eE+]+)[,\s]+([-\d.eE+]+)",
        inner,
    ):
        rx, ry, ex, ey = float(arc[0]), float(arc[1]), float(arc[2]), float(arc[3])
        coords.append((ex, ey))
        coords.append((ex, ey + ry))
        coords.append((ex, ey - ry))
        coords.append((ex + rx * 0.1, ey))
        coords.append((ex - rx * 0.1, ey))
    for line in re.findall(
        r'<(?:[\w]+:)?line[^>]*\sx1="([^"]+)"\s+y1="([^"]+)"\s+x2="([^"]+)"\s+y2="([^"]+)"',
        inner,
    ):
        coords.append((float(line[0]), float(line[1])))
        coords.append((float(line[2]), float(line[3])))
    for circ in re.findall(
        r'<(?:[\w]+:)?circle[^>]*\bcx="([^"]+)"\s+cy="([^"]+)"\s+r="([^"]+)"',
        inner,
    ):
        cx, cy, r = float(circ[0]), float(circ[1]), float(circ[2])
        coords.extend([(cx - r, cy - r), (cx + r, cy + r)])
    return coords


def _parse_view_transform(transform: str) -> tuple[float, float, float]:
    if re.search(r"scale\(\s*1\s*,\s*-1\s*\)", transform):
        raise ValueError("view-geometry still uses double scale(1,-1)")
    tm = re.search(r"translate\(([^,]+),([^)]+)\)", transform)
    if not tm:
        raise ValueError(f"missing translate in view-geometry transform: {transform!r}")
    vtx, vty = float(tm.group(1)), float(tm.group(2))
    sm = re.search(r"scale\(([^,)]+)\)", transform)
    scale = float(sm.group(1)) if sm else 1.0
    return vtx, vty, scale


def _view_page_boxes(
    svg_text: str, *, pad: float = 2.0
) -> dict[str, tuple[float, float, float, float]]:
    """Page-space bbox per view (single Y flip: inner ExportSVG scale(1,-1) only)."""
    boxes: dict[str, tuple[float, float, float, float]] = {}
    for view in ("front", "top", "right"):
        block = re.search(
            rf'<g class="view-{view}"[^>]*>.*?<g class="view-geometry" transform="([^"]+)">(.*?)</g>\s*</g>',
            svg_text,
            flags=re.DOTALL,
        )
        if not block:
            continue
        vtx, vty, scale = _parse_view_transform(block.group(1))
        coords = _parse_geom_coords(block.group(2))
        if not coords:
            continue
        xs = [vtx + x * scale for x, _ in coords]
        ys = [vty - y * scale for _, y in coords]
        boxes[view] = (min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad)
    return boxes


def _page_size(svg_text: str) -> tuple[float, float]:
    m = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg_text)
    if m:
        return float(m.group(1)), float(m.group(2))
    return 200.0, 200.0


def _rasterize_svg(svg_text: str, *, width: int = 1600):
    import resvg_py
    from PIL import Image

    png = bytes(resvg_py.svg_to_bytes(svg_string=svg_text, width=width, background="#ffffff"))
    img = Image.open(io.BytesIO(png)).convert("L")
    pw, _ph = _page_size(svg_text)
    scale = width / pw
    return img, scale


def _row_outline_spans(
    img, box: tuple[float, float, float, float], scale: float
) -> list[tuple[int, int, int, int]]:
    x0, y0, x1, y1 = (int(box[i] * scale) for i in range(4))
    x0 = max(0, x0)
    y0 = max(0, y0)
    spans: list[tuple[int, int, int, int]] = []
    for py in range(y0, min(y1, img.size[1])):
        xs = [px for px in range(x0, min(x1, img.size[0])) if img.getpixel((px, py)) < 200]
        if len(xs) >= 8:
            spans.append((py, min(xs), max(xs), max(xs) - min(xs)))
    return spans


def _path_to_page(
    x: float, y: float, vtx: float, vty: float, scale: float = 1.0
) -> tuple[float, float]:
    return vtx + x * scale, vty - y * scale


def _front_path_layout(svg_text: str) -> dict[str, float] | None:
    block = re.search(
        r'<g class="view-front"[^>]*data-vtx="([^"]+)" data-vty="([^"]+)"[^>]*>.*?'
        r'<g class="view-geometry" transform="([^"]+)">(.*?)</g>\s*</g>',
        svg_text,
        flags=re.DOTALL,
    )
    if not block:
        return None
    vtx, vty, scale = _parse_view_transform(block.group(3))
    coords = _parse_geom_coords(block.group(4))
    if not coords:
        return None
    xs = [p[0] for p in coords]
    ys = [p[1] for p in coords]
    mnx, mny, mxx, mxy = min(xs), min(ys), max(xs), max(ys)
    py_top = min(
        _path_to_page(mnx, mxy, vtx, vty, scale=scale)[1],
        _path_to_page(mxx, mxy, vtx, vty, scale=scale)[1],
    )
    py_bot = max(
        _path_to_page(mnx, mny, vtx, vty, scale=scale)[1],
        _path_to_page(mxx, mny, vtx, vty, scale=scale)[1],
    )
    return {
        "vtx": vtx,
        "vty": vty,
        "scale": scale,
        "mnx": mnx,
        "mny": mny,
        "mxx": mxx,
        "mxy": mxy,
        "py_top": py_top,
        "py_bot": py_bot,
        "cx_path": (mnx + mxx) / 2,
    }


def _expected_groove_page_y(
    layout: dict[str, float], *, groove_from_top_mm: float, groove_width_mm: float
) -> tuple[float, float, float]:
    mxy = layout["mxy"]
    vtx, vty = layout["vtx"], layout["vty"]
    scale = layout.get("scale", 1.0)
    cx_path = layout["cx_path"]
    groove_top_path = mxy - groove_from_top_mm
    groove_bot_path = groove_top_path - groove_width_mm
    _, gy_top = _path_to_page(cx_path, groove_top_path, vtx, vty, scale=scale)
    _, gy_bot = _path_to_page(cx_path, groove_bot_path, vtx, vty, scale=scale)
    return layout["py_top"], gy_top, gy_bot


def _close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol


def _dim_kind_map(dim_lines: list[dict]) -> dict[str, dict]:
    return {str(d["kind"]): d for d in dim_lines if d.get("kind")}


def _label_float(kind: str, dim_texts: list[dict]) -> float | None:
    for dt in dim_texts:
        if str(dt.get("kind", "")) == f"{kind}-label":
            m = _FLOAT_IN_LABEL.search(str(dt.get("label", "")))
            if m:
                return float(m.group(1))
    return None


def validate_drawing_layout(
    path: Path | str,
    *,
    groove_from_top_mm: float | None = None,
    page_margin: float = 2.0,
    measured: dict | None = None,
    raster_width: int = 1600,
) -> dict:
    """Raise ValueError if dimensions are clipped, overlapping, misaligned, or disagree with geometry."""
    text = Path(path).read_text(encoding="utf-8")
    pw, ph = _page_size(text)
    view_boxes = _view_page_boxes(text, pad=2.0)
    tight_view_boxes = _view_page_boxes(text, pad=0.0)
    dim_lines = _parse_dim_lines(text)
    dim_texts = _parse_dim_texts(text)
    view_labels = _parse_view_labels(text)
    all_texts = dim_texts + view_labels
    errors: list[str] = []
    tol_mm = 1.0

    if not _MARKER_ARROW.search(text):
        errors.append("missing arrow markers on dimension lines")

    text_bboxes: list[tuple[dict[str, float | str], tuple[float, float, float, float]]] = []
    for dt in all_texts:
        bb = _text_bbox(dt, pw, ph)
        text_bboxes.append((dt, bb))
        left, top, right, bottom = bb
        if (
            left < page_margin
            or top < page_margin
            or right > pw - page_margin
            or bottom > ph - page_margin
        ):
            errors.append(
                f"dim text {dt.get('kind')!r} bbox ({left:.1f},{top:.1f})-({right:.1f},{bottom:.1f}) "
                f"outside page margin"
            )

    # Reject any overlapping text boxes (including rotated text)
    for i in range(len(text_bboxes)):
        ti, bi = text_bboxes[i]
        for j in range(i + 1, len(text_bboxes)):
            tj, bj = text_bboxes[j]
            if _boxes_overlap(bi, bj):
                errors.append(
                    f"overlapping text boxes: {ti.get('kind') or ti.get('label')!r} "
                    f"and {tj.get('kind') or tj.get('label')!r}"
                )

    # Reject any text box that overlaps a view's geometry box
    for dt, bb in text_bboxes:
        for view, vbb in tight_view_boxes.items():
            if _boxes_overlap(bb, vbb):
                errors.append(
                    f"text {dt.get('kind') or dt.get('label')!r} overlaps {view} geometry box"
                )

    front = view_boxes.get("front")
    img, raster_scale = _rasterize_svg(text, width=raster_width)
    px_per_mm = raster_scale

    if groove_from_top_mm is not None and measured:
        gw = float(measured.get("groove_width_mm") or 0)
        gft = float(groove_from_top_mm)
        h_mm = float(measured.get("height_mm") or 0)
        layout = _front_path_layout(text)
        kinds = _dim_kind_map(dim_lines)

        if layout:
            view_scale = float(layout.get("scale", 1.0))
            span_tol = max(tol_mm, 0.5 * view_scale)
            exp_top, exp_gy_top, exp_gy_bot = _expected_groove_page_y(
                layout, groove_from_top_mm=gft, groove_width_mm=gw
            )
            gft_dim = kinds.get("groove-from-top")
            if gft_dim:
                y_post_top = min(float(gft_dim["y1"]), float(gft_dim["y2"]))
                y_groove_top = max(float(gft_dim["y1"]), float(gft_dim["y2"]))
                if not _close(y_post_top, exp_top, tol_mm):
                    errors.append("groove-from-top dim start not at post top")
                if not _close(y_groove_top, exp_gy_top, tol_mm):
                    errors.append("groove-from-top dim end not at groove top edge")

            gw_dim = kinds.get("groove-width")
            if gw_dim and gw > 0:
                y_gw = (float(gw_dim["y1"]) + float(gw_dim["y2"])) / 2
                exp_gw_mid = (exp_gy_top + exp_gy_bot) / 2
                if not _close(y_gw, exp_gw_mid, tol_mm):
                    errors.append("groove-width dim not aligned with groove band")
                span_gw = abs(float(gw_dim["x2"]) - float(gw_dim["x1"]))
                if not _close(span_gw, gw * view_scale, span_tol):
                    errors.append(
                        f"groove-width dim span {span_gw:.2f} != {gw * view_scale:.2f} (scale {view_scale})"
                    )

            gh_dim = kinds.get("height")
            if gh_dim and h_mm > 0:
                span = abs(float(gh_dim["y2"]) - float(gh_dim["y1"]))
                if not _close(span, h_mm * view_scale, span_tol):
                    errors.append(
                        f"height dim span {span:.2f} != {h_mm * view_scale:.2f} (scale {view_scale})"
                    )
                y_top_dim = min(float(gh_dim["y1"]), float(gh_dim["y2"]))
                if not _close(y_top_dim, exp_top, tol_mm):
                    errors.append("height dim top not at post top")

            if gft_dim and exp_gy_top > layout["py_bot"] - h_mm * view_scale * 0.35:
                errors.append("groove placement looks near bottom of post (expected near top)")

        if front:
            spans = _row_outline_spans(img, front, raster_scale)
            if spans:
                py_top_px = min(s[0] for s in spans)
                py_bot_px = max(s[0] for s in spans)
                if layout:
                    if not _close(py_top_px / px_per_mm, layout["py_top"], tol_mm + 0.5):
                        errors.append("raster post top does not match layout")
                    gft_dim = kinds.get("groove-from-top")
                    if gft_dim:
                        y_groove_top = max(float(gft_dim["y1"]), float(gft_dim["y2"]))
                        groove_px = y_groove_top * px_per_mm
                        span_px = py_bot_px - py_top_px
                        if groove_px - py_top_px > span_px * 0.55:
                            errors.append("groove dim sits below mid-post (upside-down layout?)")

        for key, meas_key, tol in (
            ("groove-from-top", "groove_from_top_mm", 0.08),
            ("groove-width", "groove_width_mm", 0.08),
            ("groove-depth", "groove_depth_mm", 0.08),
            ("height", "height_mm", 0.12),
        ):
            if meas_key not in (measured or {}):
                continue
            got = _label_float(key, dim_texts)
            if got is None:
                continue
            exp = float(measured[meas_key])
            if abs(got - exp) > tol:
                errors.append(f"dim label {key}={got} != measured {exp}")

        d_lbl = next((t for t in dim_texts if "Ø" in str(t.get("label", ""))), None)
        if d_lbl and measured.get("diameter_mm"):
            m = _FLOAT_IN_LABEL.search(str(d_lbl["label"]))
            if m and abs(float(m.group(1)) - float(measured["diameter_mm"])) > 0.12:
                errors.append("diameter label does not match measured diameter")

    elif groove_from_top_mm is not None:
        tagged_list = [d for d in dim_lines if d.get("kind") == "groove-from-top"]
        if tagged_list:
            d0 = tagged_list[0]
            layout = _front_path_layout(text)
            view_scale = float(layout.get("scale", 1.0)) if layout else 1.0
            span = abs(float(d0["y2"]) - float(d0["y1"]))
            if abs(span - groove_from_top_mm * view_scale) > max(0.35, 0.35 * view_scale):
                errors.append(
                    f"groove-from-top dim span {span:.2f} != {groove_from_top_mm * view_scale:.2f}"
                )
        else:
            errors.append("missing groove-from-top dimension")

    if errors:
        raise ValueError("; ".join(errors))

    return {
        "view_boxes": view_boxes,
        "dim_lines": dim_lines,
        "dim_texts": dim_texts,
        "page": (pw, ph),
        "px_per_mm": px_per_mm,
    }


def analyze_drawing_svg(path: Path | str) -> dict:
    text = Path(path).read_text(encoding="utf-8")
    geometry_paths = _geometry_path_count(text)
    return {
        "geometry_groups": text.count('class="view-geometry"'),
        "geometry_paths": geometry_paths,
        "dim_lines": len(re.findall(r'class="[^"]*\bdim-line\b', text)),
        "dim_arrows": len(_MARKER_ARROW.findall(text)),
        "dim_texts": text.count('class="dim-text"'),
        "view_labels": text.count('class="view-label"'),
        "raw_path_count": len(_PATH_TAG.findall(text)),
        "text": text,
    }
