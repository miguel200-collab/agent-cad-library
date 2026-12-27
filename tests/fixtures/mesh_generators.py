"""Procedural meshes for point-change tests (no third-party STL content)."""

from __future__ import annotations

import trimesh

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold


def _union(parts: list[trimesh.Trimesh]) -> trimesh.Trimesh:
    acc = None
    for p in parts:
        m = to_manifold(p)
        acc = m if acc is None else acc + m
    assert acc is not None
    return from_manifold(acc)


def bottle_opener_like() -> trimesh.Trimesh:
    """Pad + straight base + top hook (short-base acceptance analogue)."""
    pad = trimesh.creation.box([60, 100, 8]).apply_translation([30, 50, 4])
    straight = trimesh.creation.box([50, 90, 20]).apply_translation([25, 45, 18])
    hook = trimesh.creation.box([40, 40, 12]).apply_translation([20, 70, 32])
    return _union([pad, straight, hook])


def ring_opener_like() -> trimesh.Trimesh:
    base = trimesh.creation.box([70, 110, 6])
    arm_l = trimesh.creation.box([8, 50, 6]).apply_translation([10, -20, 3])
    arm_r = trimesh.creation.box([8, 50, 6]).apply_translation([52, -20, 3])
    cap = trimesh.creation.cylinder(radius=22, height=6).apply_translation([35, -5, 3])
    return _union([base, arm_l, arm_r, cap])


def shoehorn_like() -> trimesh.Trimesh:
    blade = trimesh.creation.box([40, 120, 4]).apply_translation([0, 40, 2])
    loop = trimesh.creation.torus(major_radius=15, minor_radius=4).apply_translation([0, -10, 8])
    tab = trimesh.creation.box([12, 20, 8]).apply_translation([0, 100, 4])
    return _union([blade, loop, tab])


def subdivided_sphere(tri_target: int) -> trimesh.Trimesh:
    m = trimesh.creation.icosphere(subdivisions=2, radius=10.0)
    while len(m.faces) < tri_target:
        m = m.subdivide()
        if len(m.faces) > tri_target * 1.5:
            break
    return m


def subdivided_sphere_near(tri_target: int, *, max_over: float = 1.08) -> trimesh.Trimesh:
    """Subdivide until face count is within max_over of tri_target."""
    m = trimesh.creation.icosphere(subdivisions=2, radius=10.0)
    while len(m.faces) < tri_target:
        m = m.subdivide()
        if len(m.faces) >= tri_target and len(m.faces) <= tri_target * max_over:
            break
        if len(m.faces) > tri_target * max_over:
            break
    return m