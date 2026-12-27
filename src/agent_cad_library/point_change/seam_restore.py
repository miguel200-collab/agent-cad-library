"""Restore original triangles outside a selection after a manifold kernel remesh."""

from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np
import shapely
import trimesh
from scipy.spatial import cKDTree
from shapely.geometry import Point, Polygon

from agent_cad_library.point_change.mesh_geom import is_watertight_welded, triangle_soup, weld_mesh
from agent_cad_library.point_change.selection import SelectionSpec, triangle_mask

TOL = 1e-4
PLANE = 2e-3
# Edge snap must stay tighter than PLANE. A seam vertex can sit 2e-4 mm from a
# long edge and still belong in the neighboring face; snapping it onto the first
# edge within PLANE puts the vertex on the wrong side of the seam.
EDGE = 1e-4


def _open_edges(faces: np.ndarray) -> np.ndarray:
    faces = np.asarray(faces, dtype=np.int64)
    if len(faces) == 0:
        return np.zeros((0, 2), dtype=np.int64)
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0)
    lo = np.minimum(edges[:, 0], edges[:, 1])
    hi = np.maximum(edges[:, 0], edges[:, 1])
    span = int(max(int(hi.max()), int(lo.max()))) + 1
    packed = lo * span + hi
    order = np.argsort(packed, kind="mergesort")
    packed = packed[order]
    edges = edges[order]
    start = np.ones(len(packed), dtype=bool)
    start[1:] = packed[1:] != packed[:-1]
    counts = np.diff(np.append(np.nonzero(start)[0], len(packed)))
    first = np.nonzero(start)[0]
    keep = first[counts == 1]
    opened = np.sort(edges[keep], axis=1)
    return opened


def _point_in_tri(point, tri, tol=1e-6) -> bool:
    a, b, c = tri
    v0, v1, v2 = b - a, c - a, point - a
    d00, d01, d11 = float(v0 @ v0), float(v0 @ v1), float(v1 @ v1)
    d20, d21 = float(v2 @ v0), float(v2 @ v1)
    den = d00 * d11 - d01 * d01
    if abs(den) < 1e-18:
        return False
    v = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    u = 1.0 - v - w
    return u >= -tol and v >= -tol and w >= -tol


