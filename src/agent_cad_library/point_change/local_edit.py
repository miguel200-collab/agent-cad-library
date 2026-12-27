"""Run a manifold kernel on the selected patch and copy untouched faces back."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable

import numpy as np
import trimesh

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold
from agent_cad_library.point_change.mesh_geom import weld_mesh
from agent_cad_library.point_change.ops.kernel_region import _box_solid, selection_clip_box
from agent_cad_library.point_change.seam_restore import (
    _chain_on_segment,
    _open_edges,
    _Patch,
)
from agent_cad_library.point_change.selection import SelectionSpec, triangle_mask


def _editable_groups(faces: np.ndarray, editable: np.ndarray) -> list[np.ndarray]:
    """Connected components of editable faces that share an edge."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    local = np.asarray(faces, dtype=np.int64)[editable]
    if len(local) == 0:
        return []
    directed = np.concatenate([local[:, [0, 1]], local[:, [1, 2]], local[:, [2, 0]]], axis=0)
    owners = np.tile(np.arange(len(local), dtype=np.int64), 3)
    lo = np.minimum(directed[:, 0], directed[:, 1])
    hi = np.maximum(directed[:, 0], directed[:, 1])
    span = int(hi.max()) + 1 if len(hi) else 1
    packed = lo * span + hi
    order = np.argsort(packed, kind="mergesort")
    packed = packed[order]
    owners = owners[order]
    same = packed[1:] == packed[:-1]
    left = owners[:-1][same]
    right = owners[1:][same]
    if len(left) == 0:
        labels = np.arange(len(local), dtype=np.int64)
        count = len(local)
    else:
        graph = coo_matrix(
            (np.ones(len(left), dtype=np.int8), (left, right)),
            shape=(len(local), len(local)),
        )
        count, labels = connected_components(graph, directed=False)
    groups = []
    for label in range(int(count)):
        members = editable[labels == label]
        if len(members):
            groups.append(members)
    return groups


