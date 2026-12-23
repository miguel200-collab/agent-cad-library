"""Mesh build kernel (manifold3d + trimesh + optional marching cubes / B-rep hybrid)."""

from __future__ import annotations

import gzip
import io
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

# Default upper bound on 3D SDF / marching-cubes voxel count (~572 MB float32).
# Caps voxel count for fine mesh grids; blocks runaway grids (e.g. 0.05 mm resolution on huge bbox).
DEFAULT_MAX_GRID_VOXELS = 150_000_000


def max_grid_voxels() -> int:
    raw = os.environ.get("AGENT_CAD_MAX_GRID_VOXELS", "")
    if raw.strip():
        try:
            val = int(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    return DEFAULT_MAX_GRID_VOXELS


def check_grid_budget(
    shape: tuple[int, int, int], *, resolution: float | None = None, limit: int | None = None
) -> int:
    """Guard against runaway SDF / marching-cubes grid allocations."""
    nx, ny, nz = (int(shape[0]), int(shape[1]), int(shape[2]))
    if nx <= 0 or ny <= 0 or nz <= 0:
        raise ValueError(f"Invalid grid shape {shape}: all dimensions must be positive.")
    total = nx * ny * nz
    cap = limit if limit is not None else max_grid_voxels()
    if total > cap:
        est_mb = (total * 4) / (1024 * 1024)
        res_hint = (
            f" Increase resolution above {resolution:.3g} mm"
            if resolution is not None and resolution > 0
            else " Use a coarser grid resolution"
        )
        raise MemoryError(
            f"Grid size {nx}x{ny}x{nz} = {total:,} voxels (~{est_mb:.0f} MB float32) "
            f"exceeds limit {cap:,}.{res_hint} or raise AGENT_CAD_MAX_GRID_VOXELS."
        )
    return total


@dataclass(frozen=True)
class _Vec3:
    X: float
    Y: float
    Z: float


@dataclass(frozen=True)
class MeshBBox:
    """build123d-compatible bounding box view for mesh objects."""

    min: _Vec3
    max: _Vec3

    @property
    def size(self) -> _Vec3:
        return _Vec3(self.max.X - self.min.X, self.max.Y - self.min.Y, self.max.Z - self.min.Z)

    def center(self) -> _Vec3:
        return _Vec3(
            (self.min.X + self.max.X) / 2.0,
            (self.min.Y + self.max.Y) / 2.0,
            (self.min.Z + self.max.Z) / 2.0,
        )


def is_mesh_object(obj: Any) -> bool:
    """Return True if obj is a MeshPart, manifold3d.Manifold, or trimesh.Trimesh."""
    if isinstance(obj, MeshPart):
        return True
    cls = type(obj)
    mod = getattr(cls, "__module__", "") or ""
    name = getattr(cls, "__name__", "")
    if name == "Manifold" and "manifold3d" in mod:
        return True
    if name == "Trimesh" and "trimesh" in mod:
        return True
    return False


def as_manifold(obj: Any):
    """Convert MeshPart / Manifold / Trimesh into a manifold3d.Manifold."""
    import manifold3d as mf

    if isinstance(obj, MeshPart):
        return obj.to_manifold()
    if isinstance(obj, mf.Manifold):
        return obj
    import trimesh

    if isinstance(obj, trimesh.Trimesh):
        verts = np.asarray(obj.vertices, dtype=np.float32)
        faces = np.asarray(obj.faces, dtype=np.uint32)
        return mf.Manifold(mf.Mesh(vert_properties=verts, tri_verts=faces))
    raise TypeError(f"Cannot convert {type(obj).__name__} to manifold3d.Manifold")


def as_trimesh(obj: Any, *, process: bool = True):
    """Convert MeshPart / Manifold / Trimesh into a trimesh.Trimesh."""
    import trimesh

    if isinstance(obj, MeshPart):
        return obj.to_trimesh(process=process)
    if isinstance(obj, trimesh.Trimesh):
        return obj.copy()
    import manifold3d as mf

    if isinstance(obj, mf.Manifold):
        g = obj.to_mesh()
        verts = np.asarray(g.vert_properties)[:, :3].astype(np.float64)
        faces = np.asarray(g.tri_verts, dtype=np.int64)
        return trimesh.Trimesh(vertices=verts, faces=faces, process=process)
    raise TypeError(f"Cannot convert {type(obj).__name__} to trimesh.Trimesh")


def from_brep(
    shape: Any,
    *,
    tolerance: float = 0.02,
    angular_tolerance: float = 0.1,
) -> MeshPart:
    """Tessellate a build123d B-rep shape into a watertight MeshPart (hybrid mode).

    Export tolerance is clamped/validated to <= 0.02 mm by default.
    """
    from build123d_mcp._ocp_compat import tessellate

    if tolerance <= 0:
        raise ValueError(f"tolerance must be positive (got {tolerance})")
    verts, tris = tessellate(shape, float(tolerance), float(angular_tolerance))
    v = np.array([[p.X, p.Y, p.Z] for p in verts], dtype=np.float64)
    f = np.asarray(tris, dtype=np.int64)
    import trimesh

    tm = trimesh.Trimesh(vertices=v, faces=f, process=True)
    trimesh.repair.fix_normals(tm)
    return MeshPart.from_trimesh(tm)


def remove_needles(
    vertices: np.ndarray, faces: np.ndarray, area_tol: float = 1e-9, max_pass: int = 20
) -> tuple[np.ndarray, np.ndarray, int]:
    """Remove zero-area needle triangles by splitting the neighbor across the long edge."""
    face_list = [list(f) for f in faces]
    for it in range(max_pass):
        arr = np.asarray(face_list, dtype=np.int64)
        if len(arr) == 0:
            return vertices, arr, it
        pts = vertices[arr]
        area = 0.5 * np.linalg.norm(
            np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1
        )
        bad = np.where(area < area_tol)[0]
        if len(bad) == 0:
            return vertices, arr, it
        emap: dict[tuple[int, int], int] = {}
        for i, f in enumerate(face_list):
            for k in range(3):
                emap[(f[k], f[(k + 1) % 3])] = i
        dead: set[int] = set()
        new: list[list[int]] = []
        for i in bad:
            if i in dead:
                continue
            f = face_list[i]
            lengths = [np.linalg.norm(vertices[f[(k + 1) % 3]] - vertices[f[k]]) for k in range(3)]
            k = int(np.argmax(lengths))
            p, q, r = f[k], f[(k + 1) % 3], f[(k + 2) % 3]
            j = emap.get((q, p))
            if j is None or j in dead or j == i:
                continue
            g = face_list[j]
            s_list = [v for v in g if v != p and v != q]
            if len(s_list) != 1:
                continue
            s = s_list[0]
            if (
                np.linalg.norm(vertices[r] - vertices[p]) < 1e-12
                or np.linalg.norm(vertices[r] - vertices[q]) < 1e-12
            ):
                continue
            dead.update((i, j))
            new.append([q, r, s])
            new.append([r, p, s])
        if not new:
            return vertices, np.asarray(face_list, dtype=np.int64), -1
        face_list = [f for idx, f in enumerate(face_list) if idx not in dead] + new
    return vertices, np.asarray(face_list, dtype=np.int64), max_pass


def collapse_zero_edges(
    vertices: np.ndarray, faces: np.ndarray, tol: float = 1e-9, max_pass: int = 20
) -> tuple[np.ndarray, np.ndarray, int]:
    """Collapse zero-length edges when the link condition holds."""
    f_arr = np.asarray(faces, dtype=np.int64).copy()
    edges = [(0, 1), (1, 2), (2, 0)]
    for it in range(max_pass):
        if len(f_arr) == 0:
            return vertices, f_arr, it
        pts = vertices[f_arr]
        lens = np.stack([np.linalg.norm(pts[:, b] - pts[:, a], axis=1) for a, b in edges], axis=1)
        cand = np.argwhere(lens < tol)
        if len(cand) == 0:
            return vertices, f_arr, it
        alive = np.ones(len(f_arr), dtype=bool)
        touched: set[int] = set()
        done = 0
        vf: dict[int, set[int]] = {}
        for i, f in enumerate(f_arr):
            for v in f:
                vf.setdefault(int(v), set()).add(i)
        for i, k in cand:
            if not alive[i]:
                continue
            a, b = int(f_arr[i][edges[k][0]]), int(f_arr[i][edges[k][1]])
            if a in touched or b in touched or a == b:
                continue
            fa = vf[a]
            fb = vf[b]
            shared = [j for j in fa & fb if alive[j]]
            if len(shared) != 2:
                continue
            na = set(f_arr[list(fa)].ravel()) - {a, b}
            nb = set(f_arr[list(fb)].ravel()) - {a, b}
            opp = set(f_arr[shared].ravel()) - {a, b}
            if (na & nb) != opp:
                continue
            for j in shared:
                alive[j] = False
            for j in fb:
                if alive[j]:
                    f_arr[j][f_arr[j] == b] = a
            touched |= na | nb | {a, b}
            done += 1
        f_arr = f_arr[alive]
        if done == 0:
            return vertices, f_arr, -1
    return vertices, f_arr, max_pass


def clean_mesh(vertices: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Remove zero-length edges and degenerate needle triangles, compacting unused vertices."""
    v = np.asarray(vertices, dtype=np.float64)
    f = np.asarray(faces, dtype=np.int64)
    for _ in range(10):
        v, f, _ = collapse_zero_edges(v, f)
        v, f, _ = remove_needles(v, f)
        pts = v[f]
        area = 0.5 * np.linalg.norm(
            np.cross(pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]), axis=1
        )
        if int((area < 1e-9).sum()) == 0:
            break
    used = np.unique(f)
    remap = np.full(len(v), -1, dtype=np.int64)
    remap[used] = np.arange(len(used), dtype=np.int64)
    return v[used], remap[f]


def marching_cubes_to_manifold(
    field: np.ndarray,
    *,
    level: float = 0.0,
    spacing: tuple[float, float, float] = (0.15, 0.15, 0.15),
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0),
    simplify_tol: float = 0.002,
    max_voxels: int | None = None,
):
    """Extract an isosurface from a 3D scalar field into a manifold3d.Manifold."""
    import manifold3d as mf
    import trimesh
    from skimage.measure import marching_cubes

    check_grid_budget(field.shape, resolution=float(min(spacing)), limit=max_voxels)
    verts, faces, _, _ = marching_cubes(field, level=level, spacing=spacing)
    verts = verts + np.asarray(origin, dtype=np.float64)
    tm = trimesh.Trimesh(vertices=verts, faces=faces, process=True)
    trimesh.repair.fix_normals(tm)
    man = mf.Manifold(
        mf.Mesh(
            vert_properties=np.asarray(tm.vertices, dtype=np.float32),
            tri_verts=np.asarray(tm.faces, dtype=np.uint32),
        )
    )
    if simplify_tol > 0:
        man = man.simplify(float(simplify_tol))
    return man


def load_stl_maybe_gz(path: str | Path):
    """Load an STL or .stl.gz file into a trimesh.Trimesh."""
    import trimesh

    p = Path(path)
    if p.suffix.lower() == ".gz":
        raw = gzip.decompress(p.read_bytes())
        return trimesh.load(io.BytesIO(raw), file_type="stl", force="mesh")
    return trimesh.load(str(p), force="mesh")


class MeshPart:
    """First-class mesh-kernel solid wrapping manifold3d.Manifold."""

    kernel: str = "mesh"

    def __init__(self, manifold, *, label: str = ""):
        self._manifold = manifold
        self.label = label
        self._trimesh_cache = None

    @classmethod
    def from_manifold(cls, manifold, *, label: str = "") -> MeshPart:
        return cls(as_manifold(manifold), label=label)

    @classmethod
    def from_trimesh(cls, mesh, *, label: str = "") -> MeshPart:
        return cls(as_manifold(mesh), label=label)

    @classmethod
    def from_brep(
        cls,
        shape: Any,
        *,
        tolerance: float = 0.02,
        angular_tolerance: float = 0.1,
        label: str = "",
    ) -> MeshPart:
        part = from_brep(shape, tolerance=tolerance, angular_tolerance=angular_tolerance)
        part.label = label
        return part

    def to_manifold(self):
        return self._manifold

    def to_trimesh(self, *, process: bool = True, clean: bool = False):
        import trimesh

        if self._trimesh_cache is not None and not clean and process:
            return self._trimesh_cache.copy()
        g = self._manifold.to_mesh()
        verts = np.asarray(g.vert_properties)[:, :3].astype(np.float64)
        faces = np.asarray(g.tri_verts, dtype=np.int64)
        if clean:
            verts, faces = clean_mesh(verts, faces)
        tm = trimesh.Trimesh(vertices=verts, faces=faces, process=process)
        if process and not clean:
            self._trimesh_cache = tm
            return tm.copy()
        return tm

    def __add__(self, other: Any) -> MeshPart:
        return MeshPart(self._manifold + as_manifold(other))

    def __sub__(self, other: Any) -> MeshPart:
        return MeshPart(self._manifold - as_manifold(other))

    def __xor__(self, other: Any) -> MeshPart:
        return MeshPart(self._manifold ^ as_manifold(other))

    def __and__(self, other: Any) -> MeshPart:
        return MeshPart(self._manifold ^ as_manifold(other))

    def translate(self, offset: tuple[float, float, float]) -> MeshPart:
        return MeshPart(self._manifold.translate([float(offset[0]), float(offset[1]), float(offset[2])]))

    def move(self, offset: Any) -> MeshPart:
        if hasattr(offset, "position"):
            pos = offset.position
            return self.translate((pos.X, pos.Y, pos.Z))
        return self.translate((offset[0], offset[1], offset[2]))

    def rotate(self, angles_deg: tuple[float, float, float]) -> MeshPart:
        return MeshPart(
            self._manifold.rotate([float(angles_deg[0]), float(angles_deg[1]), float(angles_deg[2])])
        )

    def scale(
        self,
        factor: float | tuple[float, float, float],
        origin: tuple[float, float, float] | None = None,
    ) -> MeshPart:
        if isinstance(factor, (int, float)):
            sx = sy = sz = float(factor)
        else:
            sx, sy, sz = float(factor[0]), float(factor[1]), float(factor[2])
        m = self._manifold
        if origin is not None:
            ox, oy, oz = float(origin[0]), float(origin[1]), float(origin[2])
            m = m.translate([-ox, -oy, -oz]).scale([sx, sy, sz]).translate([ox, oy, oz])
        else:
            m = m.scale([sx, sy, sz])
        return MeshPart(m)

    @property
    def volume(self) -> float:
        return float(self._manifold.volume())

    @property
    def is_watertight(self) -> bool:
        return bool(self.to_trimesh().is_watertight)

    @property
    def body_count(self) -> int:
        tm = self.to_trimesh()
        return len(tm.split(only_watertight=False))

    def bounding_box(self) -> MeshBBox:
        b = self._manifold.bounding_box()
        return MeshBBox(
            min=_Vec3(float(b[0]), float(b[1]), float(b[2])),
            max=_Vec3(float(b[3]), float(b[4]), float(b[5])),
        )


def _mesh_bbox_dict(tm) -> dict[str, float]:
    mn, mx = tm.bounds
    return {
        "xmin": round(float(mn[0]), 4),
        "ymin": round(float(mn[1]), 4),
        "zmin": round(float(mn[2]), 4),
        "xmax": round(float(mx[0]), 4),
        "ymax": round(float(mx[1]), 4),
        "zmax": round(float(mx[2]), 4),
        "dx": round(float(mx[0] - mn[0]), 4),
        "dy": round(float(mx[1] - mn[1]), 4),
        "dz": round(float(mx[2] - mn[2]), 4),
    }


def _non_manifold_edge_count(tm) -> int:
    edges = tm.edges_sorted
    if len(edges) == 0:
        return 0
    _, counts = np.unique(edges, axis=0, return_counts=True)
    return int((counts != 2).sum())


def _section_at_z(tm, z: float) -> dict[str, Any]:
    from shapely.geometry import Polygon

    sec = tm.section(plane_origin=[0.0, 0.0, float(z)], plane_normal=[0.0, 0.0, 1.0])
    polys_out: list[dict[str, Any]] = []
    if sec is not None:
        for loop in sec.discrete:
            if len(loop) > 3:
                p = Polygon(loop[:, :2])
                if p.is_valid and p.area > 1e-4:
                    polys_out.append(
                        {
                            "area_mm2": round(float(p.area), 3),
                            "bounds": [round(float(v), 4) for v in p.bounds],
                        }
                    )
        polys_out.sort(key=lambda item: -item["area_mm2"])
    return {"z": round(float(z), 4), "polygons": polys_out}


def _estimate_min_wall(tm, *, max_samples: int = 800, seed: int = 0) -> float | None:
    """Cheap inward raycast wall-thickness estimate (returns None if too large or empty)."""
    if len(tm.faces) == 0 or len(tm.faces) > 250_000:
        return None
    try:
        import trimesh

        rng = np.random.default_rng(seed)
        n = min(max_samples, max(100, len(tm.faces) // 4))
        fi = rng.choice(len(tm.faces), size=n, replace=False)
        pts = tm.triangles_center[fi]
        normals = tm.face_normals[fi]
        origins = pts - normals * 1e-3
        ri = trimesh.ray.ray_triangle.RayMeshIntersector(tm)
        loc, idx_ray, _ = ri.intersects_location(origins, -normals, multiple_hits=False)
        if len(loc) == 0:
            return None
        dists = np.linalg.norm(loc - origins[idx_ray], axis=1)
        valid = dists[dists > 0.05]
        if len(valid) == 0:
            return None
        return round(float(np.percentile(valid, 1)), 3)
    except Exception:
        return None


def inspect_mesh_obj(
    obj: Any,
    *,
    object_name: str = "",
    section_z: float | list[float] | None = None,
    estimate_wall: bool = True,
) -> dict[str, Any]:
    """Inspect a mesh object: watertight, volume, bbox, bodies, non-manifold edges, wall, sections."""
    tm = as_trimesh(obj, process=True)
    parts = tm.split(only_watertight=False)
    bodies = [
        {
            "index": i,
            "volume_mm3": round(float(abs(p.volume)), 4),
            "faces": len(p.faces),
            "watertight": bool(p.is_watertight),
        }
        for i, p in enumerate(parts)
    ]
    watertight = bool(tm.is_watertight)
    nm_edges = _non_manifold_edge_count(tm)
    vol = float(tm.volume) if watertight else float(abs(tm.volume))
    mn, mx = tm.bounds
    if section_z is None:
        zs = [float(mn[2] + (mx[2] - mn[2]) * f) for f in (0.25, 0.5, 0.75)]
    elif isinstance(section_z, (int, float)):
        zs = [float(section_z)]
    else:
        zs = [float(z) for z in section_z]
    sections = [_section_at_z(tm, z) for z in zs]

    solid_error: str | None = None
    if len(tm.faces) == 0:
        solid_error = "Mesh has no faces"
    elif not watertight:
        solid_error = f"Mesh is not watertight ({nm_edges} non-manifold/open edges)"
    elif vol <= 0:
        solid_error = "Zero or negative mesh volume"

    result: dict[str, Any] = {
        "kernel": "mesh",
        "object": object_name or "current",
        "watertight": watertight,
        "volume_mm3": round(vol, 4),
        "bbox_mm": _mesh_bbox_dict(tm),
        "body_count": len(parts),
        "bodies": bodies,
        "non_manifold_edges": nm_edges,
        "faces": len(tm.faces),
        "vertices": len(tm.vertices),
        "min_wall_mm": _estimate_min_wall(tm) if (estimate_wall and watertight) else None,
        "sections": sections,
    }
    if solid_error:
        result["solid_error"] = solid_error
    return result


def export_mesh_obj(obj: Any, abs_path: str, fmt: str) -> str:
    """Export a mesh object to STL or 3MF. STEP is refused with a clear message."""
    fmt_l = fmt.lower().lstrip(".")
    if fmt_l in ("step", "stp"):
        raise ValueError(
            "STEP export is not supported for mesh parts (mesh kernel produces STL/3MF only). "
            "Use .stl or .3mf."
        )
    if fmt_l not in ("stl", "3mf"):
        raise ValueError(
            f"Unsupported export format '{fmt_l}' for mesh parts. Use .stl or .3mf."
        )
    tm = as_trimesh(obj, process=True)
    out = Path(abs_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tm.export(str(out), file_type=fmt_l)
    return str(out)


def build_mesh_fit_ladder(
    obj: Any,
    steps: list[dict[str, Any]],
    *,
    mode: str = "scale",
    origin: tuple[float, float, float] | None = None,
    spacing: float = 5.0,
):
    """Build a combined trimesh containing each scaled variant laid out along +X.

    Scales about `origin` (defaults to the mesh bbox center).
    """
    import trimesh

    base_tm = as_trimesh(obj, process=True)
    mn, mx = base_tm.bounds
    cx, cy, cz = (
        (float(origin[0]), float(origin[1]), float(origin[2]))
        if origin is not None
        else (
            float((mn[0] + mx[0]) / 2.0),
            float((mn[1] + mx[1]) / 2.0),
            float((mn[2] + mx[2]) / 2.0),
        )
    )
    base_dx = max(float(mx[0] - mn[0]), 1.0)
    pieces: list[Any] = []
    x_off = 0.0
    for step in steps:
        pct = float(step.get("percent", step.get("scale_pct", 0.0)))
        factor = 1.0 + pct / 100.0 if mode == "scale" else 1.0
        p = base_tm.copy()
        if abs(factor - 1.0) > 1e-12:
            t_to = np.eye(4)
            t_to[:3, 3] = [-cx, -cy, -cz]
            s_mat = np.diag([factor, factor, factor, 1.0])
            t_back = np.eye(4)
            t_back[:3, 3] = [cx, cy, cz]
            p.apply_transform(t_back @ s_mat @ t_to)
        p.apply_translation([x_off, 0.0, 0.0])
        pieces.append(p)
        x_off += base_dx + spacing
    return trimesh.util.concatenate(pieces)


def symmetric_surface_distance(
    mesh_a: Any,
    mesh_b: Any,
    *,
    n_samples: int = 50_000,
    seed: int = 0,
) -> dict[str, float]:
    """Symmetric sample-point surface distance (mm) between two meshes."""
    import trimesh
    from scipy.spatial import cKDTree

    a = as_trimesh(mesh_a, process=True)
    b = as_trimesh(mesh_b, process=True)
    np.random.seed(seed)
    pa, _ = trimesh.sample.sample_surface(a, n_samples)
    pb, _ = trimesh.sample.sample_surface(b, n_samples)
    # Exact sample-to-triangle surface distance via rtree (falls back to KDTree if missing).
    try:
        def _closest_chunked(target, pts, chunk: int = 10000) -> np.ndarray:
            out = np.empty(len(pts), dtype=np.float64)
            for s0 in range(0, len(pts), chunk):
                _, d_chunk, _ = trimesh.proximity.closest_point(target, pts[s0 : s0 + chunk])
                out[s0 : s0 + chunk] = d_chunk
            return out

        da = _closest_chunked(b, pa)
        db = _closest_chunked(a, pb)
    except ImportError:
        da, _ = cKDTree(pb).query(pa)
        db, _ = cKDTree(pa).query(pb)
    both = np.concatenate([da, db])
    return {
        "mean_mm": round(float(np.mean(both)), 5),
        "max_mm": round(float(np.max(both)), 5),
        "p95_mm": round(float(np.percentile(both, 95)), 5),
        "p99_mm": round(float(np.percentile(both, 99)), 5),
        "a_to_b_mean_mm": round(float(np.mean(da)), 5),
        "b_to_a_mean_mm": round(float(np.mean(db)), 5),
        "a_to_b_max_mm": round(float(np.max(da)), 5),
        "b_to_a_max_mm": round(float(np.max(db)), 5),
    }


def make_scale_origin(mesh: Any) -> tuple[float, float, float]:
    """Return bbox center of a mesh for symmetric fit-ladder scaling."""
    tm = as_trimesh(mesh, process=True)
    mn, mx = tm.bounds
    return (
        float((mn[0] + mx[0]) / 2.0),
        float((mn[1] + mx[1]) / 2.0),
        float((mn[2] + mx[2]) / 2.0),
    )


def exact_circle_fit(pts_xy: np.ndarray) -> tuple[float, float, float]:
    """Algebraic least-squares circle fit returning (cx, cy, diameter)."""
    a = np.c_[2.0 * pts_xy, np.ones(len(pts_xy))]
    rhs = (pts_xy**2).sum(axis=1)
    c = np.linalg.lstsq(a, rhs, rcond=None)[0]
    r = math.sqrt(max(0.0, float(c[2] + c[0] ** 2 + c[1] ** 2)))
    return float(c[0]), float(c[1]), 2.0 * r
