"""Cache op results by input mesh hash, op, params, and selection."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

_MEMORY: dict[str, tuple[np.ndarray, np.ndarray, dict[str, Any]]] = {}
STATS = {"hits": 0, "misses": 0, "computes": 0}


def cache_dir() -> Path:
    root = os.environ.get("POINT_CHANGE_CACHE")
    path = Path(root) if root else Path.home() / ".cache" / "point_change"
    path.mkdir(parents=True, exist_ok=True)
    return path


def reset_stats() -> None:
    STATS["hits"] = 0
    STATS["misses"] = 0
    STATS["computes"] = 0


def clear_cache() -> None:
    _MEMORY.clear()
    reset_stats()


def mesh_hash(mesh: trimesh.Trimesh) -> str:
    verts = np.ascontiguousarray(np.asarray(mesh.vertices, dtype=np.float64))
    faces = np.ascontiguousarray(np.asarray(mesh.faces, dtype=np.int64))
    digest = hashlib.sha256()
    digest.update(verts.tobytes())
    digest.update(faces.tobytes())
    return digest.hexdigest()


def cache_key(mesh: trimesh.Trimesh, op: str, params: dict[str, Any], selection: dict[str, Any]) -> str:
    payload = {
        "version": 12,
        "mesh": mesh_hash(mesh),
        "op": op,
        "params": params,
        "selection": selection,
    }
    blob = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def lookup(key: str) -> tuple[trimesh.Trimesh, dict[str, Any]] | None:
    cached = _MEMORY.get(key)
    if cached is None:
        path = cache_dir() / f"{key}.npz"
        meta_path = cache_dir() / f"{key}.json"
        if path.exists() and meta_path.exists():
            data = np.load(path)
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            cached = (data["vertices"], data["faces"], meta)
            _MEMORY[key] = cached
    if cached is None:
        STATS["misses"] += 1
        return None
    STATS["hits"] += 1
    verts, faces, meta = cached
    mesh = trimesh.Trimesh(vertices=verts.copy(), faces=faces.copy(), process=False)
    return mesh, dict(meta)


def store(key: str, mesh: trimesh.Trimesh, meta: dict[str, Any]) -> None:
    verts = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.faces, dtype=np.int64)
    _MEMORY[key] = (verts, faces, dict(meta))
    np.savez(cache_dir() / f"{key}.npz", vertices=verts, faces=faces)
    (cache_dir() / f"{key}.json").write_text(json.dumps(meta, default=str), encoding="utf-8")
    STATS["computes"] += 1
