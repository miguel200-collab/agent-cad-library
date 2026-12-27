"""Compact binary mesh wire format for the viewer (canonical face ids)."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import trimesh

from agent_cad_library.point_change.mesh_io import load_mesh, mesh_to_canonical

MAGIC = b"PCMV"
VERSION = 1
_HEADER = struct.Struct("<4sIIII")


def pack_mesh_binary(vertices: np.ndarray, faces: np.ndarray) -> bytes:
    v = np.asarray(vertices, dtype=np.float32)
    f = np.asarray(faces, dtype=np.uint32)
    header = _HEADER.pack(MAGIC, VERSION, len(v), len(f), 0)
    return header + v.tobytes() + f.tobytes()


def unpack_mesh_binary(data: bytes) -> tuple[np.ndarray, np.ndarray]:
    magic, ver, nv, nf, _ = _HEADER.unpack_from(data, 0)
    if magic != MAGIC or ver != VERSION:
        raise ValueError("Invalid PCM mesh binary")
    off = _HEADER.size
    v = np.frombuffer(data, dtype=np.float32, count=nv * 3, offset=off).reshape(nv, 3)
    off += nv * 12
    f = np.frombuffer(data, dtype=np.uint32, count=nf * 3, offset=off).reshape(nf, 3)
    return v, f


def mesh_path_to_binary(path: str | Path) -> bytes:
    tm = load_mesh(path, process=False)
    v, f = mesh_to_canonical(tm)
    return pack_mesh_binary(v, f)


def binary_to_trimesh(data: bytes) -> trimesh.Trimesh:
    v, f = unpack_mesh_binary(data)
    return trimesh.Trimesh(vertices=v, faces=f, process=False)