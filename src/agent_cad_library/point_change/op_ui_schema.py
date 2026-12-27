"""UI parameter ranges for the point-change viewer (aligned with engine ops)."""

from __future__ import annotations

from typing import Any

# Slider/number field definitions: key, label, min, max, step, default
ParamField = dict[str, Any]

OP_UI: dict[str, dict[str, Any]] = {
    "cut_slab": {
        "label": "Cut slab (translate upper part)",
        "fields": [
            {"key": "keep_below_z", "label": "Keep below Z (mm)", "min": -500, "max": 500, "step": 0.5, "default": 6},
            {"key": "keep_above_z", "label": "Keep above Z (mm)", "min": -500, "max": 500, "step": 0.5, "default": 14},
            {"key": "shift_mm", "label": "Upper shift (mm)", "min": -50, "max": 50, "step": 0.5, "default": 6},
        ],
    },
    "local_offset": {
        "label": "Local offset (thicken region)",
        "fields": [
            {"key": "thickness_mm", "label": "Thickness (mm)", "min": -5, "max": 5, "step": 0.1, "default": 0.8},
        ],
    },
    "blend_smooth": {
        "label": "Blend smooth (Z band)",
        "fields": [
            {"key": "z0", "label": "Blend Z start (mm)", "min": -500, "max": 500, "step": 0.5, "default": 8},
            {"key": "z1", "label": "Blend Z end (mm)", "min": -500, "max": 500, "step": 0.5, "default": 16},
            {"key": "dz", "label": "Sample dz (mm)", "min": 0.1, "max": 5, "step": 0.1, "default": 1.0},
            {"key": "x_count", "label": "X samples", "min": 5, "max": 80, "step": 1, "default": 40},
        ],
    },
    "add_ring": {
        "label": "Add ring (torus)",
        "fields": [
            {"key": "major_radius_mm", "label": "Major radius (mm)", "min": 1, "max": 80, "step": 0.5, "default": 18},
            {"key": "tube_radius_mm", "label": "Tube radius (mm)", "min": 0.5, "max": 20, "step": 0.25, "default": 3},
        ],
    },
    "fillet_region": {
        "label": "Fillet region (smooth vertices)",
        "fields": [
            {"key": "radius_mm", "label": "Radius (mm)", "min": 0.1, "max": 5, "step": 0.1, "default": 0.6},
        ],
    },
    "mirror": {
        "label": "Mirror across plane",
        "fields": [
            {"key": "plane_normal_x", "label": "Normal X", "min": -1, "max": 1, "step": 0.1, "default": 1},
            {"key": "plane_normal_y", "label": "Normal Y", "min": -1, "max": 1, "step": 0.1, "default": 0},
            {"key": "plane_normal_z", "label": "Normal Z", "min": -1, "max": 1, "step": 0.1, "default": 0},
            {"key": "union_mirrored_half", "label": "Union with original", "type": "bool", "default": True},
        ],
    },
}


def default_params_for_op(op: str) -> dict[str, Any]:
    spec = OP_UI.get(op, {})
    out: dict[str, Any] = {}
    for f in spec.get("fields", []):
        out[f["key"]] = f["default"]
    return out


def viewer_params_to_engine(op: str, raw: dict[str, Any]) -> dict[str, Any]:
    """Map viewer form keys to engine param keys."""
    if op == "mirror":
        if "plane_normal" in raw:
            return {
                k: v for k, v in raw.items() if not str(k).startswith("plane_normal_")
            }
        return {
            "plane_normal": [
                float(raw.get("plane_normal_x", 1)),
                float(raw.get("plane_normal_y", 0)),
                float(raw.get("plane_normal_z", 0)),
            ],
            "union_mirrored_half": bool(raw.get("union_mirrored_half", True)),
        }
    if op == "add_ring" and raw.get("recipe"):
        return dict(raw)
    return {k: v for k, v in raw.items() if not str(k).startswith("plane_normal_")}


def list_ops_for_viewer() -> list[str]:
    return sorted(OP_UI.keys())