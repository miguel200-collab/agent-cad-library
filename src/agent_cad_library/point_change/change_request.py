"""Versioned change-request JSON loading and validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA_VERSION = 1

_OP_ALIASES = {
    "thicken": "local_offset",
    "smooth": "blend_smooth",
    "fillet": "fillet_region",
    "cut": "cut_slab",
}

_STEP_KEYS = {
    "schema_version",
    "source_file_sha256",
    "op",
    "params",
    "selection",
    "region",
    "by",
    "ops",
    "camera",
    "note",
    "parent_variant_id",
}


def _expand_region(region: dict[str, Any] | None) -> dict[str, Any]:
    if not region:
        return {}
    out = dict(region)
    if "band" in out and "transition_band_mm" not in out:
        out["transition_band_mm"] = out.pop("band")
    else:
        out.pop("band", None)
    if "box" in out and "axis_aligned_box" not in out:
        mn, mx = out.pop("box")
        out["axis_aligned_box"] = {"min": list(mn), "max": list(mx)}
    else:
        out.pop("box", None)
    z_range = out.get("z_range")
    if isinstance(z_range, (list, tuple)) and len(z_range) == 2:
        out["z_range"] = {"z_min": z_range[0], "z_max": z_range[1]}
    return out


def _expand_step(step: dict[str, Any]) -> dict[str, Any]:
    op = _OP_ALIASES.get(str(step.get("op")), step.get("op"))
    params = dict(step.get("params") or {})
    if "by" in step and "thickness_mm" not in params and "radius_mm" not in params:
        if op == "fillet_region":
            params["radius_mm"] = step["by"]
        else:
            params["thickness_mm"] = step["by"]
    for key, value in step.items():
        if key not in _STEP_KEYS:
            params.setdefault(key, value)
    selection = step.get("selection")
    if selection is None and "region" in step:
        selection = step.get("region")
    if isinstance(selection, dict):
        selection = _expand_region(selection)
    return {"op": op, "params": params, "selection": selection or {}}


def expand_change_request(doc: dict[str, Any]) -> dict[str, Any]:
    """Accept a short op line and fill the schema v1 fields."""
    out = dict(doc)
    if "ops" in out:
        out["ops"] = [_expand_step(step) for step in out["ops"]]
        out.setdefault("op", "compose")
        out.setdefault("params", {})
        if "selection" not in out:
            out["selection"] = out["ops"][0]["selection"] if out["ops"] else {}
        out.setdefault("schema_version", SCHEMA_VERSION)
        return out
    if "op" not in out:
        return out
    step = _expand_step(out)
    out["op"] = step["op"]
    out["params"] = step["params"]
    out["selection"] = step["selection"]
    out.setdefault("schema_version", SCHEMA_VERSION)
    return out


def schema_path() -> Path:
    return Path(__file__).resolve().parents[3] / "schemas" / "change_request.v1.json"


def load_schema() -> dict[str, Any]:
    with open(schema_path(), encoding="utf-8") as fh:
        return json.load(fh)


def validate_change_request(doc: dict[str, Any]) -> None:
    Draft202012Validator(load_schema()).validate(expand_change_request(doc))


def load_change_request(path: str | Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    doc = expand_change_request(doc)
    validate_change_request(doc)
    return doc


def normalize_change_request(doc: dict[str, Any], *, source_hash: str) -> dict[str, Any]:
    out = expand_change_request(doc)
    out.setdefault("schema_version", SCHEMA_VERSION)
    # Keep a caller-supplied hash so apply can verify it. Fill only when absent.
    if "source_file_sha256" not in out:
        out["source_file_sha256"] = source_hash
    if "ops" in out and "op" not in out:
        out["op"] = "compose"
        out.setdefault("params", {})
        out.setdefault("selection", {})
    return out
