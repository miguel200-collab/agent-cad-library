"""Compact inspect payload for the active solid."""

from __future__ import annotations

import json
from typing import Any

from agent_cad_library.errors import not_solid_message


def _bbox_mm(shape) -> dict[str, float]:
    bb = shape.bounding_box()
    return {
        "xmin": round(float(bb.min.X), 4),
        "ymin": round(float(bb.min.Y), 4),
        "zmin": round(float(bb.min.Z), 4),
        "xmax": round(float(bb.max.X), 4),
        "ymax": round(float(bb.max.Y), 4),
        "zmax": round(float(bb.max.Z), 4),
        "dx": round(float(bb.max.X - bb.min.X), 4),
        "dy": round(float(bb.max.Y - bb.min.Y), 4),
        "dz": round(float(bb.max.Z - bb.min.Z), 4),
    }


def inspect_shape(
    session, object_name: str = "", *, section_z: float | list[float] | None = None
) -> dict[str, Any]:
    if object_name:
        shape = session.objects.get(object_name)
        if shape is None:
            raise ValueError(f"Unknown object '{object_name}'")
    else:
        shape = session.current_shape
    if shape is None:
        raise ValueError("No shape in session")

    from agent_cad_library.mesh_kernel import inspect_mesh_obj, is_mesh_object

    if is_mesh_object(shape):
        return inspect_mesh_obj(shape, object_name=object_name, section_z=section_z)

    bodies = []
    try:
        for i, solid in enumerate(shape.solids()):
            bodies.append(
                {
                    "index": i,
                    "volume_mm3": round(float(solid.volume), 4),
                    "faces": len(solid.faces()),
                }
            )
    except Exception:
        bodies = []

    ns_err = not_solid_message(shape)
    result: dict[str, Any] = {
        "kernel": "brep",
        "object": object_name or "current",
        "bodies": bodies,
        "volume_mm3": round(float(shape.volume), 4) if bodies else None,
        "bbox_mm": _bbox_mm(shape),
        "faces": len(shape.faces()) if hasattr(shape, "faces") else None,
    }
    if ns_err:
        result["solid_error"] = ns_err
    return result


def inspect_json(
    session, object_name: str = "", *, section_z: float | list[float] | None = None
) -> str:
    return json.dumps(
        inspect_shape(session, object_name=object_name, section_z=section_z),
        separators=(",", ":"),
    )