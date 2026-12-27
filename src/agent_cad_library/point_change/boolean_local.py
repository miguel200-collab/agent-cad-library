"""Local mesh boolean that copies untouched triangles unchanged."""

from __future__ import annotations

import numpy as np
import shapely
import trimesh
from shapely.geometry import Point, Polygon

from agent_cad_library.point_change.mesh_geom import weld_mesh


def _basis(tri: np.ndarray):
    normal = np.cross(tri[1] - tri[0], tri[2] - tri[0])
    length = float(np.linalg.norm(normal))
    if length < 1e-14:
        return None
    normal = normal / length
    edge = tri[1] - tri[0]
    edge = edge / max(float(np.linalg.norm(edge)), 1e-15)
    return tri[0], edge, np.cross(normal, edge), normal


def _to2(pts: np.ndarray, basis) -> np.ndarray:
    origin, axis_u, axis_v, _normal = basis
    delta = np.asarray(pts, dtype=np.float64) - origin
    return np.c_[delta @ axis_u, delta @ axis_v]


def _to3(pts2: np.ndarray, basis) -> np.ndarray:
    origin, axis_u, axis_v, _normal = basis
    pts2 = np.asarray(pts2, dtype=np.float64)
    return origin + pts2[:, 0:1] * axis_u + pts2[:, 1:2] * axis_v


def _point_in_tri(pt: np.ndarray, tri: np.ndarray, basis, eps: float = 1e-7) -> bool:
    poly = Polygon(_to2(tri, basis))
    return bool(poly.buffer(eps).covers(Point(_to2([pt], basis)[0])))


def _project_to_plane(pt: np.ndarray, tri: np.ndarray) -> np.ndarray:
    basis = _basis(tri)
    if basis is None:
        return np.asarray(pt, dtype=np.float64)
    origin, _u, _v, normal = basis
    pt = np.asarray(pt, dtype=np.float64)
    return pt - normal * float((pt - origin) @ normal)


