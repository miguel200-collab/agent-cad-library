"""Versioned change-request JSON loading and validation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA_VERSION = 1


def schema_path() -> Path:
    return Path(__file__).resolve().parents[3] / "schemas" / "change_request.v1.json"


def load_schema() -> dict[str, Any]:
    with open(schema_path(), encoding="utf-8") as fh:
        return json.load(fh)


def validate_change_request(doc: dict[str, Any]) -> None:
    Draft202012Validator(load_schema()).validate(doc)


def load_change_request(path: str | Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    validate_change_request(doc)
    return doc


def normalize_change_request(doc: dict[str, Any], *, source_hash: str) -> dict[str, Any]:
    out = dict(doc)
    out.setdefault("schema_version", SCHEMA_VERSION)
    # Keep a caller-supplied hash so apply can verify it. Fill only when absent.
    if "source_file_sha256" not in out:
        out["source_file_sha256"] = source_hash
    if "ops" in out and "op" not in out:
        out["op"] = "compose"
        out.setdefault("params", {})
        out.setdefault("selection", {})
    return out
