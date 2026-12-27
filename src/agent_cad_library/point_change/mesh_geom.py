"""Shared mesh geometry helpers: weld, volume, clip, loft, zipper."""

from __future__ import annotations

import numpy as np
import trimesh


def nearest_on_surface(mesh: trimesh.Trimesh, points: np.ndarray, *, radius: float = 0.25):
    """Closest point within radius. Farther points return radius+1 and triangle -1.

    trimesh's unbounded query grows the search box to the nearest vertex. On a
    dense mesh that pulls huge candidate sets for points that sit off the kept
    surface, which exhausted memory on the loop-arm restore. Restore only needs
    to know whether a point is within a few tenths of a millimetre.
    """
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    closest = pts.copy()
    dist = np.full(len(pts), float(radius) + 1.0, dtype=np.float64)
    tri_id = np.full(len(pts), -1, dtype=np.int64)
    if len(pts) == 0 or len(mesh.faces) == 0:
        return closest, dist, tri_id
    tree = mesh.triangles_tree
    tris = np.asarray(mesh.triangles, dtype=np.float64)
    ids, counts = tree.intersection_v(pts - radius, pts + radius)
    ids = np.asarray(ids, dtype=np.int64)
    counts = np.asarray(counts, dtype=np.int64)
    # Batch closest-point queries. A Python call per point dominated restore on
    # large meshes, and an unbounded search exhausted memory.
    owners = []
    faces = []
    start = 0
    for i, count in enumerate(counts):
        count = int(count)
        if count:
            chosen = ids[start : start + count]
            owners.append(np.full(count, i, dtype=np.int64))
            faces.append(chosen)
        start += count
    if owners:
        owner = np.concatenate(owners)
        face_ids = np.concatenate(faces)
        hits = np.empty((len(owner), 3), dtype=np.float64)
        delta = np.empty(len(owner), dtype=np.float64)
        chunk = 100_000
        for start in range(0, len(owner), chunk):
            stop = min(start + chunk, len(owner))
            hits[start:stop] = trimesh.triangles.closest_point(
                tris[face_ids[start:stop]], pts[owner[start:stop]]
            )
            delta[start:stop] = np.linalg.norm(hits[start:stop] - pts[owner[start:stop]], axis=1)
        order = np.lexsort((delta, owner))
        ranked = owner[order]
        first = np.ones(len(order), dtype=bool)
        first[1:] = ranked[1:] != ranked[:-1]
        best = order[first]
        keep = delta[best] <= radius
        chosen = best[keep]
        dist[owner[chosen]] = delta[chosen]
        tri_id[owner[chosen]] = face_ids[chosen]
        closest[owner[chosen]] = hits[chosen]
    return closest, dist, tri_id


def weld_mesh(tm: trimesh.Trimesh) -> trimesh.Trimesh:
    """Weld coincident vertices. Same definition is used for volume and watertight checks."""
    out = tm.copy()
    # Tight merge: default trimesh tolerance can collapse nearby but distinct seam vertices.
    out.merge_vertices(digits_vertex=6)
    out.update_faces(out.unique_faces())
    out.remove_unreferenced_vertices()
    return out


def triangle_soup(tm: trimesh.Trimesh) -> np.ndarray:
    v = np.asarray(tm.vertices, dtype=np.float32)
    f = np.asarray(tm.faces, dtype=np.int64)
    return np.ascontiguousarray(v[f])


