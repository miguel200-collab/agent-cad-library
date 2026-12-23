"""Export helpers — format from file extension."""

from __future__ import annotations

from pathlib import Path


def format_from_path(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    mapping = {
        ".step": "step",
        ".stp": "step",
        ".stl": "stl",
        ".3mf": "3mf",
        ".svg": "svg",
        ".dxf": "dxf",
        ".png": "png",
        ".pdf": "pdf",
    }
    if ext not in mapping:
        raise ValueError(
            f"Unknown export extension '{ext}'. Use .step, .stl, .3mf, .svg, .pdf, or .png"
        )
    return mapping[ext]