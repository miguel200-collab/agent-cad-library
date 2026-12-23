"""STL mesh checks for tests and e2e (single helper entry point)."""

from __future__ import annotations


def assert_stl_watertight(path: str) -> None:
    import trimesh

    mesh = trimesh.load(path, force="mesh")
    if not mesh.is_watertight:
        raise AssertionError(f"STL is not watertight: {path}")