def signed_volume_mm3(tm: trimesh.Trimesh) -> float:
    """Signed volume of a welded triangle mesh (divergence theorem)."""
    welded = weld_mesh(tm)
    v = np.asarray(welded.vertices, dtype=np.float64)
    f = np.asarray(welded.faces, dtype=np.int64)
    if len(f) == 0:
        return 0.0
    a = v[f[:, 0]]
    b = v[f[:, 1]]
    c = v[f[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)


def edge_counts(tm: trimesh.Trimesh) -> np.ndarray:
    welded = weld_mesh(tm)
    if len(welded.faces) == 0:
        return np.zeros(0, dtype=np.int64)
    _, counts = np.unique(welded.edges_sorted, axis=0, return_counts=True)
    return counts


def is_watertight_welded(tm: trimesh.Trimesh) -> bool:
    counts = edge_counts(tm)
    return bool(len(counts) > 0 and np.all(counts == 2))


def body_count_welded(tm: trimesh.Trimesh) -> int:
    welded = weld_mesh(tm)
    if len(welded.faces) == 0:
        return 0
    return int(len(welded.split(only_watertight=False)))


def clip_keep(mesh: trimesh.Trimesh, origin, normal) -> trimesh.Trimesh:
    """Keep the positive half-space. Triangles fully on the keep side stay unchanged."""
    v = np.asarray(mesh.vertices, dtype=np.float64)
    f = np.asarray(mesh.faces, dtype=np.int64)
    n = np.asarray(normal, dtype=np.float64)
    n = n / max(float(np.linalg.norm(n)), 1e-15)
    o = np.asarray(origin, dtype=np.float64)
    signed = (v - o) @ n
    new_verts = [v[i].copy() for i in range(len(v))]
    out_faces: list[list[int]] = []
    edge_pts: dict[tuple[int, int], int] = {}

    def interp(i: int, j: int) -> int:
        key = (i, j) if i < j else (j, i)
        if key in edge_pts:
            return edge_pts[key]
        si, sj = float(signed[i]), float(signed[j])
        t = si / (si - sj)
        p = v[i] + t * (v[j] - v[i])
        p = p - n * ((p - o) @ n)
        idx = len(new_verts)
        new_verts.append(p)
        edge_pts[key] = idx
        return idx

    for tri in f:
        ids = [int(x) for x in tri]
        inside = signed[tri] >= -1e-10
        cnt = int(inside.sum())
        if cnt == 3:
            out_faces.append(ids)
            continue
        if cnt == 0:
            continue
        poly: list[int] = []
        for k in range(3):
            i = ids[k]
            j = ids[(k + 1) % 3]
            if signed[i] >= -1e-10:
                poly.append(i)
            if (signed[i] >= -1e-10) != (signed[j] >= -1e-10):
                poly.append(interp(i, j))
        clean: list[int] = []
        for p in poly:
            if not clean or clean[-1] != p:
                clean.append(p)
        if len(clean) >= 2 and clean[0] == clean[-1]:
            clean = clean[:-1]
        if len(clean) == 3:
            out_faces.append(clean)
        elif len(clean) == 4:
            out_faces.append([clean[0], clean[1], clean[2]])
            out_faces.append([clean[0], clean[2], clean[3]])
    out = trimesh.Trimesh(
        vertices=np.asarray(new_verts, dtype=np.float64),
        faces=np.asarray(out_faces, dtype=np.int64),
        process=False,
    )
    out.remove_unreferenced_vertices()
    return out


def boundary_loops(tm: trimesh.Trimesh) -> list[list[int]]:
    faces = np.asarray(tm.faces, dtype=np.int64)
    if len(faces) == 0:
        return []
    directed = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0)
    lo = np.minimum(directed[:, 0], directed[:, 1])
    hi = np.maximum(directed[:, 0], directed[:, 1])
    span = int(directed.max()) + 1
    packed = lo * span + hi
    order = np.argsort(packed, kind="mergesort")
    packed_sorted = packed[order]
    start = np.ones(len(packed_sorted), dtype=bool)
    start[1:] = packed_sorted[1:] != packed_sorted[:-1]
    counts = np.diff(np.append(np.nonzero(start)[0], len(packed_sorted)))
    first = np.nonzero(start)[0]
    boundary = np.zeros(len(packed_sorted), dtype=bool)
    boundary[first[counts == 1]] = True
    # Map each directed edge back to the sorted order so a count of 1 stays directed.
    directed_sorted = directed[order]
    unused: dict[int, list[int]] = {}
    for i, j in directed_sorted[boundary]:
        unused.setdefault(int(i), []).append(int(j))
    loops: list[list[int]] = []
    for start, dests in list(unused.items()):
        while dests:
            loop = [start]
            prev = start
            cur = dests.pop()
            guard = 0
            closed = False
            while guard < 1_000_000:
                guard += 1
                if cur == start:
                    closed = True
                    break
                loop.append(cur)
                options = unused.get(cur, [])
                if not options:
                    break
                # Prefer continuing without immediately reversing.
                nxt_v = options.pop()
                if nxt_v == prev and options:
                    options.append(nxt_v)
                    nxt_v = options.pop()
                prev, cur = cur, nxt_v
            if closed and len(loop) >= 3:
                loops.append(loop)
    return loops


def zipper_loops(verts: np.ndarray, loop_a: list[int], loop_b: list[int]) -> list[list[int]]:
    """Triangulate a strip between two closed loops. Winding matches a closed solid join."""
    a = np.asarray([verts[i] for i in loop_a], dtype=np.float64)
    b = np.asarray([verts[i] for i in loop_b], dtype=np.float64)
    ca = a.mean(axis=0)
    cb = b.mean(axis=0)
    ia = int(np.argmin(np.arctan2(a[:, 1] - ca[1], a[:, 0] - ca[0])))
    ib = int(np.argmin(np.arctan2(b[:, 1] - cb[1], b[:, 0] - cb[0])))
    la = list(loop_a[ia:] + loop_a[:ia])
    lb = list(loop_b[ib:] + loop_b[:ib])

    def area(loop: list[int]) -> float:
        p = np.asarray([verts[i] for i in loop], dtype=np.float64)
        return 0.5 * float(np.sum(p[:, 0] * np.roll(p[:, 1], -1) - p[:, 1] * np.roll(p[:, 0], -1)))

    if area(la) * area(lb) < 0:
        lb = [lb[0]] + lb[:0:-1]
    na, nb = len(la), len(lb)
    i = j = 0
    faces: list[list[int]] = []
    while i < na or j < nb:
        a0 = la[i % na]
        b0 = lb[j % nb]
        if i < na and (j >= nb or (i / max(na, 1)) <= (j / max(nb, 1))):
            tri = [a0, la[(i + 1) % na], b0]
            i += 1
        else:
            tri = [a0, lb[(j + 1) % nb], b0]
            j += 1
        faces.append(tri[::-1])
    return faces


