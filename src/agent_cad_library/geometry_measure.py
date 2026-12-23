"""Measure key dimensions from solid geometry (not caller-supplied strings)."""

from __future__ import annotations

import math
from typing import Any


def measure_part(shape, *, multi_body: bool = False) -> dict[str, Any]:
    if multi_body:
        try:
            solids = list(shape.solids())
        except Exception:
            solids = []
        if len(solids) > 1:
            return {
                "diameter_mm": None,
                "height_mm": None,
                "volume_mm3": round(float(shape.volume), 4),
                "faces": len(shape.faces()),
                "groove_width_mm": None,
                "groove_depth_mm": None,
                "groove_from_top_mm": None,
                "multi_body": True,
                "body_count": len(solids),
            }

    bb = shape.bounding_box()
    dx = float(bb.max.X - bb.min.X)
    dy = float(bb.max.Y - bb.min.Y)
    dz = float(bb.max.Z - bb.min.Z)
    z_top = float(bb.max.Z)
    z_bot = float(bb.min.Z)

    diameter = round(max(dx, dy), 2)
    height = round(dz, 2)
    volume = float(shape.volume)
    faces = len(shape.faces())

    groove_width, groove_depth, groove_from_top = _measure_groove_faces(shape, z_top, z_bot)

    cyl_vol = math.pi * (diameter / 2) ** 2 * height
    removed = cyl_vol - volume

    return {
        "diameter_mm": diameter,
        "height_mm": height,
        "volume_mm3": round(volume, 4),
        "faces": faces,
        "groove_width_mm": groove_width,
        "groove_depth_mm": groove_depth,
        "groove_from_top_mm": groove_from_top,
        "material_removed_mm3": round(removed, 4) if removed > 0 else 0.0,
        "multi_body": False,
    }


def _measure_groove_faces(
    shape, z_top: float, z_bot: float
) -> tuple[float | None, float | None, float | None]:
    """Measure a true annular ring groove on a cylindrical post (reject non-groove features)."""
    up_faces: list[tuple[float, float]] = []
    down_faces: list[tuple[float, float]] = []
    radial: list[tuple[float, float]] = []

    bb = shape.bounding_box()
    r_outer = max(float(bb.max.X - bb.min.X), float(bb.max.Y - bb.min.Y)) / 2.0
    cap_area = math.pi * r_outer**2
    cx_bb = float((bb.min.X + bb.max.X) / 2.0)
    cy_bb = float((bb.min.Y + bb.max.Y) / 2.0)

    for face in shape.faces():
        try:
            c = face.center()
            n = face.normal_at(c)
            nz = float(n.Z)
            nr = math.hypot(float(n.X), float(n.Y))
            if abs(nz) > 0.95:
                # Must be centered on the part axis (rules out off-axis pockets/ears/pegs)
                off_center = math.hypot(float(c.X) - cx_bb, float(c.Y) - cy_bb)
                if off_center > max(0.25, r_outer * 0.08):
                    continue
                area = float(face.area)
                if z_bot + 0.05 < float(c.Z) < z_top - 0.05 and area < cap_area * 0.75:
                    if nz > 0.95:
                        up_faces.append((float(c.Z), area))
                    else:
                        down_faces.append((float(c.Z), area))
            if nr > 0.85:
                radial.append((float(c.Z), math.hypot(float(c.X) - cx_bb, float(c.Y) - cy_bb)))
        except Exception:
            continue

    # A real annular ring groove has a downward-facing top wall (z_upper) and an
    # upward-facing bottom wall (z_lower) with matching annular areas.
    if not up_faces or not down_faces:
        return None, None, None

    groove_width = groove_depth = groove_from_top = None
    z_upper = z_lower = None
    for z_hi, area_hi in sorted(down_faces, key=lambda item: -item[0]):
        for z_lo, area_lo in sorted(up_faces, key=lambda item: -item[0]):
            if z_lo >= z_hi:
                continue
            span = round(z_hi - z_lo, 4)
            if not (0.05 < span < 5.0):
                continue
            # Opposing groove walls must have matching area
            if max(area_hi, area_lo) > 1.25 * max(min(area_hi, area_lo), 1e-6):
                continue
            # Check inner cylindrical radius strictly smaller than r_outer in this band
            z_lo_b = z_lo - 0.05
            z_hi_b = z_hi + 0.05
            band_radii = sorted(
                {round(r, 4) for z, r in radial if z_lo_b <= z <= z_hi_b and 0.01 < r < r_outer - 0.05}
            )
            if not band_radii:
                continue
            r_in = band_radii[0]
            expected_annulus = math.pi * (r_outer**2 - r_in**2)
            # Reject if face area does not match the full 360-degree annulus
            if abs(area_hi - expected_annulus) > 0.25 * max(expected_annulus, 1e-6):
                continue
            z_upper, z_lower = z_hi, z_lo
            groove_width = round(span, 2)
            groove_from_top = round(z_top - z_hi, 2)
            groove_depth = round(r_outer - r_in, 2)
            break
        if groove_width is not None:
            break

    if z_upper is None or z_lower is None:
        return None, None, None

    return groove_width, groove_depth, groove_from_top


def expected_post_volume(
    diameter: float,
    height: float = 20.0,
    groove_width: float = 1.0,
    groove_depth: float = 1.0,
    groove_from_top: float = 5.0,
) -> float:
    del groove_from_top  # axial placement does not change removed volume
    r = diameter / 2
    cyl = math.pi * r**2 * height
    ring = math.pi * (r**2 - (r - groove_depth) ** 2) * groove_width
    return cyl - ring