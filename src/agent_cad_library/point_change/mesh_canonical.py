"""Canonical float32 mesh representation for deterministic I/O and unchanged-region checks."""

from __future__ import annotations

import hashlib
import struct
from typing import Any

import numpy as np


def canonical_vertices(vertices: np.ndarray) -> np.ndarray:
    v = np.asarray(vertices, dtype=np.float32)
    if v.ndim != 2 or v.shape[1] != 3:
        raise ValueError("vertices must be Nx3")
    return np.ascontiguousarray(v)


def canonical_faces(faces: np.ndarray) -> np.ndarray:
    f = np.asarray(faces, dtype=np.uint32)
    if f.ndim != 2 or f.shape[1] != 3:
        raise ValueError("faces must be Nx3")
    return np.ascontiguousarray(f)


def triangle_centroids(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    tri = vertices[faces]
    return tri.mean(axis=1)


def vertices_fingerprint(vertices: np.ndarray) -> bytes:
    return canonical_vertices(vertices).tobytes()


def mesh_content_hash(vertices: np.ndarray, faces: np.ndarray) -> str:
    h = hashlib.sha256()
    h.update(vertices_fingerprint(vertices))
    h.update(canonical_faces(faces).tobytes())
    return h.hexdigest()


def max_vertex_deviation(
    a: np.ndarray, b: np.ndarray, *, atol: float = 1e-5
) -> float:
    """Max Euclidean distance between corresponding vertices (same count/order)."""
    aa = np.asarray(a, dtype=np.float64)
    bb = np.asarray(b, dtype=np.float64)
    if aa.shape != bb.shape:
        return float("inf")
    d = np.linalg.norm(aa - bb, axis=1)
    return float(d.max()) if len(d) else 0.0


def float32_bytes_equal(a: np.ndarray, b: np.ndarray) -> bool:
    return vertices_fingerprint(a) == vertices_fingerprint(b)


def pack_stl_binary(vertices: np.ndarray, faces: np.ndarray) -> bytes:
    """Minimal binary STL bytes with fixed header (deterministic)."""
    v = canonical_vertices(vertices)
    f = canonical_faces(faces)
    tag = b"point-change-stl-v1"
    header = tag + b"\0" * (80 - len(tag))
    n_tri = struct.pack("<I", len(f))
    chunks = [header, n_tri]
    for tri in f:
        pts = v[tri]
        normal = np.cross(pts[1] - pts[0], pts[2] - pts[0]).astype(np.float32)
        nlen = float(np.linalg.norm(normal))
        if nlen > 1e-12:
            normal /= nlen
        else:
            normal[:] = 0
        chunks.append(normal.astype("<f4").tobytes())
        for p in pts:
            chunks.append(p.astype("<f4").tobytes())
        chunks.append(struct.pack("<H", 0))
    return b"".join(chunks)