def _compact_unreferenced(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Drop unused vertices and keep every referenced coordinate."""
    faces = np.asarray(mesh.faces, dtype=np.int64)
    verts = np.asarray(mesh.vertices, dtype=np.float64)
    if len(faces) == 0:
        return mesh
    marked = np.zeros(len(verts), dtype=bool)
    marked[faces.ravel()] = True
    if bool(marked.all()):
        return mesh
    remap = np.full(len(verts), -1, dtype=np.int64)
    remap[marked] = np.arange(int(marked.sum()), dtype=np.int64)
    return trimesh.Trimesh(vertices=verts[marked], faces=remap[faces], process=False)


def _already_welded(mesh: trimesh.Trimesh) -> bool:
    verts = np.round(np.asarray(mesh.vertices, dtype=np.float64), 6)
    if len(verts) == 0:
        return False
    order = np.lexsort((verts[:, 2], verts[:, 1], verts[:, 0]))
    sorted_verts = verts[order]
    if bool(np.any(np.all(sorted_verts[1:] == sorted_verts[:-1], axis=1))):
        return False
    faces = np.asarray(mesh.faces, dtype=np.int64)
    if len(faces) == 0:
        return False
    return not (
        np.any(faces[:, 0] == faces[:, 1])
        or np.any(faces[:, 1] == faces[:, 2])
        or np.any(faces[:, 2] == faces[:, 0])
    )


def _weld_if_needed(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    if _already_welded(mesh):
        return mesh
    return weld_mesh(mesh)


def _seed_isolated_components(
    mesh: trimesh.Trimesh,
    kept: np.ndarray,
    sel: SelectionSpec,
    patch_centroids: np.ndarray,
    inside: np.ndarray,
) -> np.ndarray:
    """Seed an editable island that the unbanded selection does not touch.

    A coarse face can hit the band while its centroid stays outside the
    selection. If every neighbor of that face is strict-outside, the seam
    surrounds the island and the flood never enters it.
    """
    faces = np.asarray(mesh.faces, dtype=np.int64)
    editable = np.nonzero(~np.asarray(kept, dtype=bool))[0]
    if len(editable) == 0 or len(patch_centroids) == 0:
        return inside
    groups = _editable_groups(faces, editable)
    if len(groups) <= 1:
        return inside
    original = np.asarray(mesh.vertices, dtype=np.float64)[faces].mean(axis=1)
    covered = _seed_centroids(original, sel)
    seeded = inside.copy()
    for members in groups:
        if covered[members].any():
            continue
        # The kernel can flip the diagonal of a coarse island, so the
        # replacement centroid is not the nearest centroid to the original one.
        island = trimesh.Trimesh(
            vertices=np.asarray(mesh.vertices, dtype=np.float64),
            faces=faces[members],
            process=False,
        )
        _closest, dist, _tid = island.nearest.on_surface(patch_centroids)
        seeded |= np.asarray(dist, dtype=np.float64) <= 1e-3
    return seeded


def _seed_centroids(centroids: np.ndarray, sel: SelectionSpec) -> np.ndarray:
    """Faces whose centroid lies in the unbanded selection seed the edited patch."""
    hit = np.zeros(len(centroids), dtype=bool)
    if sel.axis_aligned_box is not None:
        mn = np.asarray(sel.axis_aligned_box[0], dtype=np.float64)
        mx = np.asarray(sel.axis_aligned_box[1], dtype=np.float64)
        hit |= np.all(centroids >= mn, axis=1) & np.all(centroids <= mx, axis=1)
    if sel.z_range is not None:
        z0, z1 = sel.z_range
        if z0 > z1:
            z0, z1 = z1, z0
        hit |= (centroids[:, 2] >= z0) & (centroids[:, 2] <= z1)
    if sel.oriented_box is not None:
        from agent_cad_library.point_change.selection import _oriented_axes

        center, axes, half = _oriented_axes(sel.oriented_box)
        local = (centroids - center) @ axes.T
        hit |= np.all(np.abs(local) <= half, axis=1)
    if sel.plane is not None:
        normal = np.asarray(sel.plane["normal"], dtype=np.float64)
        normal = normal / max(float(np.linalg.norm(normal)), 1e-12)
        offset = float(sel.plane.get("offset", 0.0))
        signed = centroids @ normal - offset
        if sel.plane.get("side", "positive") == "negative":
            hit |= signed <= 0.0
        else:
            hit |= signed >= 0.0
    return hit


def _inward_direction(mesh: trimesh.Trimesh, local: trimesh.Trimesh) -> np.ndarray:
    """Pick the extrusion direction that steps from the patch into the solid."""
    normals = np.asarray(local.face_normals, dtype=np.float64)
    areas = np.asarray(local.area_faces, dtype=np.float64)
    normal = (normals * areas[:, None]).sum(axis=0)
    length = float(np.linalg.norm(normal))
    probes = np.asarray(local.triangles, dtype=np.float64).mean(axis=1)
    if len(probes) > 8:
        pick = np.linspace(0, len(probes) - 1, 8, dtype=np.int64)
        probes = probes[pick]
        normals = normals[pick]
        areas = areas[pick]
    if length >= 1e-8:
        # Patch faces keep the source winding, so the opposite of the outward
        # normal steps into the solid. A ray test is only the fallback.
        return -(normal / length)
    # A wrapping band can cancel the average normal. Step from each face
    # along its own normal and keep the side that lands inside the solid.
    delta = np.zeros(3, dtype=np.float64)
    for sign in (-1.0, 1.0):
        inside = mesh.contains(probes + sign * normals * 0.05)
        if inside.any():
            delta += sign * (normals[inside] * areas[inside, None]).sum(axis=0)
    length = float(np.linalg.norm(delta))
    if length < 1e-12:
        raise RuntimeError("editable patch normal is undefined")
    return delta / length


def _loops_from_bound(bound: np.ndarray) -> list[list[int]]:
    """Walk directed boundary edges into closed loops."""
    unused: dict[int, list[int]] = {}
    for i, j in bound:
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
                nxt_v = options.pop()
                if nxt_v == prev and options:
                    options.append(nxt_v)
                    nxt_v = options.pop()
                prev, cur = cur, nxt_v
            if closed and len(loop) >= 3:
                loops.append(loop)
    return loops


def build_local_solid(mesh: trimesh.Trimesh, sel: SelectionSpec) -> tuple[trimesh.Trimesh, np.ndarray]:
    """Close the editable patch so manifold can edit it without the untouched faces."""
    kept = triangle_mask(mesh.vertices, mesh.faces, sel, mode="outside_strict")
    if not kept.any():
        return weld_mesh(mesh), kept
    patch_faces = np.asarray(mesh.faces, dtype=np.int64)[~kept]
    used = np.unique(patch_faces)
    remap = np.full(len(mesh.vertices), -1, dtype=np.int64)
    remap[used] = np.arange(len(used), dtype=np.int64)
    # The solid only needs the patch vertices. Carrying the untouched vertices
    # made the 1.31M-face build spend its time on a mostly unused vertex array.
    local = trimesh.Trimesh(
        vertices=np.asarray(mesh.vertices, dtype=np.float64)[used],
        faces=remap[patch_faces],
        process=False,
    )
    direction = _inward_direction(mesh, local)
    mn, mx = selection_clip_box(mesh, sel)
    margin = float(np.linalg.norm(mx - mn) + 2.0)
    verts = np.asarray(local.vertices, dtype=np.float64)
    faces = np.asarray(local.faces, dtype=np.int64)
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
    bound = directed[order][boundary]
    loops = _loops_from_bound(bound)
    if not loops:
        raise RuntimeError("editable patch has no boundary to close")
    far_ids = np.unique(bound.ravel())
    far_index = np.full(int(verts.shape[0]), -1, dtype=np.int64)
    far_index[far_ids] = np.arange(len(far_ids), dtype=np.int64)
    extruded = verts[far_ids] + direction * margin
    loop_of = np.full(int(verts.shape[0]), -1, dtype=np.int64)
    cap_centers = []
    for loop_i, loop in enumerate(loops):
        ids = np.asarray(loop, dtype=np.int64)
        loop_of[ids] = loop_i
        cap_centers.append(extruded[far_index[ids]].mean(axis=0))
    bound_i = bound[:, 0]
    bound_j = bound[:, 1]
    far_i = len(verts) + far_index[bound_i]
    far_j = len(verts) + far_index[bound_j]
    # The wall uses the reverse of the patch edge. The cap reverses the extruded
    # edge, or the solid winding is inconsistent and the full orient walk runs.
    walls = np.empty((len(bound) * 2, 3), dtype=np.int64)
    walls[0::2] = np.column_stack([bound_j, bound_i, far_i])
    walls[1::2] = np.column_stack([bound_j, far_i, far_j])
    cap_id = len(verts) + len(far_ids) + loop_of[bound_i]
    caps = np.column_stack([far_j, far_i, cap_id])
    solid_verts = np.vstack([verts, extruded, np.asarray(cap_centers, dtype=np.float64)])
    solid_faces = np.vstack([faces, walls, caps])
    solid = trimesh.Trimesh(vertices=solid_verts, faces=solid_faces, process=False)
    if not _winding_ok(solid.faces):
        solid = _orient_faces(solid)
    if _signed_volume(solid.vertices, solid.faces) < 0.0:
        solid.faces = np.asarray(solid.faces)[:, ::-1]
    return solid, kept


def stitch_local_result(
    mesh: trimesh.Trimesh,
    kernel: trimesh.Trimesh,
    kept: np.ndarray,
    sel: SelectionSpec,
) -> trimesh.Trimesh:
    """Copy strict-outside faces by index and attach the edited patch at the original seam."""
    patch = _Patch(kernel.vertices, kernel.faces)
    # The kept boundary is the editable patch boundary. Scanning the smaller
    # patch avoids an open-edge pass over every untouched face.
    seam = _open_edges(np.asarray(mesh.faces, dtype=np.int64)[~kept])
    base_v = np.asarray(mesh.vertices, dtype=np.float64)
    # Manifold writes float32 vertices, so a seam vertex is matched within the
    # restore tolerance. A miss still lies on a kernel edge, and that edge is split.
    from scipy.spatial import cKDTree

    seam_ids = np.unique(np.asarray(seam, dtype=np.int64).ravel()) if len(seam) else np.zeros(0, dtype=np.int64)
    kernel_tree = cKDTree(np.asarray(kernel.vertices, dtype=np.float64))
    kept_to_patch: dict[int, int] = {}
    missing: list[int] = []
    if len(seam_ids):
        dist, idx = kernel_tree.query(base_v[seam_ids], k=1)
        for vid, gap, hit in zip(seam_ids, np.atleast_1d(dist), np.atleast_1d(idx)):
            if float(gap) <= 1e-4:
                kept_to_patch[int(vid)] = int(hit)
            else:
                missing.append(int(vid))
    _imprint_seam_points(patch, base_v, missing, kept_to_patch)
    mapped: list[tuple[int, int]] = []
    ends: list[tuple[int, int]] = []
    for a, b in seam:
        ia = kept_to_patch.get(int(a))
        ib = kept_to_patch.get(int(b))
        if ia is None or ib is None:
            raise RuntimeError("kernel surface does not contain the unchanged seam")
        ends.append((ia, ib))
    # Insert every seam vertex before constraining. A later insert can split an
    # edge that an earlier constrain already placed, and the barrier must follow
    # the chain of vertices that now lies on the original seam segment.
    for ia, ib in ends:
        if not patch.constrain(ia, ib):
            raise RuntimeError("could not imprint the unchanged seam onto the kernel mesh")
    for ia, ib in ends:
        chain = _chain_on_segment(patch, ia, ib)
        mapped.extend(zip(chain, chain[1:]))
    patch_faces = np.asarray(patch.f, dtype=np.int64)
    centroids = patch.v[patch_faces].mean(axis=1)
    inside = _seed_centroids(centroids, sel)
    inside = _seed_isolated_components(mesh, kept, sel, centroids, inside)
    if not inside.any() and sel.axis_aligned_box is not None:
        band = float(sel.transition_band_mm)
        mn = np.asarray(sel.axis_aligned_box[0], dtype=np.float64) - band
        mx = np.asarray(sel.axis_aligned_box[1], dtype=np.float64) + band
        inside = np.all(centroids >= mn, axis=1) & np.all(centroids <= mx, axis=1)
    if not inside.any() and sel.z_range is not None:
        band = float(sel.transition_band_mm)
        z0, z1 = sel.z_range
        if z0 > z1:
            z0, z1 = z1, z0
        inside = (centroids[:, 2] >= z0 - band) & (centroids[:, 2] <= z1 + band)
    if inside.any() and sel.z_range is not None and sel.axis_aligned_box is None:
        # A z-range seed is only a height test. The closing cap can sit inside
        # that height and still be off the part, so a seed must also lie near
        # the editable patch. A box seed already rejects the cap.
        patch_mesh = trimesh.Trimesh(
            vertices=base_v,
            faces=np.asarray(mesh.faces, dtype=np.int64)[~kept],
            process=False,
        )
        seed_points = centroids[inside]
        seed_dist = np.empty(len(seed_points), dtype=np.float64)
        # trimesh caps the candidate list, so query the seeds in batches.
        for start in range(0, len(seed_points), 512):
            stop = min(start + 512, len(seed_points))
            _closest, dist, _tid = patch_mesh.nearest.on_surface(seed_points[start:stop])
            seed_dist[start:stop] = dist
        near = np.zeros(len(centroids), dtype=bool)
        near[np.nonzero(inside)[0][seed_dist <= max(1.0, float(sel.transition_band_mm))]] = True
        if near.any():
            inside = near
    if not inside.any():
        raise RuntimeError("edited patch has no face inside the selection")
    keep = _flood_across_seam(patch_faces, mapped, inside)
    remain = _orient_patch(
        patch_faces[keep],
        mapped,
        np.asarray(mesh.faces, dtype=np.int64)[~kept],
        seam,
        kept_to_patch,
    )
    kept_faces = np.asarray(mesh.faces, dtype=np.int64)[kept]
    patch_faces = np.asarray(remain, dtype=np.int64)
    if len(patch_faces):
        patch_faces = patch_faces + len(base_v)
        faces_out = np.vstack([kept_faces, patch_faces])
    else:
        faces_out = kept_faces
    combined = trimesh.Trimesh(
        vertices=np.vstack([base_v, patch.v]),
        faces=faces_out,
        process=False,
    )
    patch_mask = np.zeros(len(combined.faces), dtype=bool)
    patch_mask[len(kept_faces) :] = True
    combined = _snap_mapped_seam(combined, len(base_v), kept_to_patch, patch_mask)
    patch_mask = patch_mask[np.asarray(combined.metadata.pop("face_keep"), dtype=bool)]
    combined = _snap_patch_to_base(combined, len(base_v), seam_ids, patch_mask=patch_mask)
    patch_mask = patch_mask[np.asarray(combined.metadata.pop("face_keep"), dtype=bool)]
    # Kept faces were copied by index. Only the appended patch can hold a remesh
    # child that landed outside the band, so the sliver scan stays on that patch.
    combined = _pull_slivers_into_band(mesh, combined, kept, sel, candidates=patch_mask)
    # The kept faces are the input faces. If the patch and the seam are closed,
    # the stitched mesh is closed whenever the input was closed. A full edge
    # sort of the untouched faces is the fallback when that local check fails.
    if _patch_closed(combined.faces, patch_mask, seam):
        combined = _compact_unreferenced(combined)
        return combined
    combined = _compact_unreferenced(combined)
    if not _winding_ok(combined.faces):
        combined = weld_mesh(combined)
        if _signed_volume(combined.vertices, combined.faces) < 0.0:
            combined.faces = np.asarray(combined.faces)[:, ::-1]
        if not _winding_ok(combined.faces):
            combined = _orient_faces(combined)
            if _signed_volume(combined.vertices, combined.faces) < 0.0:
                combined.faces = np.asarray(combined.faces)[:, ::-1]
            if not _winding_ok(combined.faces):
                raise RuntimeError("local kernel stitch left an open seam")
    elif _signed_volume(combined.vertices, combined.faces) < 0.0:
        combined.faces = np.asarray(combined.faces)[:, ::-1]
    return combined


def _signed_volume(vertices: np.ndarray, faces: np.ndarray) -> float:
    verts = np.asarray(vertices, dtype=np.float64)
    faces = np.asarray(faces, dtype=np.int64)
    if len(faces) == 0:
        return 0.0
    a = verts[faces[:, 0]]
    b = verts[faces[:, 1]]
    c = verts[faces[:, 2]]
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)


def _edge_groups(faces: np.ndarray, span: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    directed = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0)
    lo = np.minimum(directed[:, 0], directed[:, 1])
    hi = np.maximum(directed[:, 0], directed[:, 1])
    packed = lo * span + hi
    order = np.argsort(packed, kind="mergesort")
    packed = packed[order]
    directed = directed[order]
    start = np.ones(len(packed), dtype=bool)
    if len(packed):
        start[1:] = packed[1:] != packed[:-1]
    first = np.nonzero(start)[0]
    counts = np.diff(np.append(first, len(packed)))
    return packed, directed, first, counts


def _patch_closed(faces: np.ndarray, patch_mask: np.ndarray, seam: np.ndarray) -> bool:
    """True when patch edges and seam edges are each shared by two opposite faces."""
    faces = np.asarray(faces, dtype=np.int64)
    patch_mask = np.asarray(patch_mask, dtype=bool)
    seam = np.asarray(seam, dtype=np.int64)
    if len(faces) == 0 or len(patch_mask) != len(faces) or not patch_mask.any():
        return False
    patch = faces[patch_mask]
    span = int(faces.max()) + 1
    packed, directed, first, counts = _edge_groups(patch, span)
    seam_keys = np.zeros(0, dtype=np.int64)
    if len(seam):
        seam_keys = np.minimum(seam[:, 0], seam[:, 1]) * span + np.maximum(seam[:, 0], seam[:, 1])
    keys = packed[first]
    seam_hit = np.isin(keys, seam_keys) if len(seam_keys) else np.zeros(len(keys), dtype=bool)
    if bool(np.any(counts[seam_hit] != 1)):
        return False
    interior = ~seam_hit
    if bool(np.any(counts[interior] != 2)):
        return False
    pair = first[interior]
    if len(pair) and bool(
        np.any((directed[pair, 0] == directed[pair + 1, 0]) & (directed[pair, 1] == directed[pair + 1, 1]))
    ):
        return False
    if len(seam_keys) == 0:
        return True
    seam_verts = np.unique(seam)
    marked = np.zeros(int(faces.max()) + 1, dtype=bool)
    marked[seam_verts] = True
    touch = marked[faces].any(axis=1)
    kept_touch = faces[touch & ~patch_mask]
    if len(kept_touch) == 0:
        return False
    kept_packed, kept_directed, kept_first, kept_counts = _edge_groups(kept_touch, span)
    kept_keys = kept_packed[kept_first]
    seam_keys_hit = keys[seam_hit]
    seam_rows = first[seam_hit]
    loc = np.searchsorted(kept_keys, seam_keys_hit)
    if len(seam_keys_hit) == 0:
        return True
    if bool(np.any(loc >= len(kept_keys))):
        return False
    loc = np.minimum(loc, len(kept_keys) - 1)
    if bool(np.any(kept_keys[loc] != seam_keys_hit) or np.any(kept_counts[loc] != 1)):
        return False
    kept_rows = kept_first[loc]
    opposite = (directed[seam_rows, 0] == kept_directed[kept_rows, 1]) & (
        directed[seam_rows, 1] == kept_directed[kept_rows, 0]
    )
    return bool(np.all(opposite))


def _winding_ok(faces: np.ndarray) -> bool:
    faces = np.asarray(faces, dtype=np.int64)
    if len(faces) == 0:
        return False
    directed = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0)
    lo = np.minimum(directed[:, 0], directed[:, 1])
    hi = np.maximum(directed[:, 0], directed[:, 1])
    span = int(max(int(hi.max()), int(lo.max()))) + 1
    packed = lo * span + hi
    order = np.argsort(packed, kind="mergesort")
    packed = packed[order]
    directed = directed[order]
    if len(packed) % 2 or not bool(np.all(packed[0::2] == packed[1::2])):
        return False
    same = (directed[0::2, 0] == directed[1::2, 0]) & (directed[0::2, 1] == directed[1::2, 1])
    return not bool(np.any(same))


def _ordered_rows(soup: np.ndarray) -> np.ndarray:
    tris = np.asarray(soup, dtype=np.float32)
    if len(tris) == 0:
        return np.zeros((0, 9), dtype=np.float32)
    order = np.lexsort((tris[:, :, 2], tris[:, :, 1], tris[:, :, 0]), axis=1)
    ordered = np.take_along_axis(tris, order[:, :, None], axis=1)
    return np.ascontiguousarray(ordered.reshape(len(ordered), 9))


def _row_keys(rows: np.ndarray) -> np.ndarray:
    rows = np.ascontiguousarray(rows)
    return rows.view(np.dtype((np.void, rows.dtype.itemsize * rows.shape[1]))).ravel()


def _hash_rows(rows: np.ndarray) -> np.ndarray:
    bits = np.ascontiguousarray(rows, dtype=np.float32).view(np.uint32)
    hashed = np.zeros(len(rows), dtype=np.uint64)
    for col in range(bits.shape[1]):
        hashed = hashed * np.uint64(16777619) ^ bits[:, col].astype(np.uint64)
    return hashed


def _snap_mapped_seam(
    mesh: trimesh.Trimesh,
    base_count: int,
    kept_to_patch: dict[int, int],
    patch_mask: np.ndarray | None = None,
) -> trimesh.Trimesh:
    """Point mapped seam vertices at the original vertex index."""
    if not kept_to_patch or base_count <= 0:
        mesh.metadata["face_keep"] = np.ones(len(mesh.faces), dtype=bool)
        return mesh
    remap = np.arange(len(mesh.vertices), dtype=np.int64)
    kept_ids = np.fromiter(kept_to_patch.keys(), dtype=np.int64, count=len(kept_to_patch))
    patch_ids = np.fromiter(kept_to_patch.values(), dtype=np.int64, count=len(kept_to_patch))
    src = base_count + patch_ids
    valid = (src >= 0) & (src < len(remap)) & (kept_ids >= 0) & (kept_ids < base_count)
    remap[src[valid]] = kept_ids[valid]
    faces = np.asarray(mesh.faces, dtype=np.int64).copy()
    # Kept faces use only original indices. Remap the appended patch rows.
    if patch_mask is None:
        patch_rows = np.nonzero((faces >= base_count).any(axis=1))[0]
    else:
        patch_rows = np.nonzero(np.asarray(patch_mask, dtype=bool))[0]
    if len(patch_rows):
        faces[patch_rows] = remap[faces[patch_rows]]
    keep = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])
    out = trimesh.Trimesh(vertices=mesh.vertices, faces=faces[keep], process=False)
    out.metadata["face_keep"] = keep
    return out


def _snap_patch_to_base(
    mesh: trimesh.Trimesh,
    base_count: int,
    seam_ids: np.ndarray,
    tol: float = 1e-6,
    patch_mask: np.ndarray | None = None,
) -> trimesh.Trimesh:
    """Snap kernel vertices onto original vertices. Original coordinates stay put."""
    from scipy.spatial import cKDTree

    verts = np.asarray(mesh.vertices, dtype=np.float64).copy()
    if base_count <= 0 or base_count >= len(verts):
        mesh.metadata["face_keep"] = np.ones(len(mesh.faces), dtype=bool)
        return mesh
    faces_now = np.asarray(mesh.faces, dtype=np.int64)
    live = np.unique(faces_now[faces_now >= base_count]) if len(faces_now) else np.zeros(0, dtype=np.int64)
    seam_ids = np.asarray(seam_ids, dtype=np.int64)
    if len(live) == 0 or len(seam_ids) == 0:
        mesh.metadata["face_keep"] = np.ones(len(mesh.faces), dtype=bool)
        return mesh
    # Only a seam vertex can coincide with an original vertex. A tree of the
    # whole mesh made this snap cost grow with the untouched face count.
    tree = cKDTree(verts[seam_ids])
    dist, idx = tree.query(verts[live], k=1)
    hit = np.asarray(dist) <= tol
    if not np.any(hit):
        mesh.metadata["face_keep"] = np.ones(len(mesh.faces), dtype=bool)
        return mesh
    remap = np.arange(len(verts), dtype=np.int64)
    remap[live[hit]] = seam_ids[np.asarray(idx)[hit]]
    faces = faces_now.copy()
    if patch_mask is None:
        patch_rows = np.nonzero((faces >= base_count).any(axis=1))[0]
    else:
        patch_rows = np.nonzero(np.asarray(patch_mask, dtype=bool))[0]
    if len(patch_rows):
        faces[patch_rows] = remap[faces[patch_rows]]
    keep = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])
    out = trimesh.Trimesh(vertices=verts, faces=faces[keep], process=False)
    out.metadata["face_keep"] = keep
    return out


def _hashed_missing(rows: np.ndarray, base_hash: np.ndarray, base_ordered: np.ndarray) -> np.ndarray:
    if len(rows) == 0:
        return np.zeros(0, dtype=bool)
    query_hash = _hash_rows(rows)
    left = np.searchsorted(base_hash, query_hash, side="left")
    right = np.searchsorted(base_hash, query_hash, side="right")
    missing = left >= right
    hit = np.nonzero(~missing)[0]
    if len(hit) == 0 or len(base_ordered) == 0:
        return missing
    first = np.minimum(left[hit], len(base_ordered) - 1)
    same = np.all(base_ordered[first] == rows[hit], axis=1)
    missing[hit[same]] = False
    collide = hit[(~same) & ((right[hit] - left[hit]) > 1)]
    for i in collide:
        if np.any(np.all(base_ordered[left[i] : right[i]] == rows[i], axis=1)):
            missing[i] = False
    return missing


def _watertight_faces(faces: np.ndarray) -> bool:
    faces = np.asarray(faces, dtype=np.int64)
    if len(faces) == 0:
        return False
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0)
    lo = np.minimum(edges[:, 0], edges[:, 1])
    hi = np.maximum(edges[:, 0], edges[:, 1])
    span = int(max(int(hi.max()), int(lo.max()))) + 1
    packed = np.sort(lo * span + hi, kind="mergesort")
    if len(packed) % 2:
        return False
    paired = packed[0::2] == packed[1::2]
    if not bool(np.all(paired)):
        return False
    if len(packed) >= 4 and bool(np.any(packed[2::2] == packed[1:-1:2])):
        return False
    return True


def _directed_boundary(faces: np.ndarray) -> dict[tuple[int, int], tuple[int, int]]:
    directed: dict[tuple[int, int], tuple[int, int]] = {}
    counts: dict[tuple[int, int], int] = defaultdict(int)
    for face in np.asarray(faces, dtype=np.int64):
        a, b, c = (int(v) for v in face)
        for u, v in ((a, b), (b, c), (c, a)):
            key = tuple(sorted((u, v)))
            counts[key] += 1
            directed[key] = (u, v)
    return {key: directed[key] for key, count in counts.items() if count == 1}


def _edge_pairs(faces: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, int]:
    """Face pairs that share an edge, plus the packed edge key of each pair."""
    faces = np.asarray(faces, dtype=np.int64)
    n = len(faces)
    if n == 0:
        empty = np.zeros(0, dtype=np.int64)
        return empty, empty, empty, empty, 1
    directed = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0)
    owners = np.tile(np.arange(n, dtype=np.int64), 3)
    lo = np.minimum(directed[:, 0], directed[:, 1])
    hi = np.maximum(directed[:, 0], directed[:, 1])
    span = int(hi.max()) + 1
    packed = lo * span + hi
    order = np.argsort(packed, kind="mergesort")
    packed = packed[order]
    directed = directed[order]
    owners = owners[order]
    same = np.nonzero(packed[1:] == packed[:-1])[0]
    left = owners[same]
    right = owners[same + 1]
    same_dir = (directed[same, 0] == directed[same + 1, 0]) & (directed[same, 1] == directed[same + 1, 1])
    return left, right, same_dir, packed[same], span


def _flood_across_seam(faces: np.ndarray, seam_edges, seeds: np.ndarray) -> np.ndarray:
    """Keep faces reached from a seed without crossing an imprinted seam edge."""
    faces = np.asarray(faces, dtype=np.int64)
    seeds = np.asarray(seeds, dtype=bool)
    if len(faces) == 0:
        return seeds
    left, right, _same_dir, keys, span = _edge_pairs(faces)
    if len(seam_edges):
        seam = np.asarray(seam_edges, dtype=np.int64)
        seam_keys = np.unique(np.minimum(seam[:, 0], seam[:, 1]) * span + np.maximum(seam[:, 0], seam[:, 1]))
        open_edge = ~np.isin(keys, seam_keys)
        left = left[open_edge]
        right = right[open_edge]
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    if len(left) == 0:
        labels = np.arange(len(faces), dtype=np.int64)
    else:
        graph = coo_matrix(
            (np.ones(len(left), dtype=np.int8), (left, right)),
            shape=(len(faces), len(faces)),
        )
        _count, labels = connected_components(graph, directed=False)
    if not seeds.any():
        return np.zeros(len(faces), dtype=bool)
    return np.isin(labels, np.unique(labels[seeds]))


def _orient_patch(faces, seam_edges, editable_faces, kept_seam, kept_to_patch) -> np.ndarray:
    """Wind the edited patch so each seam edge runs opposite the kept boundary."""
    oriented = np.asarray(faces, dtype=np.int64).copy()
    if len(oriented) == 0:
        return oriented
    left, right, same_dir, keys, span = _edge_pairs(oriented)
    neighbors: list[list[tuple[int, bool]]] = [[] for _ in range(len(oriented))]
    for a, b, flip in zip(left.tolist(), right.tolist(), same_dir.tolist()):
        neighbors[a].append((b, bool(flip)))
        neighbors[b].append((a, bool(flip)))
    seam_keys = set()
    if len(seam_edges):
        seam = np.asarray(seam_edges, dtype=np.int64)
        seam_keys = set((np.minimum(seam[:, 0], seam[:, 1]) * span + np.maximum(seam[:, 0], seam[:, 1])).tolist())
    start = 0
    if seam_keys:
        face_keys = np.concatenate(
            [
                np.minimum(oriented[:, 0], oriented[:, 1]) * span + np.maximum(oriented[:, 0], oriented[:, 1]),
                np.minimum(oriented[:, 1], oriented[:, 2]) * span + np.maximum(oriented[:, 1], oriented[:, 2]),
                np.minimum(oriented[:, 2], oriented[:, 0]) * span + np.maximum(oriented[:, 2], oriented[:, 0]),
            ]
        )
        hit = np.isin(face_keys, np.fromiter(seam_keys, dtype=np.int64, count=len(seam_keys)))
        if hit.any():
            start = int(np.nonzero(hit)[0][0] % len(oriented))
    seen = np.zeros(len(oriented), dtype=bool)
    stack = [start]
    seen[start] = True
    while stack:
        idx = stack.pop()
        for other, _flip in neighbors[idx]:
            if seen[other]:
                continue
            # Recompute the shared direction after earlier flips. The stored
            # flag is the direction at build time, before this walk.
            if _faces_share_direction(oriented[idx], oriented[other]):
                oriented[other] = oriented[other][[0, 2, 1]]
            seen[other] = True
            stack.append(other)
    kept_seam = np.asarray(kept_seam, dtype=np.int64)
    editable = np.asarray(editable_faces, dtype=np.int64)
    if len(editable) == 0 or len(kept_seam) == 0:
        return oriented
    directed = np.concatenate([editable[:, [0, 1]], editable[:, [1, 2]], editable[:, [2, 0]]], axis=0)
    seam_lo = np.minimum(kept_seam[:, 0], kept_seam[:, 1])
    seam_hi = np.maximum(kept_seam[:, 0], kept_seam[:, 1])
    span_k = int(max(int(directed.max()), int(seam_hi.max()))) + 1
    seam_packed = seam_lo * span_k + seam_hi
    edge_lo = np.minimum(directed[:, 0], directed[:, 1])
    edge_hi = np.maximum(directed[:, 0], directed[:, 1])
    packed = edge_lo * span_k + edge_hi
    hit = np.isin(packed, seam_packed)
    # Kept boundary direction is the reverse of the editable face across the seam.
    kept_dir = {
        (int(min(u, v)), int(max(u, v))): (int(v), int(u))
        for u, v in directed[hit]
    }
    patch_dir = {}
    for a, b, c in oriented:
        a, b, c = int(a), int(b), int(c)
        for u, v in ((a, b), (b, c), (c, a)):
            patch_dir[(min(u, v), max(u, v))] = (u, v)
    flip = False
    for a, b in kept_seam:
        a, b = int(a), int(b)
        key = (min(a, b), max(a, b))
        if key not in kept_dir or a not in kept_to_patch or b not in kept_to_patch:
            continue
        ia, ib = kept_to_patch[a], kept_to_patch[b]
        pkey = (min(ia, ib), max(ia, ib))
        if pkey not in patch_dir:
            continue
        kept_same = kept_dir[key] == (a, b)
        patch_same = patch_dir[pkey] == (ia, ib)
        if kept_same == patch_same:
            flip = True
        break
    if flip:
        oriented = oriented[:, [0, 2, 1]]
    return oriented


def _faces_share_direction(face_a: np.ndarray, face_b: np.ndarray) -> bool:
    a0, a1, a2 = int(face_a[0]), int(face_a[1]), int(face_a[2])
    directed_a = {(a0, a1), (a1, a2), (a2, a0)}
    b0, b1, b2 = int(face_b[0]), int(face_b[1]), int(face_b[2])
    return (b0, b1) in directed_a or (b1, b2) in directed_a or (b2, b0) in directed_a


def _orient_faces(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Make adjacent faces wind opposite ways, starting from face 0."""
    faces = np.asarray(mesh.faces, dtype=np.int64).copy()
    packed, owners, _span = _edge_owners(faces)
    # An open or non-manifold edge list cannot be paired. The caller treats a
    # failed orient as an open seam.
    if len(packed) % 2:
        return mesh
    # Pair the two faces on each manifold edge once, then walk those pairs.
    paired = packed[0::2] == packed[1::2]
    left = owners[0::2][paired]
    right = owners[1::2][paired]
    adj: list[list[int]] = [[] for _ in range(len(faces))]
    for a, b in zip(left.tolist(), right.tolist()):
        adj[a].append(b)
        adj[b].append(a)
    seen = np.zeros(len(faces), dtype=bool)
    for start in range(len(faces)):
        if seen[start]:
            continue
        seen[start] = True
        stack = [start]
        while stack:
            idx = stack.pop()
            a, b, c = (int(v) for v in faces[idx])
            directed = {(a, b), (b, c), (c, a)}
            for other in adj[idx]:
                if seen[other]:
                    continue
                oa, ob, oc = (int(v) for v in faces[other])
                if directed & {(oa, ob), (ob, oc), (oc, oa)}:
                    faces[other] = faces[other][::-1]
                seen[other] = True
                stack.append(other)
    mesh.faces = faces
    return mesh


def _edge_owners(faces: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    faces = np.asarray(faces, dtype=np.int64)
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0)
    owners = np.tile(np.arange(len(faces), dtype=np.int64), 3)
    lo = np.minimum(edges[:, 0], edges[:, 1])
    hi = np.maximum(edges[:, 0], edges[:, 1])
    span = int(faces.max()) + 1 if len(faces) else 1
    packed = lo * span + hi
    order = np.argsort(packed, kind="mergesort")
    return packed[order], owners[order], span


def _edge_neighbors(packed: np.ndarray, owners: np.ndarray, span: int, a: int, b: int) -> np.ndarray:
    key = min(a, b) * span + max(a, b)
    left = int(np.searchsorted(packed, key, side="left"))
    right = int(np.searchsorted(packed, key, side="right"))
    return owners[left:right]


class _SubsetEdgeIndex:
    """Neighbor lookup limited to faces that touch a small illegal patch."""

    def __init__(self, faces: np.ndarray, face_ids: np.ndarray):
        self.overlay: dict[tuple[int, int], list[int]] = {}
        for face_id in face_ids:
            self.add(int(face_id), faces[int(face_id)])

    def neighbors(self, a: int, b: int) -> list[int]:
        return list(self.overlay.get((min(a, b), max(a, b)), []))

    def drop(self, face_id: int, face: np.ndarray) -> None:
        a, b, c = (int(v) for v in face)
        for u, v in ((a, b), (b, c), (c, a)):
            key = (min(u, v), max(u, v))
            owners = self.overlay.get(key, [])
            self.overlay[key] = [other for other in owners if other != face_id]

    def add(self, face_id: int, face: np.ndarray) -> None:
        a, b, c = (int(v) for v in face)
        for u, v in ((a, b), (b, c), (c, a)):
            key = (min(u, v), max(u, v))
            owners = self.overlay.setdefault(key, [])
            if face_id not in owners:
                owners.append(face_id)


class _EdgeIndex:
    """Neighbor lookup on a sorted edge index, with edits kept in a small overlay."""

    def __init__(self, faces: np.ndarray):
        self.packed, self.owners, self.span = _edge_owners(faces)
        self.overlay: dict[int, list[int]] = {}

    def neighbors(self, a: int, b: int) -> list[int]:
        key = min(a, b) * self.span + max(a, b)
        hit = self.overlay.get(key)
        if hit is not None:
            return hit
        found = _edge_neighbors(self.packed, self.owners, self.span, a, b)
        return [int(face) for face in found]

    def _mutable(self, a: int, b: int) -> list[int]:
        key = min(a, b) * self.span + max(a, b)
        hit = self.overlay.get(key)
        if hit is None:
            hit = self.neighbors(a, b)
            self.overlay[key] = hit
        return hit

    def drop(self, face_id: int, face: np.ndarray) -> None:
        a, b, c = (int(v) for v in face)
        for u, v in ((a, b), (b, c), (c, a)):
            owners = self._mutable(u, v)
            self.overlay[min(u, v) * self.span + max(u, v)] = [other for other in owners if other != face_id]

    def add(self, face_id: int, face: np.ndarray) -> None:
        a, b, c = (int(v) for v in face)
        for u, v in ((a, b), (b, c), (c, a)):
            owners = self._mutable(u, v)
            if face_id not in owners:
                owners.append(face_id)


def _split_faces_on_edge(faces: np.ndarray, i: int, j: int, k: int) -> np.ndarray | None:
    """Replace every face on edge (i, j) with two faces that meet at vertex k."""
    hit = np.any(faces == i, axis=1) & np.any(faces == j, axis=1)
    if not bool(hit.any()):
        return None
    src = faces[hit]
    children = np.empty((int(hit.sum()) * 2, 3), dtype=np.int64)
    for n, (a, b, c) in enumerate(src):
        a, b, c = int(a), int(b), int(c)
        if {a, b} == {i, j}:
            children[2 * n] = (a, k, c)
            children[2 * n + 1] = (k, b, c)
        elif {b, c} == {i, j}:
            children[2 * n] = (b, k, a)
            children[2 * n + 1] = (k, c, a)
        else:
            children[2 * n] = (c, k, b)
            children[2 * n + 1] = (k, a, b)
    return np.vstack([faces[~hit], children])


def _imprint_seam_points(
    patch: _Patch,
    base_v: np.ndarray,
    missing: list[int],
    kept_to_patch: dict[int, int],
) -> None:
    """Place each missing seam vertex on the kernel edge that already contains it."""
    if not missing:
        return
    faces = np.asarray(patch.f, dtype=np.int64)
    edges = np.unique(
        np.sort(
            np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0),
            axis=1,
        ),
        axis=0,
    )
    pending = list(missing)
    guard = 0
    faces_np = np.asarray(patch.f, dtype=np.int64)
    while pending and guard < len(missing) + 2:
        guard += 1
        points = base_v[np.asarray(pending, dtype=np.int64)]
        starts = patch.v[edges[:, 0]]
        ends_xyz = patch.v[edges[:, 1]]
        direction = ends_xyz - starts
        length2 = np.einsum("ij,ij->i", direction, direction)
        denom = np.maximum(length2, 1e-18)
        # A missing seam point lies on one kernel edge. Score the edges around
        # the nearest kernel vertices, and fall back to every edge if that misses.
        from scipy.spatial import cKDTree

        tree = cKDTree(patch.v)
        incident: dict[int, list[int]] = {}
        for edge_i, (ea, eb) in enumerate(edges):
            incident.setdefault(int(ea), []).append(edge_i)
            incident.setdefault(int(eb), []).append(edge_i)
        placed: list[int] = []
        groups: dict[tuple[int, int], list[tuple[float, int]]] = {}
        k_near = min(12, len(patch.v))
        _near_d, near_idx = tree.query(points, k=k_near)
        near_idx = np.atleast_2d(near_idx)
        for row, vid in enumerate(pending):
            point = points[row]
            cand = []
            for vert in np.atleast_1d(near_idx[row]):
                cand.extend(incident.get(int(vert), []))
            hit = -1
            dist = 1e9
            t_hit = 0.0
            if cand:
                idx = np.unique(np.asarray(cand, dtype=np.int64))
                delta = point - starts[idx]
                t = np.clip(np.einsum("ij,ij->i", delta, direction[idx]) / denom[idx], 0.0, 1.0)
                proj = starts[idx] + t[:, None] * direction[idx]
                dist_n = np.linalg.norm(proj - point, axis=1)
                local = int(np.argmin(dist_n))
                hit = int(idx[local])
                dist = float(dist_n[local])
                t_hit = float(t[local])
            if hit < 0 or dist > 1e-4 or not (1e-5 < t_hit < 1.0 - 1e-5):
                delta = point - starts
                t = np.clip(np.einsum("ij,ij->i", delta, direction) / denom, 0.0, 1.0)
                proj = starts + t[:, None] * direction
                dist_n = np.linalg.norm(proj - point, axis=1)
                hit = int(np.argmin(dist_n))
                dist = float(dist_n[hit])
                t_hit = float(t[hit])
            if hit < 0 or dist > 1e-4 or not (1e-5 < t_hit < 1.0 - 1e-5):
                patch.f = [tuple(map(int, face)) for face in faces_np]
                inserted = patch.insert_point(point)
                if inserted is None:
                    raise RuntimeError("kernel surface does not contain the unchanged seam")
                kept_to_patch[int(vid)] = int(inserted)
                placed.append(int(vid))
                faces_np = np.asarray(patch.f, dtype=np.int64)
                continue
            edge = (int(edges[hit, 0]), int(edges[hit, 1]))
            groups.setdefault(edge, []).append((t_hit, int(vid)))
        # Split the far end of each edge first so an earlier split does not move
        # a later point onto a child edge that this pass has not named yet.
        for (i, j), hits in groups.items():
            hits.sort(reverse=True)
            current_j = j
            for _t, vid in hits:
                k = len(patch.v)
                split_faces = _split_faces_on_edge(faces_np, i, current_j, k)
                if split_faces is None:
                    patch.f = [tuple(map(int, face)) for face in faces_np]
                    split = patch.insert_point(base_v[vid])
                    if split is None:
                        raise RuntimeError("kernel surface does not contain the unchanged seam")
                    kept_to_patch[int(vid)] = int(split)
                    faces_np = np.asarray(patch.f, dtype=np.int64)
                else:
                    patch.v = np.vstack([patch.v, base_v[vid]])
                    faces_np = split_faces
                    kept_to_patch[int(vid)] = k
                placed.append(int(vid))
                current_j = int(kept_to_patch[int(vid)])
        pending = [vid for vid in pending if vid not in set(placed)]
        if pending:
            edges = np.unique(
                np.sort(
                    np.concatenate([faces_np[:, [0, 1]], faces_np[:, [1, 2]], faces_np[:, [2, 0]]], axis=0),
                    axis=1,
                ),
                axis=0,
            )
    patch.f = [tuple(map(int, face)) for face in faces_np]
    patch._touch_faces()
    if pending:
        raise RuntimeError("kernel surface does not contain the unchanged seam")


