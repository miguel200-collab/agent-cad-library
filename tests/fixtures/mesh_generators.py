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
    mesh = _union([pad, straight, hook])
    # Mid-edge vertices so a Z selection can move the straight section.
    for _ in range(2):
        mesh = mesh.subdivide()
    return mesh


def ring_opener_like() -> trimesh.Trimesh:
    base = trimesh.creation.box([70, 110, 6])
    arm_l = trimesh.creation.box([8, 50, 6]).apply_translation([10, -20, 3])
    arm_r = trimesh.creation.box([8, 50, 6]).apply_translation([52, -20, 3])
    cap = trimesh.creation.cylinder(radius=22, height=6).apply_translation([35, -5, 3])
    return _union([base, arm_l, arm_r, cap])


def shoehorn_like() -> trimesh.Trimesh:
    blade = trimesh.creation.box([40, 120, 4]).apply_translation([0, 40, 2])
    loop = trimesh.creation.torus(major_radius=12, minor_radius=4).apply_translation([0, -8, 2])
    tab = trimesh.creation.box([12, 20, 8]).apply_translation([0, 96, 4])
    return _union([blade, loop, tab])


def subdivided_sphere(tri_target: int) -> trimesh.Trimesh:
    m = trimesh.creation.icosphere(subdivisions=2, radius=10.0)
    while len(m.faces) < tri_target:
        m = m.subdivide()
        if len(m.faces) > tri_target * 1.5:
            break
    return m


def subdivided_sphere_near(tri_target: int, *, tolerance: float = 0.10) -> trimesh.Trimesh:
    """Uniform subdivisions; quadric-decimate when the next subdiv overshoots the target budget."""
    m = trimesh.creation.icosphere(subdivisions=2, radius=10.0)
    while len(m.faces) < tri_target:
        nxt = m.subdivide()
        if len(nxt.faces) > tri_target * (1 + tolerance):
            import fast_simplification as fs

            tgt = int(tri_target)
            v_out, f_out = fs.simplify(nxt.vertices, nxt.faces, target_count=tgt)
            return trimesh.Trimesh(vertices=v_out, faces=f_out, process=False)
        m = nxt
        if abs(len(m.faces) - tri_target) / tri_target <= tolerance:
            return m
    return m