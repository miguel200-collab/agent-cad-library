"""Fail CI if committed third-party acceptance meshes, renders, or oversized fixtures appear."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

# SHA256 of LOCAL-ONLY uploaded CC BY-NC inputs, references, and preview images.
FORBIDDEN_SHA256 = frozenset(
    {
        "59fbbaff7974288f7542b953196f2a8af07b0fff285b34f16460884847d50adf",
        "8de5a17ee75ce57894674bccd51d65e2515a2cd25c5850d74f08dc71f0879b07",
        "8d32c6846fd77d77ed6a8ebe80b1ce9e5cfd2d0592ecee780ad9b9952e029280",
        "f1c03d0e30a85ee476b650abc9d4b56b6f34c85408ef24dc5f6c05173ff01cdc",
        "6be066190d1b0dc88384a39afe92571582e7f327badb0342cf60b1b95011183a",
        "c7442a51ac43c14901d2c7e5029ce29f791410ce11078689dd593bec6ecd3cf9",
        "79d9c07eb2e2331b12d37a3b4caefc293c4f226a4ffbcee005c58e138638e9c0",
        "c1db577c31ac36bb86e1fe5b86137c529eef4f5b72b049e9a772e233dbe4ad9b",
        "d8b2405dd94275d23b6323ca7dd6086ce7a2f615fc1018990a748bb5bcc9306f",
        "98de7957c3c99994a04f5288cd28a716cb15ab6d67cb2a0eac7e1780028adb67",
        "bf2a15189e8a8798fcbebaa28039553e05dcd0c40ebfc50bf00efe4942bad127",
        "56d9a11547d728ce751ebb911194386cfe315ab65c9aaad8d4325193556f75c1",
        "9ac9416a89e003257b3757892d339b14ab1ee3444bbb957eec2e3f6327663e9e",
        "4e11e4928ec6c68e95ea05dc0dbb52cdea002d408ec7809e793fdfbc3250ba76",
        "b89688b35a72825347fd04212373db122d7c7fa0d3a03c759e1cb494d4ea33d2",
    }
)

SCAN_GLOBS = (
    "**/*.stl",
    "**/*.3mf",
    "**/*.zip",
    "**/*.png",
    "**/*.jpg",
    "**/*.jpeg",
    "**/*.webp",
    "**/*.gif",
)
MAX_SCAN_BYTES = 2_000_000
MAX_FIXTURE_BYTES = 2_000_000
SKIP_DIRS = {".git", ".venv", "build", "dist", ".ruff_cache", ".pytest_cache"}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _iter_scanned() -> list[Path]:
    found: list[Path] = []
    for pattern in SCAN_GLOBS:
        for path in REPO.glob(pattern):
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            found.append(path)
    return found


@pytest.mark.parametrize("glob_pattern", SCAN_GLOBS)
def test_no_forbidden_or_oversized_private_artifacts(glob_pattern: str):
    offenders: list[str] = []
    for path in REPO.glob(glob_pattern):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > MAX_SCAN_BYTES:
            offenders.append(f"{path.relative_to(REPO)} ({size} bytes)")
        digest = _sha256(path)
        if digest in FORBIDDEN_SHA256:
            offenders.append(f"{path.relative_to(REPO)} sha256={digest}")
    assert not offenders, "Committed forbidden or oversized private artifacts:\n" + "\n".join(offenders)


def test_generated_fixture_meshes_stay_under_size_cap():
    root = REPO / "tests" / "fixtures"
    offenders = []
    for path in root.rglob("*"):
        if path.is_file() and path.stat().st_size > MAX_FIXTURE_BYTES:
            offenders.append(str(path.relative_to(REPO)))
    assert not offenders


def test_no_committed_private_fixtures_path():
    import subprocess

    listed = subprocess.check_output(["git", "ls-files"], cwd=REPO, text=True)
    offenders = [
        line
        for line in listed.splitlines()
        if "private-fixtures" in Path(line).parts or "private_fixtures" in Path(line).parts
    ]
    assert not offenders, "Committed files under a private fixtures path:\n" + "\n".join(offenders)


def test_guard_lists_inputs_references_and_images():
    assert len(FORBIDDEN_SHA256) >= 15
    assert any(h.startswith("f1c03d0e") for h in FORBIDDEN_SHA256)
    assert any(h.startswith("4e11e492") for h in FORBIDDEN_SHA256)
    scanned = _iter_scanned()
    assert scanned