def _pull_slivers_into_band(
    base: trimesh.Trimesh,
    out: trimesh.Trimesh,
    kept: np.ndarray,
    sel: SelectionSpec,
    candidates: np.ndarray | None = None,
) -> trimesh.Trimesh:
    """Flip a band edge when a remesh child landed strictly outside the band.

    The child is not an original outside triangle, so the unchanged proof rejects
    it. The neighbor across the band still hits the band, and one edge flip puts
    both triangles back on the editable side without moving a kept vertex.
    """
    faces = np.asarray(out.faces, dtype=np.int64)
    verts = np.asarray(out.vertices, dtype=np.float64)
    # A remesh child can land outside the clip box. The scan stays off the clip
    # box, and it stays off faces that were copied from the input by index.
    if candidates is None:
        scan_idx = np.arange(len(faces), dtype=np.int64)
    else:
        scan_idx = np.nonzero(np.asarray(candidates, dtype=bool))[0]
    # Copied faces stay strict-outside, so a flip cannot treat one as a band neighbor.
    strict = np.ones(len(faces), dtype=bool)
    if len(scan_idx):
        strict[scan_idx] = triangle_mask(verts, faces[scan_idx], sel, mode="outside_strict")
    # Only scanned faces can be new. Copied faces were marked strict so a flip
    # will not treat them as band neighbors, and they must not enter the hash.
    strict_idx = scan_idx[strict[scan_idx]] if len(scan_idx) else scan_idx
    # No patch face landed outside the band, so the kept-face hash is unused.
    if len(strict_idx) == 0:
        return out
    query_rows = _ordered_rows(verts[faces[strict_idx]])
    if len(strict_idx) <= 32:
        # A few leaked faces only need the kept triangles that share a vertex.
        # Ordering every kept triangle made one leaked face cost most of a second.
        base_faces = np.asarray(base.faces, dtype=np.int64)
        kept_mask = np.asarray(kept, dtype=bool)
        missing = np.ones(len(query_rows), dtype=bool)
        for i, face_i in enumerate(strict_idx):
            seed = faces[int(face_i)]
            marked = np.zeros(int(base_faces.max()) + 1 if len(base_faces) else 1, dtype=bool)
            marked[seed] = True
            touch = np.nonzero(marked[base_faces].any(axis=1) & kept_mask)[0]
            if len(touch) == 0:
                continue
            local_rows = _ordered_rows(np.asarray(base.vertices)[base_faces[touch]])
            missing[i] = not bool(np.any(np.all(local_rows == query_rows[i], axis=1)))
        base_ordered = np.zeros((0, 9), dtype=np.float32)
        base_hash = None
    else:
        base_soup = np.asarray(base.vertices)[np.asarray(base.faces)[kept]]
        base_ordered = _ordered_rows(base_soup)
        base_hash = _hash_rows(base_ordered)
        hash_order = np.argsort(base_hash, kind="mergesort")
        base_hash = base_hash[hash_order]
        base_ordered = base_ordered[hash_order]
        missing = _hashed_missing(query_rows, base_hash, base_ordered)
    illegal = [int(strict_idx[i]) for i in np.nonzero(missing)[0]]
    if not illegal:
        return out
    faces = faces.copy()
    # A handful of patch faces only need neighbors among faces that touch them.
    touch = None
    if len(illegal) <= 32:
        seed = np.unique(faces[np.asarray(illegal, dtype=np.int64)])
        touch = np.nonzero(np.isin(faces, seed).any(axis=1))[0]
    index = _EdgeIndex(faces) if touch is None or len(touch) > 20000 else _SubsetEdgeIndex(faces, touch)
    deferred: list[int] = []
    guard = 0
    limit = max(16, len(illegal) * 8)
    while illegal and guard < limit:
        guard += 1
        idx = illegal.pop(0)
        if not strict[idx]:
            continue
        row = _ordered_rows(verts[faces[idx : idx + 1]])[0]
        if base_hash is None:
            if bool(np.any(np.all(base_ordered == row, axis=1))):
                continue
        elif not bool(_hashed_missing(row.reshape(1, 9), base_hash, base_ordered)[0]):
            continue
        flipped = False
        face = faces[idx]
        nbr = -1
        for a, b, c in (
            (int(face[0]), int(face[1]), int(face[2])),
            (int(face[1]), int(face[2]), int(face[0])),
            (int(face[2]), int(face[0]), int(face[1])),
        ):
            nbrs = [other for other in index.neighbors(a, b) if other != idx]
            if len(nbrs) != 1 or strict[nbrs[0]]:
                continue
            if candidates is not None and not bool(candidates[nbrs[0]]):
                continue
            other = faces[nbrs[0]]
            tips = [int(v) for v in other if int(v) not in (a, b)]
            if len(tips) != 1:
                continue
            tip = tips[0]
            if index.neighbors(c, tip):
                continue
            cand = np.array([[a, c, tip], [c, b, tip]], dtype=np.int64)
            if triangle_mask(verts, cand, sel, mode="outside_strict").any():
                continue
            nbr = nbrs[0]
            index.drop(idx, faces[idx])
            index.drop(nbr, faces[nbr])
            faces[idx] = (a, c, tip)
            faces[nbr] = (c, b, tip)
            index.add(idx, faces[idx])
            index.add(nbr, faces[nbr])
            for fi in (idx, nbr):
                fa, fb, fc = (int(v) for v in faces[fi])
                for u, v in ((fa, fb), (fb, fc), (fc, fa)):
                    others = [other for other in index.neighbors(u, v) if other not in (idx, nbr)]
                    if len(others) != 1:
                        continue
                    oa, ob, oc = (int(x) for x in faces[others[0]])
                    if (u, v) in {(oa, ob), (ob, oc), (oc, oa)}:
                        index.drop(fi, faces[fi])
                        faces[fi] = faces[fi][::-1]
                        index.add(fi, faces[fi])
                    break
            # Only the two flipped faces changed. Remasking the whole mesh after
            # each flip made a 1.31M smooth spend minutes in triangle_mask.
            pair = faces[[idx, nbr]]
            pair_strict = triangle_mask(verts, pair, sel, mode="outside_strict")
            strict[idx] = bool(pair_strict[0])
            strict[nbr] = bool(pair_strict[1])
            flipped = True
            break
        if not flipped:
            deferred.append(idx)
            continue
        # A face that could not flip earlier can flip after its neighbor changes.
        retry = []
        seen = set()
        for fi in deferred + [idx, nbr] + illegal:
            if fi in seen or not strict[fi]:
                continue
            seen.add(fi)
            retry.append(int(fi))
        deferred = []
        illegal = []
        if retry:
            retry_rows = _ordered_rows(verts[faces[retry]])
            if base_hash is None:
                missing = np.array(
                    [not bool(np.any(np.all(base_ordered == row, axis=1))) for row in retry_rows],
                    dtype=bool,
                )
            else:
                missing = _hashed_missing(retry_rows, base_hash, base_ordered)
            illegal = [fi for fi, miss in zip(retry, missing) if bool(miss)]
    return trimesh.Trimesh(vertices=verts, faces=faces, process=False)


def run_local_kernel(
    mesh: trimesh.Trimesh,
    sel: SelectionSpec,
    edit_piece: Callable,
) -> trimesh.Trimesh:
    """Edit the clipped local solid, then put the original outside faces back."""
    base = _weld_if_needed(mesh)
    if sel is None or sel.is_empty():
        raise ValueError("local kernel edit needs a selection")
    solid, kept = build_local_solid(base, sel)
    # The local solid is already welded and oriented. Repair merges it again
    # and was about 0.3 s of a 1.31M-face fillet.
    repair = not (bool(solid.is_watertight) and _winding_ok(solid.faces) and float(solid.volume) > 0.0)
    if not kept.any():
        solid_m = to_manifold(solid, repair=repair)
        edited = edit_piece(solid_m, None)
        return weld_mesh(from_manifold(edited))
    mn, mx = selection_clip_box(base, sel)
    box = _box_solid(mn, mx)
    solid_m = to_manifold(solid, repair=repair)
    piece = solid_m ^ box
    if piece.is_empty():
        raise RuntimeError("selection clip produced an empty solid")
    edited = edit_piece(piece, box)
    kernel = _weld_if_needed(from_manifold((solid_m - box) + edited))
    return stitch_local_result(base, kernel, kept, sel)