def _snap_intersection(pt: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    basis_a, basis_b = _basis(a), _basis(b)
    pt = np.asarray(pt, dtype=np.float64)
    if basis_a is not None and basis_b is not None:
        normal_a, normal_b = basis_a[3], basis_b[3]
        direction = np.cross(normal_a, normal_b)
        denom = float(direction @ direction)
        if denom > 1e-16:
            # Closest point on the intersection line of the two triangle planes.
            rhs = np.array(
                [
                    float(normal_a @ basis_a[0]),
                    float(normal_b @ basis_b[0]),
                    float(direction @ pt),
                ]
            )
            mat = np.vstack([normal_a, normal_b, direction])
            try:
                pt = np.linalg.solve(mat, rhs)
            except np.linalg.LinAlgError:
                pt = 0.5 * (_project_to_plane(pt, a) + _project_to_plane(pt, b))
        else:
            pt = 0.5 * (_project_to_plane(pt, a) + _project_to_plane(pt, b))
    for tri in (a, b):
        for vertex in tri:
            if float(np.linalg.norm(pt - vertex)) <= 1e-4:
                return np.asarray(vertex, dtype=np.float64)
    return np.round(pt, 6)


def _tri_tri_segment(a: np.ndarray, b: np.ndarray, eps: float = 1e-8):
    basis_a, basis_b = _basis(a), _basis(b)
    if basis_a is None or basis_b is None:
        return None
    normal_a, normal_b = basis_a[3], basis_b[3]
    dist_a = (b - a[0]) @ normal_a
    dist_b = (a - b[0]) @ normal_b
    if np.all(dist_a > eps) or np.all(dist_a < -eps) or np.all(dist_b > eps) or np.all(dist_b < -eps):
        return None
    if float(np.max(np.abs(dist_a))) <= eps and float(np.max(np.abs(dist_b))) <= eps:
        return None
    hits: list[np.ndarray] = []

    def edge_hits(tri: np.ndarray, dist: np.ndarray) -> None:
        for i in range(3):
            p, q = tri[i], tri[(i + 1) % 3]
            dp, dq = float(dist[i]), float(dist[(i + 1) % 3])
            if abs(dp) <= eps:
                hits.append(p)
            if dp * dq < 0.0:
                t = dp / (dp - dq)
                hits.append(p + t * (q - p))

    edge_hits(a, dist_b)
    edge_hits(b, dist_a)
    uniq: list[np.ndarray] = []
    for pt in hits:
        if all(float(np.linalg.norm(pt - other)) > 1e-7 for other in uniq):
            uniq.append(np.asarray(pt, dtype=np.float64))
    kept = [pt for pt in uniq if _point_in_tri(pt, a, basis_a) and _point_in_tri(pt, b, basis_b)]
    if len(kept) < 2:
        return None
    best = max(
        ((i, j) for i in range(len(kept)) for j in range(i + 1, len(kept))),
        key=lambda ij: float(np.linalg.norm(kept[ij[0]] - kept[ij[1]])),
    )
    if float(np.linalg.norm(kept[best[0]] - kept[best[1]])) < 1e-8:
        return None
    snapped = np.vstack([_snap_intersection(kept[best[0]], a, b), _snap_intersection(kept[best[1]], a, b)])
    if float(np.linalg.norm(snapped[0] - snapped[1])) < 1e-8:
        return None
    return snapped


def _split_triangle(tri: np.ndarray, segments: list[np.ndarray]) -> list[np.ndarray]:
    basis = _basis(tri)
    if basis is None:
        return []
    poly = Polygon(_to2(tri, basis))
    if (not poly.is_valid) or poly.area < 1e-14:
        return []
    lines = [poly.boundary]
    edge_pts: list[np.ndarray] = []
    for seg in segments:
        edge_pts.extend([seg[0], seg[1]])
        p2 = _to2(seg, basis)
        if float(np.linalg.norm(p2[0] - p2[1])) < 1e-9:
            continue
        lines.append(shapely.geometry.LineString(p2))
    if edge_pts:
        coords = list(poly.exterior.coords)
        ring: list[np.ndarray] = []
        pts2 = _to2(np.asarray(edge_pts), basis)
        for i in range(3):
            a = np.asarray(coords[i])
            b = np.asarray(coords[i + 1])
            ring.append(a)
            ab = b - a
            lab2 = float(np.dot(ab, ab))
            hits = []
            for pt in pts2:
                if lab2 < 1e-16:
                    continue
                t = float(np.dot(pt - a, ab) / lab2)
                if 1e-7 < t < 1.0 - 1e-7 and float(np.linalg.norm(a + t * ab - pt)) < 1e-5:
                    hits.append((t, pt))
            for _t, pt in sorted(hits, key=lambda item: item[0]):
                ring.append(np.asarray(pt))
        ring.append(ring[0])
        lines[0] = shapely.geometry.LineString(ring)
    merged = shapely.union_all(lines)
    if merged.is_empty:
        return [np.array(tri, dtype=np.float64, copy=True)]
    geoms = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
    geoms = [g for g in geoms if (not g.is_empty) and g.geom_type == "LineString" and g.length > 1e-9]
    if not geoms:
        return [np.array(tri, dtype=np.float64, copy=True)]
    pieces: list[np.ndarray] = []
    for geom in shapely.polygonize(geoms).geoms:
        if geom.area < 1e-12 or not poly.buffer(1e-8).covers(geom.centroid):
            continue
        for tri2 in shapely.constrained_delaunay_triangles(geom).geoms:
            coords = np.asarray(tri2.exterior.coords)[:3]
            p3 = _to3(coords, basis)
            normal = np.cross(p3[1] - p3[0], p3[2] - p3[0])
            if float(normal @ basis[3]) < 0.0:
                p3 = p3[[0, 2, 1]]
            projected = np.vstack([_project_to_plane(pt, tri) for pt in p3])
            pieces.append(np.round(projected, 6))
    return pieces or [np.array(tri, dtype=np.float64, copy=True)]


def _classify_inside(solid: trimesh.Trimesh, points: np.ndarray, normals: np.ndarray, eps: float = 1e-4) -> np.ndarray:
    probe = np.asarray(points, dtype=np.float64) - eps * np.asarray(normals, dtype=np.float64)
    return np.asarray(solid.contains(probe), dtype=bool)


def _candidate_pairs(base_tris: np.ndarray, tool_tris: np.ndarray, base_idx: np.ndarray, tool_mesh: trimesh.Trimesh):
    tree = tool_mesh.triangles_tree
    for i in base_idx:
        tri = base_tris[int(i)]
        bounds = (
            float(tri[:, 0].min()),
            float(tri[:, 1].min()),
            float(tri[:, 2].min()),
            float(tri[:, 0].max()),
            float(tri[:, 1].max()),
            float(tri[:, 2].max()),
        )
        for j in tree.intersection(bounds):
            other = tool_tris[int(j)]
            if np.any(tri.max(0) < other.min(0) - 1e-7) or np.any(other.max(0) < tri.min(0) - 1e-7):
                continue
            yield int(i), int(j)


def _cluster_segments(
    base_segs: dict[int, list[np.ndarray]],
    tool_segs: dict[int, list[np.ndarray]],
    tol: float,
) -> None:
    pts: list[np.ndarray] = []
    for segs in list(base_segs.values()) + list(tool_segs.values()):
        for seg in segs:
            pts.append(seg[0])
            pts.append(seg[1])
    if not pts:
        return
    arr = np.asarray(pts, dtype=np.float64)
    parent = np.arange(len(arr))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = int(parent[i])
        return i

    from scipy.spatial import cKDTree

    for i, j in cKDTree(arr).query_pairs(tol):
        ri, rj = find(int(i)), find(int(j))
        if ri != rj:
            parent[rj] = ri
    groups: dict[int, list[int]] = {}
    for i in range(len(arr)):
        groups.setdefault(find(i), []).append(i)
    reps = np.array(arr, copy=True)
    for members in groups.values():
        reps[members] = np.round(arr[members].mean(axis=0), 6)
    lookup = {tuple(np.round(arr[i], 6)): reps[i] for i in range(len(arr))}

    def mapped(pt: np.ndarray) -> np.ndarray:
        key = tuple(np.round(pt, 6))
        return np.asarray(lookup.get(key, pt), dtype=np.float64)

    for segs in list(base_segs.values()) + list(tool_segs.values()):
        for seg in segs:
            seg[0] = mapped(seg[0])
            seg[1] = mapped(seg[1])


def _edge_hits(tri: np.ndarray, pts: np.ndarray, eps: float = 1e-5) -> list[np.ndarray]:
    hits: list[np.ndarray] = []
    for pt in pts:
        for i in range(3):
            a, b = tri[i], tri[(i + 1) % 3]
            ab = b - a
            lab = float(np.linalg.norm(ab))
            if lab < 1e-12:
                continue
            t = float(np.dot(pt - a, ab) / (lab * lab))
            if t <= 1e-6 or t >= 1.0 - 1e-6:
                continue
            if float(np.linalg.norm(a + t * ab - pt)) <= eps:
                hits.append(pt)
                break
    return hits


def _snap_new_vertices(mesh: trimesh.Trimesh, base: trimesh.Trimesh, tol: float) -> trimesh.Trimesh:
    """Merge cut vertices that landed within tol of an original vertex or of each other."""
    from scipy.spatial import cKDTree

    verts = np.asarray(mesh.vertices, dtype=np.float64).copy()
    original = np.asarray(base.vertices, dtype=np.float64)
    tree = cKDTree(original)
    dist, idx = tree.query(verts, k=1)
    is_original = dist <= 1e-8
    near = (dist <= tol) & ~is_original
    verts[near] = original[idx[near]]

    new_idx = np.where(~is_original & ~near)[0]
    if len(new_idx):
        new_tree = cKDTree(verts[new_idx])
        parent = np.arange(len(new_idx))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = int(parent[i])
            return i

        for a, b in new_tree.query_pairs(tol):
            ra, rb = find(int(a)), find(int(b))
            if ra != rb:
                parent[rb] = ra
        groups: dict[int, list[int]] = {}
        for i in range(len(new_idx)):
            groups.setdefault(find(i), []).append(i)
        for members in groups.values():
            canon = np.round(verts[new_idx[members]].mean(axis=0), 6)
            verts[new_idx[members]] = canon
    mesh = mesh.copy()
    mesh.vertices = verts
    return mesh


def local_boolean(base: trimesh.Trimesh, tool: trimesh.Trimesh, mode: str = "union") -> trimesh.Trimesh:
    """Union, difference, or intersection. Triangles outside the tool box stay bit-identical."""
    if mode not in {"union", "difference", "intersection"}:
        raise ValueError(f"unknown boolean mode '{mode}'")
    base_w = weld_mesh(base)
    tool_w = weld_mesh(tool)
    base_tris = np.asarray(base_w.vertices, dtype=np.float64)[np.asarray(base_w.faces)]
    tool_tris = np.asarray(tool_w.vertices, dtype=np.float64)[np.asarray(tool_w.faces)]
    tool_min, tool_max = tool_w.bounds
    base_min, base_max = base_w.bounds
    base_cand = np.all(base_tris.max(1) >= tool_min - 1e-6, axis=1) & np.all(
        base_tris.min(1) <= tool_max + 1e-6, axis=1
    )
    tool_cand = np.all(tool_tris.max(1) >= base_min - 1e-6, axis=1) & np.all(
        tool_tris.min(1) <= base_max + 1e-6, axis=1
    )

    base_segs: dict[int, list[np.ndarray]] = {int(i): [] for i in np.where(base_cand)[0]}
    tool_segs: dict[int, list[np.ndarray]] = {int(j): [] for j in np.where(tool_cand)[0]}
    for i, j in _candidate_pairs(base_tris, tool_tris, np.where(base_cand)[0], tool_w):
        if j not in tool_segs:
            continue
        seg = _tri_tri_segment(base_tris[i], tool_tris[j])
        if seg is None:
            continue
        base_segs[i].append(seg)
        tool_segs[j].append(seg)

    cut_pts: list[np.ndarray] = []
    for segs in list(base_segs.values()) + list(tool_segs.values()):
        for seg in segs:
            cut_pts.append(seg[0])
            cut_pts.append(seg[1])
    if cut_pts:
        pts = np.unique(np.round(np.asarray(cut_pts, dtype=np.float64), 6), axis=0)
        for i in list(base_segs):
            for pt in _edge_hits(base_tris[i], pts):
                base_segs[i].append(np.vstack([pt, pt]))
        for j in list(tool_segs):
            for pt in _edge_hits(tool_tris[j], pts):
                tool_segs[j].append(np.vstack([pt, pt]))

    out: list[np.ndarray] = []
    if mode != "intersection":
        for i, tri in enumerate(base_tris):
            if not base_cand[i]:
                out.append(np.array(tri, dtype=np.float64, copy=True))

    base_n = np.cross(base_tris[:, 1] - base_tris[:, 0], base_tris[:, 2] - base_tris[:, 0])
    base_n /= np.maximum(np.linalg.norm(base_n, axis=1, keepdims=True), 1e-15)
    for i in np.where(base_cand)[0]:
        pieces = _split_triangle(base_tris[int(i)], base_segs[int(i)])
        if not pieces:
            continue
        cents = np.array([piece.mean(0) for piece in pieces])
        normals = np.repeat(base_n[int(i)][None, :], len(pieces), axis=0)
        inside = _classify_inside(tool_w, cents, normals)
        for piece, is_inside in zip(pieces, inside):
            if mode in ("union", "difference") and not bool(is_inside):
                out.append(piece)
            elif mode == "intersection" and bool(is_inside):
                out.append(piece)

    tool_n = np.cross(tool_tris[:, 1] - tool_tris[:, 0], tool_tris[:, 2] - tool_tris[:, 0])
    tool_n /= np.maximum(np.linalg.norm(tool_n, axis=1, keepdims=True), 1e-15)
    for j, tri in enumerate(tool_tris):
        pieces = _split_triangle(tri, tool_segs[int(j)]) if tool_cand[j] else [np.array(tri, copy=True)]
        if not pieces:
            continue
        cents = np.array([piece.mean(0) for piece in pieces])
        normals = np.repeat(tool_n[j][None, :], len(pieces), axis=0)
        inside = _classify_inside(base_w, cents, normals)
        for piece, is_inside in zip(pieces, inside):
            if mode == "union" and not bool(is_inside):
                out.append(piece)
            elif mode == "difference" and bool(is_inside):
                out.append(np.array(piece[::-1], dtype=np.float64, copy=True))
            elif mode == "intersection" and bool(is_inside):
                out.append(piece)

    verts: list[np.ndarray] = []
    faces: list[list[int]] = []
    for tri in out:
        start = len(verts)
        verts.extend(np.asarray(tri, dtype=np.float64))
        faces.append([start, start + 1, start + 2])
    mesh = trimesh.Trimesh(vertices=np.asarray(verts), faces=np.asarray(faces), process=False)
    mesh = _snap_new_vertices(mesh, base_w, tol=2e-3)
    mesh = weld_mesh(mesh)
    mesh.update_faces(mesh.area_faces >= 1e-10)
    mesh.remove_unreferenced_vertices()
    mesh = weld_mesh(mesh)
    mesh.update_faces(mesh.nondegenerate_faces() & mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    return mesh
