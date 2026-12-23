"""Short error codes for MCP tool responses."""

from __future__ import annotations

import json
from typing import Any


def err(code: str, message: str, **extra: Any) -> str:
    payload = {"ok": False, "error": code, "message": message, **extra}
    return json.dumps(payload, separators=(",", ":"))


def ok(**fields: Any) -> str:
    payload = {"ok": True, **fields}
    return json.dumps(payload, separators=(",", ":"))


def classify_execute_result(raw: str) -> tuple[str | None, str]:
    """Return (error_code, message) when raw is an error string; else (None, raw)."""
    if raw.startswith("Error: SyntaxError") or raw.startswith("Error: IndentationError"):
        return "E_SYNTAX", raw.split("\n", 1)[0].removeprefix("Error: ")
    if raw.startswith("Error: ExecutionTimeout"):
        return "E_TIMEOUT", raw.split("\n", 1)[0].removeprefix("Error: ")
    if raw.startswith("Constraint failed"):
        return "E_RUNTIME", raw.split("\n", 1)[0]
    if raw.startswith("Error:"):
        return "E_RUNTIME", raw.split("\n", 1)[0].removeprefix("Error: ")
    return None, raw


def classify_value_error(exc: ValueError) -> str:
    msg = str(exc)
    if "Unknown parameters" in msg or "Unknown parameter" in msg:
        return "E_UNKNOWN_PARAM"
    if "Unknown part" in msg or "Unknown model" in msg or "not found" in msg.lower():
        return "E_NOT_FOUND"
    return "E_RUNTIME"


def _coincident_hint(msg: str) -> str:
    return (
        f"{msg}. If two bodies share a coincident tangent or 45-degree cone face "
        "(common in OCCT booleans), nudge one face by ~0.005 mm (e.g. +0.005 * sqrt(2) "
        "on the cone constant) and rebuild."
    )


def not_solid_message(shape) -> str | None:
    try:
        from agent_cad_library.mesh_kernel import is_mesh_object

        if is_mesh_object(shape):
            if not shape.is_watertight:
                return "Mesh is not watertight"
            if shape.volume <= 0:
                return "Zero or negative mesh volume"
            return None
        solids = shape.solids()
        if not solids:
            return _coincident_hint("Shape has no solids")
        if hasattr(shape, "is_valid") and not shape.is_valid:
            return _coincident_hint("Solid failed B-rep validity check")
        if len(solids) > 1:
            return None
        vol = shape.volume
        if vol is None or vol <= 0:
            return _coincident_hint("Zero or negative volume")
    except Exception as e:
        return str(e)
    return None