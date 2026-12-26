"""Point-and-change mesh edit engine (local selection-based edits for STL/3MF)."""

from agent_cad_library.point_change.apply import apply_change, apply_change_request
from agent_cad_library.point_change.change_request import (
    load_change_request,
    validate_change_request,
)

__all__ = [
    "apply_change",
    "apply_change_request",
    "load_change_request",
    "validate_change_request",
]