def _orient2(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _seg_cross(p, q, a, b) -> bool:
    o1 = _orient2(p, q, a)
    o2 = _orient2(p, q, b)
    o3 = _orient2(a, b, p)
    o4 = _orient2(a, b, q)
    return o1 * o2 < -1e-12 and o3 * o4 < -1e-12


def _face_plane(patch, face):
    a, b, c = face
    normal = np.cross(patch.v[b] - patch.v[a], patch.v[c] - patch.v[a])
    length = float(np.linalg.norm(normal))
    if length < 1e-14:
        raise RuntimeError("degenerate face")
    normal = normal / length
    axis = int(np.argmax(np.abs(normal)))
    return [d for d in range(3) if d != axis], normal


def _xy(patch, idx, dims):
    point = patch.v[idx]
    return np.array([point[dims[0]], point[dims[1]]], dtype=np.float64)


def _chain_on_segment(patch, i, j, tol=1e-4):
    pi, pj = patch.v[i], patch.v[j]
    direction = pj - pi
    length2 = float(direction @ direction)
    if length2 < 1e-16:
        return [i, j]
    # A seam chain only needs vertices near the segment. Scanning every kernel
    # vertex made this about 0.26 s of a 1.31M-face fillet.
    if hasattr(patch, "find_vert"):
        if patch._tree is None or patch._tree_n != len(patch.v):
            patch._tree = None if len(patch.v) == 0 else cKDTree(patch.v)
            patch._tree_n = len(patch.v)
        mid = (pi + pj) * 0.5
        radius = 0.5 * float(np.sqrt(length2)) + tol
        cand = np.asarray(patch._tree.query_ball_point(mid, radius), dtype=np.int64)
    else:
        cand = np.arange(len(patch.v), dtype=np.int64)
    if len(cand) == 0:
        cand = np.array([i, j], dtype=np.int64)
    pts = patch.v[cand]
    delta = pts - pi
    t = (delta @ direction) / length2
    proj = pi + np.clip(t, 0.0, 1.0)[:, None] * direction
    dist = np.linalg.norm(proj - pts, axis=1)
    keep = (t >= -1e-8) & (t <= 1.0 + 1e-8) & (dist <= tol)
    hit = cand[keep]
    order = hit[np.argsort(t[keep], kind="mergesort")] if len(hit) else hit
    ids = [int(idx) for idx in order]
    if not ids or ids[0] != i:
        ids = [i] + [idx for idx in ids if idx != i]
    if ids[-1] != j:
        ids = [idx for idx in ids if idx != j] + [j]
    return ids


def _point_in_face(patch, point, face, dims) -> bool:
    tri = np.array([_xy(patch, v, dims) for v in face])
    projected = np.array([point[dims[0]], point[dims[1]]])
    sides = [_orient2(tri[k], tri[(k + 1) % 3], projected) for k in range(3)]
    return all(side >= -1e-9 for side in sides) or all(side <= 1e-9 for side in sides)


def _direction_in_face(patch, s, t, face) -> bool:
    """True when the seam leaves vertex s through the interior of this face."""
    try:
        dims, normal = _face_plane(patch, face)
    except RuntimeError:
        return False
    direction = patch.v[t] - patch.v[s]
    length = float(np.linalg.norm(direction))
    if length < 1e-12:
        return False
    if abs(float(direction @ normal)) > max(PLANE, 1e-3 * length):
        return False
    others = [v for v in face if v != s]
    if len(others) != 2:
        return False
    a, b = others
    ps, pa, pb, pt = _xy(patch, s, dims), _xy(patch, a, dims), _xy(patch, b, dims), _xy(patch, t, dims)
    area = _orient2(ps, pa, pb)
    if abs(area) < 1e-14:
        return False
    side_a = _orient2(ps, pa, pt)
    side_b = _orient2(ps, pt, pb)
    if area > 0:
        return side_a >= -1e-9 and side_b >= -1e-9
    return side_a <= 1e-9 and side_b <= 1e-9


def _point_in_tri_xy(point, tri, tol=1e-9) -> bool:
    a, b, c = tri
    v0, v1, v2 = b - a, c - a, point - a
    d00, d01, d11 = float(v0 @ v0), float(v0 @ v1), float(v1 @ v1)
    d20, d21 = float(v2 @ v0), float(v2 @ v1)
    den = d00 * d11 - d01 * d01
    if abs(den) < 1e-18:
        return False
    v = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    u = 1.0 - v - w
    return u >= -tol and v >= -tol and w >= -tol


def _on_segment_xy(point, a, b, tol=1e-8) -> bool:
    edge = b - a
    length2 = float(edge @ edge)
    if length2 < 1e-18:
        return False
    t = float((point - a) @ edge) / length2
    if not (1e-8 < t < 1.0 - 1e-8):
        return False
    return float(np.linalg.norm(a + t * edge - point)) <= tol


def _insert_xy_point(tris, xy, vid) -> list[tuple[int, int, int]] | None:
    """Split the triangle or edge that contains vid. Boundary edges stay."""
    point = xy[vid]
    for idx, (a, b, c) in enumerate(tris):
        for u, v, w in ((a, b, c), (b, c, a), (c, a, b)):
            if _on_segment_xy(point, xy[u], xy[v]):
                rebuilt = []
                split = 0
                for face in tris:
                    if u in face and v in face:
                        other = next(item for item in face if item != u and item != v)
                        rebuilt.append((u, vid, other))
                        rebuilt.append((vid, v, other))
                        split += 1
                    else:
                        rebuilt.append(face)
                return rebuilt if split else None
        if _point_in_tri_xy(point, (xy[a], xy[b], xy[c])):
            rebuilt = list(tris)
            rebuilt[idx : idx + 1] = [(a, b, vid), (b, c, vid), (c, a, vid)]
            return rebuilt
    return None


def _triangulate_loop(patch, loop, interior, dims) -> list[tuple[int, int, int]] | None:
    """Triangulate one cavity side and keep every boundary edge."""
    if len(loop) < 3:
        return []
    poly = Polygon([(float(_xy(patch, i, dims)[0]), float(_xy(patch, i, dims)[1])) for i in loop])
    if not poly.is_valid:
        poly = poly.buffer(0)
    if poly.is_empty or poly.area < 1e-12:
        return None
    coord = {
        (round(float(_xy(patch, i, dims)[0]), 6), round(float(_xy(patch, i, dims)[1]), 6)): i for i in loop
    }
    geom = shapely.constrained_delaunay_triangles(poly)
    tris = []
    geoms = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
    for tri in geoms:
        if tri.is_empty or tri.area < 1e-14:
            continue
        if not poly.buffer(1e-6).covers(tri.centroid):
            continue
        mapped = []
        for x, y in list(tri.exterior.coords)[:3]:
            key = (round(float(x), 6), round(float(y), 6))
            if key not in coord:
                return None
            mapped.append(coord[key])
        if len(set(mapped)) == 3:
            tris.append(tuple(mapped))
    xy = {i: _xy(patch, i, dims) for i in list(loop) + list(interior)}
    inside = []
    for vid in interior:
        point = xy[vid]
        if poly.buffer(1e-6).covers(Point(float(point[0]), float(point[1]))):
            inside.append(vid)
    for vid in inside:
        split = _insert_xy_point(tris, xy, vid)
        if split is None:
            return None
        tris = split
    edges = set()
    for a, b, c in tris:
        for u, v in ((a, b), (b, c), (c, a)):
            edges.add((u, v) if u < v else (v, u))
    ring = list(loop) + [loop[0]]
    if any(((a, b) if a < b else (b, a)) not in edges for a, b in zip(ring, ring[1:])):
        return None
    kept = {vid for tri in tris for vid in tri}
    if any(vid not in kept for vid in inside):
        return None
    return tris


def _cavity_insert(patch, s, t) -> bool:
    """Insert edge s-t by retriangulating the faces the segment crosses."""
    if patch.has_edge(s, t):
        return True
    incident = [face for face in patch.f if s in face]
    if not incident:
        return False
    start = None
    best = None
    for face in incident:
        if not _direction_in_face(patch, s, t, face):
            continue
        try:
            _dims_f, normal = _face_plane(patch, face)
        except RuntimeError:
            continue
        # Prefer the face whose plane contains the far endpoint.
        score = abs(float((patch.v[t] - patch.v[face[0]]) @ normal))
        if best is None or score < best:
            best = score
            start = face
    if start is None:
        return False
    cavity = []
    face = start
    entered = None
    for _ in range(10000):
        cavity.append(face)
        if t in face:
            break
        try:
            dims_f, _normal = _face_plane(patch, face)
        except RuntimeError:
            return False
        ps, pt = _xy(patch, s, dims_f), _xy(patch, t, dims_f)
        exit_edge = None
        for u, v in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            if entered is not None and {u, v} == set(entered):
                continue
            if s in (u, v) and face == start:
                continue
            if _seg_cross(ps, pt, _xy(patch, u, dims_f), _xy(patch, v, dims_f)):
                exit_edge = (u, v)
                break
        if exit_edge is None:
            return False
        adj = [item for item in patch.f if exit_edge[0] in item and exit_edge[1] in item and item != face]
        if len(adj) != 1:
            return False
        entered = exit_edge
        face = adj[0]
    else:
        return False
    normal = np.zeros(3)
    ref = None
    for item in cavity:
        face_n = np.cross(patch.v[item[1]] - patch.v[item[0]], patch.v[item[2]] - patch.v[item[0]])
        if ref is None and float(np.linalg.norm(face_n)) > 1e-14:
            ref = face_n
        if ref is not None and float(face_n @ ref) < 0.0:
            face_n = -face_n
        normal += face_n
    if float(np.linalg.norm(normal)) < 1e-12:
        return False
    axis = int(np.argmax(np.abs(normal)))
    dims = [d for d in range(3) if d != axis]

    counts = Counter()
    directed = {}
    for item in cavity:
        for edge in ((item[0], item[1]), (item[1], item[2]), (item[2], item[0])):
            key = tuple(sorted(edge))
            counts[key] += 1
            directed[key] = edge
    boundary = [directed[key] for key, count in counts.items() if count == 1]
    nbr = defaultdict(list)
    for a, b in boundary:
        nbr[a].append(b)
        nbr[b].append(a)
    if len(nbr[s]) != 2 or t not in nbr:
        return False

    def path(nxt):
        loop = [s, nxt]
        prev, cur = s, nxt
        for _ in range(len(boundary) + 2):
            if cur == t:
                return loop
            opts = [item for item in nbr[cur] if item != prev]
            if len(opts) != 1:
                return None
            prev, cur = cur, opts[0]
            loop.append(cur)
        return None

    left = path(nbr[s][0])
    right = path(nbr[s][1])
    if not left or not right or left[-1] != t or right[-1] != t:
        return False
    # A cavity can swallow a seam vertex that is not on this segment. Dropping
    # that vertex leaves a later seam edge with no incident face.
    boundary_ids = set(left) | set(right)
    interior = []
    for item in cavity:
        for vid in item:
            if vid not in boundary_ids and vid not in interior:
                interior.append(vid)

    left_tris = _triangulate_loop(patch, left, interior, dims)
    right_tris = _triangulate_loop(patch, right, interior, dims)
    if left_tris is None or right_tris is None:
        return False
    for item in cavity:
        patch.f.remove(item)
    patch.f.extend(left_tris)
    patch.f.extend(right_tris)
    patch._touch_faces()
    return patch.has_edge(s, t)


class _Patch:
    def __init__(self, verts, faces):
        self.v = np.asarray(verts, dtype=np.float64).copy()
        self.f = [tuple(map(int, face)) for face in np.asarray(faces)]
        self._mn = None
        self._mx = None
        self._bbox_n = -1
        self._used = None
        self._tree = None
        self._tree_n = -1
        self._edges = None
        self._faces_dirty = True

    def _touch_faces(self) -> None:
        self._mn = None
        self._faces_dirty = True
        self._used = None
        self._edges = None

    def _candidate_faces(self, point):
        faces = np.asarray(self.f, dtype=np.int64)
        if self._mn is None or self._bbox_n != len(faces):
            tris = self.v[faces]
            self._mn = tris.min(axis=1) - PLANE
            self._mx = tris.max(axis=1) + PLANE
            self._bbox_n = len(faces)
            self._face_arr = faces
        point = np.asarray(point, dtype=np.float64)
        hit = np.nonzero(np.all((point >= self._mn) & (point <= self._mx), axis=1))[0]
        return [tuple(map(int, face)) for face in self._face_arr[hit]]

    def _used_mask(self):
        if self._used is None or len(self._used) != len(self.v):
            used = np.zeros(len(self.v), dtype=bool)
            if self.f:
                used[np.asarray(self.f, dtype=np.int64).ravel()] = True
            self._used = used
        return self._used

    def find_vert(self, point):
        # Rebuild the tree only when vertices change. Face edits only change
        # which vertices are used, and an unused vertex must not win the snap.
        if self._tree is None or self._tree_n != len(self.v):
            self._tree = None if len(self.v) == 0 else cKDTree(self.v)
            self._tree_n = len(self.v)
        if self._tree is None:
            return None
        used = self._used_mask()
        point = np.asarray(point, dtype=np.float64)
        hits = self._tree.query_ball_point(point, TOL)
        best = None
        best_d = TOL
        for idx in hits:
            if not used[int(idx)]:
                continue
            dist = float(np.linalg.norm(self.v[int(idx)] - point))
            if dist <= best_d:
                best_d = dist
                best = int(idx)
        return best

    def add_vert(self, point):
        found = self.find_vert(point)
        if found is not None:
            return found
        self.v = np.vstack([self.v, np.asarray(point, dtype=np.float64)])
        return len(self.v) - 1

    def split_edge(self, i, j, point):
        k = self.add_vert(point)
        if k == i or k == j:
            return k
        faces = np.asarray(self.f, dtype=np.int64)
        hit = np.any(faces == i, axis=1) & np.any(faces == j, axis=1)
        split_n = int(hit.sum())
        if split_n:
            rebuilt = [tuple(map(int, face)) for face in faces[~hit]]
            for a, b, c in faces[hit]:
                a, b, c = int(a), int(b), int(c)
                if {a, b} == {i, j}:
                    rebuilt.extend([(a, k, c), (k, b, c)])
                elif {b, c} == {i, j}:
                    rebuilt.extend([(b, k, a), (k, c, a)])
                else:
                    rebuilt.extend([(c, k, b), (k, a, b)])
            self.f = rebuilt
            self._touch_faces()
            return k
        # The point was not on this edge. Drop a vertex that no face uses so a
        # later insert does not snap to a dangling index.
        if k == len(self.v) - 1 and not any(k in face for face in self.f):
            self.v = self.v[:-1]
        return None

    def insert_point(self, point):
        point = np.asarray(point, dtype=np.float64)
        found = self.find_vert(point)
        if found is not None:
            return found
        best_edge = None
        for face in self._candidate_faces(point):
            tri = self.v[list(face)]
            normal = np.cross(tri[1] - tri[0], tri[2] - tri[0])
            length = float(np.linalg.norm(normal))
            if length < 1e-14:
                continue
            normal = normal / length
            if abs(float((point - tri[0]) @ normal)) > PLANE:
                continue
            for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
                pa, pb = self.v[a], self.v[b]
                edge = pb - pa
                length2 = float(edge @ edge)
                if length2 < 1e-16:
                    continue
                t = float((point - pa) @ edge) / length2
                if not (1e-5 < t < 1 - 1e-5):
                    continue
                dist = float(np.linalg.norm(pa + t * edge - point))
                if dist <= EDGE and (best_edge is None or dist < best_edge[0]):
                    best_edge = (dist, a, b)
        if best_edge is not None:
            split = self.split_edge(best_edge[1], best_edge[2], point)
            if split is not None:
                return split
        for face in self._candidate_faces(point):
            tri = self.v[list(face)]
            normal = np.cross(tri[1] - tri[0], tri[2] - tri[0])
            length = float(np.linalg.norm(normal))
            if length < 1e-14:
                continue
            normal = normal / length
            if abs(float((point - tri[0]) @ normal)) > PLANE:
                continue
            if _point_in_tri(point, tri):
                k = self.add_vert(point)
                a, b, c = face
                self.f.remove(face)
                self.f.extend([(a, b, k), (b, c, k), (c, a, k)])
                self._touch_faces()
                return k
        return None

    def has_edge(self, i, j) -> bool:
        if self._edges is None or self._faces_dirty:
            edges = set()
            for a, b, c in self.f:
                edges.add((a, b) if a < b else (b, a))
                edges.add((b, c) if b < c else (c, b))
                edges.add((c, a) if c < a else (a, c))
            self._edges = edges
            self._faces_dirty = False
        key = (i, j) if i < j else (j, i)
        return key in self._edges

    def constrain(self, i, j) -> bool:
        if i == j:
            return True
        chain = _chain_on_segment(self, i, j)
        for a, b in zip(chain, chain[1:]):
            if a != b and not _cavity_insert(self, a, b):
                return False
        return all(self.has_edge(a, b) for a, b in zip(chain, chain[1:]))


def _edited_side(faces, seam_edges, dist) -> np.ndarray:
    """Keep the kernel faces on the edited side of the imprinted seam."""
    edge_faces: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, face in enumerate(faces):
        for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            edge_faces[tuple(sorted((a, b)))].append(idx)
    seam = {tuple(sorted(edge)) for edge in seam_edges}
    seeds = np.nonzero(dist > 0.05)[0]
    if len(seeds) == 0:
        seeds = np.nonzero(dist > 0.02)[0]
    keep = np.zeros(len(faces), dtype=bool)
    stack = [int(i) for i in seeds]
    for idx in stack:
        keep[idx] = True
    while stack:
        idx = stack.pop()
        face = faces[idx]
        for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            key = tuple(sorted((a, b)))
            if key in seam:
                continue
            for other in edge_faces[key]:
                if not keep[other]:
                    keep[other] = True
                    stack.append(other)
    return keep


def _boundary_directed(faces):
    counts = Counter()
    directed = {}
    for face in faces:
        for edge in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            key = tuple(sorted(edge))
            counts[key] += 1
            directed[key] = edge
    return [directed[key] for key, count in counts.items() if count == 1]


def _retriangulate(verts, faces, drop):
    directed = _boundary_directed(faces)
    nbr = defaultdict(list)
    for a, b in directed:
        nbr[a].append(b)
        nbr[b].append(a)
    start = directed[0][0]
    loop = [start]
    prev = None
    cur = start
    for _ in range(len(directed) + 2):
        options = [item for item in nbr[cur] if item != prev]
        if not options:
            raise RuntimeError("seam region boundary walk failed")
        prev, cur = cur, options[0]
        if cur == start:
            break
        loop.append(cur)
    else:
        raise RuntimeError("seam region boundary walk failed")
    loop = [idx for idx in loop if idx != drop]
    if len(loop) < 3:
        raise RuntimeError("seam region collapsed below a triangle")
    pts = verts[loop]
    normal = np.zeros(3)
    for i in range(1, len(pts) - 1):
        normal += np.cross(pts[i] - pts[0], pts[i + 1] - pts[0])
    if float(np.linalg.norm(normal)) < 1e-12:
        normal = np.array([0.0, 0.0, 1.0])
    axis = int(np.argmax(np.abs(normal)))
    dims = [d for d in range(3) if d != axis]
    poly = Polygon([(float(verts[i][dims[0]]), float(verts[i][dims[1]])) for i in loop])
    if not poly.is_valid:
        poly = poly.buffer(0)
    geom = shapely.constrained_delaunay_triangles(poly)
    coord_to_id = {
        (round(float(verts[i][dims[0]]), 6), round(float(verts[i][dims[1]]), 6)): i for i in loop
    }
    out = []
    geoms = list(geom.geoms) if hasattr(geom, "geoms") else [geom]
    for tri in geoms:
        ids = []
        for x, y in list(tri.exterior.coords)[:3]:
            key = (round(float(x), 6), round(float(y), 6))
            if key not in coord_to_id:
                raise RuntimeError("seam triangulation left the region boundary")
            ids.append(coord_to_id[key])
        out.append(tuple(ids))
    return out


def _collapse(verts, faces, keep_ids):
    faces = list(faces)
    for _ in range(128):
        nbr = defaultdict(list)
        for a, b in _boundary_directed(faces):
            nbr[a].append(b)
            nbr[b].append(a)
        target = None
        for vid, adj in nbr.items():
            if vid in keep_ids or len(adj) != 2:
                continue
            a, c = adj
            pa, pk, pc = verts[a], verts[vid], verts[c]
            edge = pc - pa
            length = float(np.linalg.norm(edge))
            if length < 1e-12:
                continue
            t = float((pk - pa) @ edge) / (length * length)
            if 1e-6 < t < 1 - 1e-6 and float(np.linalg.norm(pa + t * edge - pk)) <= TOL:
                target = vid
                break
        if target is None:
            return faces
        region = [face for face in faces if target in face]
        rest = [face for face in faces if target not in face]
        faces = rest + _retriangulate(verts, region, target)
    raise RuntimeError("seam collapse did not settle")


def _oriented(verts, face, normal):
    a, b, c = (verts[idx] for idx in face)
    if float(np.cross(b - a, c - a) @ normal) < 0.0:
        return (face[0], face[2], face[1])
    return face


def _new_outside_ids(verts, faces, before_keys, selection: SelectionSpec) -> list[int]:
    from agent_cad_library.point_change.unchanged import soup_keys

    face_arr = np.asarray(faces, dtype=np.int64)
    outside = triangle_mask(verts, face_arr, selection, mode="outside_strict")
    keys = soup_keys(np.asarray(verts, dtype=np.float64)[face_arr])
    return [idx for idx, flag in enumerate(outside) if flag and keys[idx] not in before_keys]


def _flip_band_fragments(mesh, before, selection: SelectionSpec):
    """Flip a new outside-band triangle with a neighbor that still hits the band."""
    from agent_cad_library.point_change.unchanged import soup_keys

    before_keys = set(soup_keys(triangle_soup(before)))
    verts = np.asarray(mesh.vertices, dtype=np.float64)
    faces = [tuple(map(int, face)) for face in np.asarray(mesh.faces, dtype=np.int64)]

    def face_outside(face) -> bool:
        return bool(
            triangle_mask(verts, np.asarray([face], dtype=np.int64), selection, mode="outside_strict")[0]
        )

    face_arr = np.asarray(faces, dtype=np.int64)
    outside = triangle_mask(verts, face_arr, selection, mode="outside_strict")
    keys = soup_keys(verts[face_arr])
    edge_faces: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, face in enumerate(faces):
        for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            edge_faces[tuple(sorted((a, b)))].append(idx)

    def refresh(idx: int) -> None:
        face = faces[idx]
        keys[idx] = soup_keys(verts[np.asarray([face], dtype=np.int64)])[0]
        outside[idx] = bool(
            triangle_mask(verts, np.asarray([face], dtype=np.int64), selection, mode="outside_strict")[0]
        )

    def rewire(idx: int, old: tuple[int, int, int], new: tuple[int, int, int]) -> None:
        for a, b in ((old[0], old[1]), (old[1], old[2]), (old[2], old[0])):
            edge_faces[tuple(sorted((a, b)))].remove(idx)
        for a, b in ((new[0], new[1]), (new[1], new[2]), (new[2], new[0])):
            edge_faces[tuple(sorted((a, b)))].append(idx)

    for _ in range(256):
        targets = [idx for idx, flag in enumerate(outside) if bool(flag) and keys[idx] not in before_keys]
        if not targets:
            return weld_mesh(trimesh.Trimesh(vertices=verts, faces=np.asarray(faces, dtype=np.int64), process=False))
        flipped = False
        for target in targets:
            face = faces[target]
            normal = np.cross(verts[face[1]] - verts[face[0]], verts[face[2]] - verts[face[0]])
            for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
                neighbors = [idx for idx in edge_faces[tuple(sorted((a, b)))] if idx != target]
                if len(neighbors) != 1 or bool(outside[neighbors[0]]):
                    continue
                other = faces[neighbors[0]]
                pivot = next(v for v in face if v != a and v != b)
                other_pivot = next(v for v in other if v != a and v != b)
                left = _oriented(verts, (pivot, a, other_pivot), normal)
                right = _oriented(verts, (pivot, other_pivot, b), normal)
                if face_outside(left) or face_outside(right):
                    continue
                neighbor = neighbors[0]
                rewire(target, face, left)
                rewire(neighbor, other, right)
                faces[target] = left
                faces[neighbor] = right
                refresh(target)
                refresh(neighbor)
                flipped = True
                break
            if flipped:
                break
        if not flipped:
            return weld_mesh(trimesh.Trimesh(vertices=verts, faces=np.asarray(faces, dtype=np.int64), process=False))
    return weld_mesh(trimesh.Trimesh(vertices=verts, faces=np.asarray(faces, dtype=np.int64), process=False))


def _absorb_band_fragments(mesh, before, selection: SelectionSpec | None):
    """Remove new triangles that landed outside the declared band."""
    if selection is None or selection.is_empty():
        return mesh
    from agent_cad_library.point_change.unchanged import soup_keys

    before_keys = set(soup_keys(triangle_soup(before)))
    current = mesh
    for _ in range(8):
        bad = _new_outside_ids(current.vertices, current.faces, before_keys, selection)
        if not bad:
            return current
        cents = np.asarray(current.triangles, dtype=np.float64)[bad].mean(axis=1)
        from agent_cad_library.point_change.mesh_geom import nearest_on_surface

        _closest, dist, tri_id = nearest_on_surface(before, cents)
        if float(np.max(dist)) > 1e-3:
            raise RuntimeError("edited patch left a triangle outside the selection band")
        patch = _Patch(current.vertices, current.faces)
        drop: set[tuple[int, int, int]] = set()
        add: list[tuple[int, int, int]] = []
        restored = 0
        outside_before = triangle_mask(before.vertices, before.faces, selection, mode="outside_strict")
        for face_id in sorted({int(i) for i in tri_id}):
            # A leaked centroid can land on a band triangle. Those triangles are
            # allowed to change, and their vertices may already have moved.
            if face_id < 0 or not bool(outside_before[face_id]):
                continue
            tri = np.asarray(before.vertices, dtype=np.float64)[before.faces[face_id]]
            samples = np.vstack([tri, tri.mean(axis=0)])
            _c, sample_dist, _t = nearest_on_surface(current, samples)
            if float(np.max(sample_dist)) > 1e-3:
                continue
            ids = [patch.insert_point(point) for point in tri]
            if any(idx is None for idx in ids):
                raise RuntimeError("could not restore an unchanged triangle on the band")
            edges = ((ids[0], ids[1]), (ids[1], ids[2]), (ids[2], ids[0]))
            if not all(patch.constrain(a, b) for a, b in edges):
                raise RuntimeError("could not restore an unchanged triangle on the band")
            normal = np.cross(tri[1] - tri[0], tri[2] - tri[0])
            length = float(np.linalg.norm(normal))
            if length < 1e-14:
                continue
            normal = normal / length
            for face in list(patch.f):
                center = patch.v[list(face)].mean(axis=0)
                if abs(float((center - tri[0]) @ normal)) <= 1e-3 and _point_in_tri(center, tri, tol=1e-4):
                    drop.add(face)
            add.append((ids[0], ids[1], ids[2]))
            restored += 1
        if restored == 0:
            flipped = _flip_band_fragments(current, before, selection)
            bad_f = _new_outside_ids(flipped.vertices, flipped.faces, before_keys, selection)
            if bad_f:
                raise RuntimeError("edited patch left a triangle outside the selection band")
            return flipped
        faces = [face for face in patch.f if face not in drop]
        faces.extend(add)
        current = weld_mesh(trimesh.Trimesh(vertices=patch.v, faces=np.asarray(faces), process=False))
        if not is_watertight_welded(current):
            raise RuntimeError("restoring an unchanged band triangle opened the mesh")
    raise RuntimeError("band fragment restore did not settle")


def _snap_close_vertices(mesh: trimesh.Trimesh, tol: float = 1e-6) -> trimesh.Trimesh:
    """Merge vertices closer than tol, keeping the lower index so original coords win."""
    from scipy.spatial import cKDTree

    verts = np.asarray(mesh.vertices, dtype=np.float64)
    pairs = cKDTree(verts).query_pairs(tol)
    if not pairs:
        return mesh
    parent = np.arange(len(verts))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = int(parent[i])
        return i

    for a, b in pairs:
        ra, rb = find(int(a)), find(int(b))
        if ra == rb:
            continue
        keep, drop = (ra, rb) if ra < rb else (rb, ra)
        parent[drop] = keep
    remap = np.array([find(i) for i in range(len(verts))], dtype=np.int64)
    faces = remap[np.asarray(mesh.faces, dtype=np.int64)]
    # A merge can collapse a sliver into a repeated index. Those faces are not a surface.
    keep = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])
    return trimesh.Trimesh(vertices=verts, faces=faces[keep], process=False)


