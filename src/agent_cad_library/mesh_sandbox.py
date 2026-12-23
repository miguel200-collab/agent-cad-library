"""Mesh-kernel sandbox configuration (extends build123d_mcp.security allowlist)."""

from __future__ import annotations

MESH_ALLOWED_IMPORTS = frozenset(
    {
        "manifold3d",
        "trimesh",
        "numpy",
        "scipy",
        "shapely",
        "skimage",
    }
)


def enable_mesh_sandbox() -> None:
    """Allow mesh-mode libraries in the existing build sandbox without relaxing safety rules.

    Filesystem, network, shell, pickle, open/eval/exec/compile/getattr/vars, and dunder
    traversal remain blocked identically to the B-rep sandbox.
    """
    from build123d_mcp import security

    security.EXTRA_ALLOWED_IMPORTS.update(MESH_ALLOWED_IMPORTS)
