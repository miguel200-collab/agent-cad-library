"""Procedural mesh generators hit requested triangle budgets."""

from __future__ import annotations

from fixtures.mesh_generators import subdivided_sphere, subdivided_sphere_near


def test_subdivided_sphere_near_2m_exact():
    m = subdivided_sphere_near(2_000_000)
    assert len(m.faces) == 2_000_000
    assert len(m.faces) != len(subdivided_sphere(5_000_000).faces)


def test_subdivided_sphere_327k_exact():
    assert len(subdivided_sphere(327_680).faces) == 327_680