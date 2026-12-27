"""Procedural mesh generators hit requested triangle budgets."""

from __future__ import annotations

from fixtures.mesh_generators import subdivided_sphere, subdivided_sphere_near


def test_subdivided_sphere_near_2m_within_ten_percent():
    m = subdivided_sphere_near(2_000_000)
    nf = len(m.faces)
    assert abs(nf - 2_000_000) / 2_000_000 <= 0.10
    assert nf != len(subdivided_sphere(5_000_000).faces)


def test_subdivided_sphere_327k_exact():
    assert len(subdivided_sphere(327_680).faces) == 327_680