def _fix_winding_fast(mesh: trimesh.Trimesh) -> None:
    """Make adjacent faces wind opposite ways. trimesh's networkx walk is the restore bottleneck."""
    faces = np.asarray(mesh.faces, dtype=np.int64).copy()
    n = len(faces)
    if n == 0:
        return
    directed = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0)
    owners = np.concatenate([np.arange(n), np.arange(n), np.arange(n)])
    undirected = np.sort(directed, axis=1)
    order = np.lexsort((undirected[:, 1], undirected[:, 0]))
    undirected = undirected[order]
    directed = directed[order]
    owners = owners[order]
    edge_faces: dict[tuple[int, int], list[int]] = defaultdict(list)
    for key_a, key_b, face_i in zip(undirected[:, 0], undirected[:, 1], owners):
        edge_faces[(int(key_a), int(key_b))].append(int(face_i))
    visited = np.zeros(n, dtype=bool)
    for start in range(n):
        if visited[start]:
            continue
        visited[start] = True
        stack = [start]
        while stack:
            i = stack.pop()
            a, b, c = (int(v) for v in faces[i])
            for u, v in ((a, b), (b, c), (c, a)):
                key = (u, v) if u < v else (v, u)
                for j in edge_faces[key]:
                    if j == i or visited[j]:
                        continue
                    ja, jb, jc = (int(x) for x in faces[j])
                    if (ja, jb) == (u, v) or (jb, jc) == (u, v) or (jc, ja) == (u, v):
                        faces[j] = faces[j][::-1]
                    visited[j] = True
                    stack.append(j)
    mesh.faces = faces