def loft_rings(rings: list[np.ndarray], *, cap: bool = True) -> trimesh.Trimesh:
    """Loft equally sampled closed rings into a solid. Works on any mesh rings."""
    import shapely
    from scipy.spatial import cKDTree
    from shapely.geometry import Polygon

    rings_a = [np.asarray(r, dtype=np.float64) for r in rings]
    if len(rings_a) < 2:
        raise ValueError("loft needs at least two rings")
    n = len(rings_a[0])
    if any(len(r) != n for r in rings_a):
        raise ValueError("every loft ring must have the same vertex count")
    verts = np.vstack(rings_a)
    faces: list[list[int]] = []
    for j in range(len(rings_a) - 1):
        for i in range(n):
            a = j * n + i
            b = j * n + (i + 1) % n
            c = (j + 1) * n + (i + 1) % n
            d = (j + 1) * n + i
            faces.append([a, b, c])
            faces.append([a, c, d])
    if cap:
        for end in (0, len(rings_a) - 1):
            ring = rings_a[end]
            # Project to the ring plane via PCA-ish: drop the axis of least variance.
            centered = ring - ring.mean(axis=0)
            _, _, vt = np.linalg.svd(centered, full_matrices=False)
            xy = centered @ vt[:2].T
            poly = Polygon(xy)
            if not poly.is_valid:
                poly = poly.buffer(0)
            tree = cKDTree(xy)
            geoms = [poly] if poly.geom_type == "Polygon" else list(getattr(poly, "geoms", []))
            for g in geoms:
                if g.is_empty or g.geom_type != "Polygon":
                    continue
                for tri in shapely.constrained_delaunay_triangles(g).geoms:
                    cxy = np.asarray(tri.exterior.coords)[:3]
                    dist, idx = tree.query(cxy)
                    if float(np.max(dist)) > 1e-4:
                        continue
                    ia, ib, ic = (int(end * n + k) for k in idx)
                    p = verts[[ia, ib, ic]]
                    normal = np.cross(p[1] - p[0], p[2] - p[0])
                    outward = vt[2] if end == len(rings_a) - 1 else -vt[2]
                    if float(normal @ outward) < 0:
                        ib, ic = ic, ib
                    faces.append([ia, ib, ic])
    mesh = trimesh.Trimesh(vertices=verts, faces=np.asarray(faces, dtype=np.int64), process=False)
    trimesh.repair.fix_normals(mesh)
    return weld_mesh(mesh)


def resample_closed(points_xy: np.ndarray, n: int) -> np.ndarray:
    from shapely.geometry import Point, Polygon
    from shapely.geometry.polygon import orient

    poly = Polygon(np.asarray(points_xy, dtype=np.float64))
    if not poly.is_valid:
        poly = poly.buffer(0)
    ring = orient(poly, sign=1.0).exterior
    start = ring.project(Point(ring.coords[0]))
    pts = [
        ring.interpolate((start + t) % ring.length).coords[0]
        for t in np.linspace(0.0, ring.length, n, endpoint=False)
    ]
    return np.asarray(pts, dtype=np.float64)


def extrude_polygon_z(polygon_xy: np.ndarray, z0: float, z1: float, *, n: int = 128) -> trimesh.Trimesh:
    ring = resample_closed(polygon_xy, n)
    r0 = np.c_[ring, np.full(n, float(z0))]
    r1 = np.c_[ring, np.full(n, float(z1))]
    return loft_rings([r0, r1], cap=True)


def _tri_key_bytes(tri: np.ndarray) -> bytes:
    t = np.asarray(tri, dtype=np.float32)
    order = np.lexsort((t[:, 2], t[:, 1], t[:, 0]))
    return t[order].tobytes()


def boolean_preserve(
    base: trimesh.Trimesh,
    tool: trimesh.Trimesh,
    *,
    mode: str = "union",
    pad_mm: float = 1.0,
    selection=None,
) -> trimesh.Trimesh:
    """Manifold boolean, then restore original triangles outside the selection."""
    from agent_cad_library.point_change.boolean_hybrid import hybrid_boolean

    return hybrid_boolean(base, tool, mode=mode, selection=selection, pad_mm=pad_mm)


def _orient_new_faces(mesh: trimesh.Trimesh, n_fixed: int) -> trimesh.Trimesh:
    """Flip only newly added faces so shared edges oppose neighboring fixed faces."""
    faces = np.asarray(mesh.faces, dtype=np.int64).copy()
    for _ in range(6):
        owners: dict[tuple[int, int], list[tuple[int, tuple[int, int]]]] = {}
        for i, (a, b, c) in enumerate(faces):
            for u, v in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a))):
                owners.setdefault(tuple(sorted((u, v))), []).append((i, (u, v)))
        flipped = False
        for items in owners.values():
            if len(items) != 2:
                continue
            (i, di), (j, dj) = items
            if di != dj:
                continue
            target = i if i >= n_fixed else j if j >= n_fixed else None
            if target is None:
                continue
            faces[target] = faces[target][::-1]
            flipped = True
        if not flipped:
            break
    mesh.faces = faces
    return mesh
