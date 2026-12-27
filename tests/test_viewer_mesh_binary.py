"""Viewer mesh binary format round-trip."""

from __future__ import annotations

from fixtures.mesh_generators import bottle_opener_like

from agent_cad_library.point_change.mesh_binary import pack_mesh_binary, unpack_mesh_binary
from agent_cad_library.point_change.mesh_io import mesh_to_canonical


def test_mesh_binary_roundtrip():
    v, f = mesh_to_canonical(bottle_opener_like())
    data = pack_mesh_binary(v, f)
    v2, f2 = unpack_mesh_binary(data)
    assert v2.shape == v.shape
    assert f2.shape == f.shape
    assert (v2 == v).all()
    assert (f2 == f).all()