def _one_solid(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Keep one positive solid. Drop inverted slivers. Refuse a second solid."""
    from agent_cad_library.point_change.mesh_geom import signed_volume_mm3

    parts = mesh.split(only_watertight=False)
    if len(parts) <= 1:
        return mesh
    solid = [part for part in parts if signed_volume_mm3(part) > 1e-3]
    if len(solid) != 1:
        raise RuntimeError(f"kernel restore split into {len(parts)} bodies")
    return weld_mesh(solid[0])


def restore_kernel_mesh(
    base: trimesh.Trimesh,
    result: trimesh.Trimesh,
    kept_mask: np.ndarray,
    selection: SelectionSpec | None,
) -> trimesh.Trimesh:
    """Put original strict-outside triangles back and stitch the kernel patch to that seam."""
    base_w = weld_mesh(base)
    if not kept_mask.any():
        return _one_solid(weld_mesh(result))
    kept = trimesh.Trimesh(
        vertices=np.asarray(base_w.vertices, dtype=np.float64).copy(),
        faces=np.asarray(base_w.faces, dtype=np.int64)[kept_mask],
        process=False,
    )
    patch = _Patch(result.vertices, result.faces)
    seam = _open_edges(kept.faces)
    base_v = np.asarray(base_w.vertices, dtype=np.float64)
    keep_ids = set()
    mapped = []
    for a, b in seam:
        ia = patch.insert_point(base_v[int(a)])
        ib = patch.insert_point(base_v[int(b)])
        if ia is None or ib is None:
            raise RuntimeError("kernel surface does not contain the unchanged seam")
        keep_ids.add(ia)
        keep_ids.add(ib)
        mapped.append((ia, ib))
    for ia, ib in mapped:
        if not patch.constrain(ia, ib):
            raise RuntimeError("could not imprint the unchanged seam onto the kernel mesh")

    from agent_cad_library.point_change.mesh_geom import nearest_on_surface

    cents = np.array([(patch.v[a] + patch.v[b] + patch.v[c]) / 3.0 for a, b, c in patch.f])
    _closest, dist, _tri = nearest_on_surface(kept, cents)
    # The imprinted seam separates the edited patch from the kept side. Seed on
    # faces that clearly moved, then flood without crossing a seam edge. A
    # distance cutoff alone drops seam faces whose centroid is still close to
    # the kept surface and opens the join.
    remain_mask = _edited_side(patch.f, mapped, dist)
    remain = [face for face, keep in zip(patch.f, remain_mask) if keep]
    remain = _collapse(patch.v, remain, keep_ids)

    used = set()
    for a, b in _boundary_directed(remain):
        used.add(a)
        used.add(b)
    for vid in list(used):
        if vid in keep_ids:
            continue
        point = patch.v[vid]
        for ia, ib in mapped:
            a, b = patch.v[ia], patch.v[ib]
            edge = b - a
            length2 = float(edge @ edge)
            if length2 < 1e-16:
                continue
            t = float((point - a) @ edge) / length2
            if not (1e-6 < t < 1 - 1e-6 and float(np.linalg.norm(a + t * edge - point)) <= TOL):
                continue
            if ia in used and ib not in used:
                patch.v[vid] = patch.v[ib]
            elif ib in used and ia not in used:
                patch.v[vid] = patch.v[ia]
            break

    faces = [tuple(map(int, face)) for face in np.asarray(base_w.faces, dtype=np.int64)[kept_mask]]
    offset = len(base_v)
    faces.extend((a + offset, b + offset, c + offset) for a, b, c in remain)
    mesh = trimesh.Trimesh(vertices=np.vstack([base_v, patch.v]), faces=np.asarray(faces), process=False)
    mesh = _snap_close_vertices(mesh)
    mesh = weld_mesh(mesh)
    _fix_winding_fast(mesh)
    trimesh.repair.fix_inversion(mesh)
    mesh = weld_mesh(mesh)
    if not is_watertight_welded(mesh):
        raise RuntimeError("kernel restore left an open seam")
    mesh = _one_solid(mesh)
    mesh = _absorb_band_fragments(mesh, base_w, selection)
    _fix_winding_fast(mesh)
    trimesh.repair.fix_inversion(mesh)
    mesh = weld_mesh(mesh)
    if not is_watertight_welded(mesh):
        raise RuntimeError("kernel restore left an open seam")
    return mesh
