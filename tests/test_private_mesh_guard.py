"""Fail CI if committed third-party acceptance meshes or oversized fixtures appear."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

# SHA256 of LOCAL-ONLY uploaded CC BY-NC meshes (never commit these).
FORBIDDEN_SHA256 = frozenset(
    {
        "59fbbaff7974288f7542b953196f2a8af07b0fff285b34f16460884847d50adf",
        "8de5a17ee75ce57894674bccd51d65e2515a2cd25c5850d74f08dc71f0879b07",
        "8d32c6846fd77d77ed6a8ebe80b1ce9e5cfd2d0592ecee780ad9b9952e029280",
    }
)

MAX_FIXTURE_BYTES = 2_000_000


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@pytest.mark.parametrize(
    "glob_pattern",
    ["**/*.stl", "**/*.3mf", "**/*.zip"],
)
def test_no_forbidden_or_oversized_mesh_committed(glob_pattern: str):
    skip_dirs = {".git", ".venv", "build", "dist"}
    offenders: list[str] = []
    for path in REPO.glob(glob_pattern):
        if any(part in skip_dirs for part in path.parts):
            continue
        if "private-fixtures" in path.parts:
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > MAX_FIXTURE_BYTES:
            offenders.append(f"{path.relative_to(REPO)} ({size} bytes)")
        digest = _sha256(path)
        if digest in FORBIDDEN_SHA256:
            offenders.append(f"{path.relative_to(REPO)} sha256={digest}")
    assert not offenders, "Committed forbidden/large mesh files:\n" + "\n".join(offenders)