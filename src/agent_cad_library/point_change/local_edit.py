"""Run a manifold kernel on the selected patch and copy untouched faces back."""

from __future__ import annotations

from collections import Counter, defaultdict

from agent_cad_library.point_change.unchanged import soup_keys
from collections.abc import Callable

import numpy as np
import trimesh

from agent_cad_library.point_change.manifold_util import from_manifold, to_manifold
from agent_cad_library.point_change.mesh_geom import (
    boundary_loops,
    is_watertight_welded,
    weld_mesh,
)
from agent_cad_library.point_change.ops.kernel_region import _box_solid, selection_clip_box
from agent_cad_library.point_change.selection import SelectionSpec, triangle_mask
from agent_cad_library.point_change.seam_restore import (
    _Patch,
    _chain_on_segment,
    _open_edges,
    _snap_close_vertices,
)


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


def build_local_solid(mesh: trimesh.Trimesh, sel: SelectionSpec) -> tuple[trimesh.Trimesh, np.ndarray]:
    """Close the editable patch so manifold can edit it without the untouched faces."""
    kept = triangle_mask(mesh.vertices, mesh.faces, sel, mode="outside_strict")
    if not kept.any():
        return weld_mesh(mesh), kept
    local = trimesh.Trimesh(
        vertices=np.asarray(mesh.vertices, dtype=np.float64).copy(),
        faces=np.asarray(mesh.faces, dtype=np.int64)[~kept],
        process=False,
    )
    loops = boundary_loops(local)
    if not loops:
        raise RuntimeError("editable patch has no boundary to close")
    direction = _inward_direction(mesh, local)
    mn, mx = selection_clip_box(mesh, sel)
    margin = float(np.linalg.norm(mx - mn) + 2.0)
    verts = np.asarray(local.vertices, dtype=np.float64)
    faces = [tuple(map(int, face)) for face in np.asarray(local.faces, dtype=np.int64)]
    undirected: Counter[tuple[int, int]] = Counter()
    directed: list[tuple[int, int]] = []
    for a, b, c in faces:
        for i, j in ((a, b), (b, c), (c, a)):
            undirected[tuple(sorted((i, j)))] += 1
            directed.append((i, j))
    bound = [(i, j) for i, j in directed if undirected[tuple(sorted((i, j)))] == 1]
    far: dict[int, int] = {}
    for loop in loops:
        for vid in loop:
            if vid not in far:
                far[vid] = len(verts)
                verts = np.vstack([verts, verts[vid] + direction * margin])
    walls: list[tuple[int, int, int]] = []
    for i, j in bound:
        walls.append((j, i, far[i]))
        walls.append((j, far[i], far[j]))
    caps: list[tuple[int, int, int]] = []
    for loop in loops:
        cid = len(verts)
        verts = np.vstack([verts, verts[[far[v] for v in loop]].mean(axis=0)])
        loopset = set(loop)
        for i, j in bound:
            if i in loopset and j in loopset:
                caps.append((far[i], far[j], cid))
    solid = trimesh.Trimesh(vertices=verts, faces=np.asarray(faces + walls + caps), process=False)
    solid = _orient_faces(solid)
    if float(solid.volume) < 0.0:
        solid.faces = np.asarray(solid.faces)[:, ::-1]
    return solid, kept


def stitch_local_result(
    mesh: trimesh.Trimesh,
    kernel: trimesh.Trimesh,
    kept: np.ndarray,
    sel: SelectionSpec,
) -> trimesh.Trimesh:
    """Copy strict-outside faces by index and attach the edited patch at the original seam."""
    kept_mesh = trimesh.Trimesh(
        vertices=np.asarray(mesh.vertices, dtype=np.float64),
        faces=np.asarray(mesh.faces, dtype=np.int64)[kept],
        process=False,
    )
    patch = _Patch(kernel.vertices, kernel.faces)
    seam = _open_edges(kept_mesh.faces)
    base_v = np.asarray(mesh.vertices, dtype=np.float64)
    mapped: list[tuple[int, int]] = []
    ends: list[tuple[int, int]] = []
    for a, b in seam:
        ia = patch.insert_point(base_v[int(a)])
        ib = patch.insert_point(base_v[int(b)])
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
    centroids = np.array([patch.v[list(face)].mean(axis=0) for face in patch.f], dtype=np.float64)
    inside = _seed_centroids(centroids, sel)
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
    if not inside.any():
        raise RuntimeError("edited patch has no face inside the selection")
    edge_faces: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, face in enumerate(patch.f):
        for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            edge_faces[tuple(sorted((a, b)))].append(idx)
    seamset = {tuple(sorted(edge)) for edge in mapped}
    keep = np.zeros(len(patch.f), dtype=bool)
    stack = [int(i) for i in np.nonzero(inside)[0]]
    for idx in stack:
        keep[idx] = True
    while stack:
        idx = stack.pop()
        face = patch.f[idx]
        for a, b in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0])):
            key = tuple(sorted((a, b)))
            if key in seamset:
                continue
            for other in edge_faces[key]:
                if not keep[other]:
                    keep[other] = True
                    stack.append(other)
    remain = [face for face, flag in zip(patch.f, keep) if flag]
    faces_out = [tuple(map(int, face)) for face in np.asarray(mesh.faces, dtype=np.int64)[kept]]
    offset = len(base_v)
    faces_out.extend((a + offset, b + offset, c + offset) for a, b, c in remain)
    combined = trimesh.Trimesh(
        vertices=np.vstack([base_v, patch.v]),
        faces=np.asarray(faces_out, dtype=np.int64),
        process=False,
    )
    combined = _snap_close_vertices(combined)
    combined = weld_mesh(combined)
    if not combined.is_winding_consistent:
        combined = _orient_faces(combined)
    if float(combined.volume) < 0.0:
        combined.faces = np.asarray(combined.faces)[:, ::-1]
    combined = weld_mesh(combined)
    if not _watertight_faces(combined.faces):
        raise RuntimeError("local kernel stitch left an open seam")
    combined = _pull_slivers_into_band(mesh, combined, kept, sel)
    if not combined.is_winding_consistent:
        combined = _orient_faces(combined)
    if not _watertight_faces(combined.faces):
        raise RuntimeError("local kernel stitch left an open seam")
    return combined


def _watertight_faces(faces: np.ndarray) -> bool:
    faces = np.asarray(faces, dtype=np.int64)
    if len(faces) == 0:
        return False
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]], axis=0)
    _uniq, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
    return bool(np.all(counts == 2))


def _orient_faces(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Make adjacent faces wind opposite ways, starting from face 0."""
    faces = np.asarray(mesh.faces, dtype=np.int64).copy()
    edge_faces: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, (a, b, c) in enumerate(faces):
        for u, v in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a))):
            edge_faces[tuple(sorted((u, v)))].append(idx)
    seen = np.zeros(len(faces), dtype=bool)
    for start in range(len(faces)):
        if seen[start]:
            continue
        seen[start] = True
        stack = [start]
        while stack:
            idx = stack.pop()
            a, b, c = (int(v) for v in faces[idx])
            for u, v in ((a, b), (b, c), (c, a)):
                for other in edge_faces[tuple(sorted((u, v)))]:
                    if other == idx or seen[other]:
                        continue
                    oa, ob, oc = (int(x) for x in faces[other])
                    directed = {(oa, ob), (ob, oc), (oc, oa)}
                    if (u, v) in directed:
                        faces[other] = faces[other][::-1]
                    seen[other] = True
                    stack.append(other)
    mesh.faces = faces
    return mesh


def _pull_slivers_into_band(
    base: trimesh.Trimesh,
    out: trimesh.Trimesh,
    kept: np.ndarray,
    sel: SelectionSpec,
) -> trimesh.Trimesh:
    """Flip a band edge when a remesh child landed strictly outside the band.

    The child is not an original outside triangle, so the unchanged proof rejects
    it. The neighbor across the band still hits the band, and one edge flip puts
    both triangles back on the editable side without moving a kept vertex.
    """
    base_keys = set(soup_keys(np.asarray(base.vertices)[np.asarray(base.faces)[kept]]))
    faces = np.asarray(out.faces, dtype=np.int64).copy()
    verts = np.asarray(out.vertices, dtype=np.float64)
    strict = triangle_mask(verts, faces, sel, mode="outside_strict")
    strict_idx = np.nonzero(strict)[0]
    keys = soup_keys(verts[faces[strict_idx]]) if len(strict_idx) else []
    illegal = [int(strict_idx[i]) for i, key in enumerate(keys) if key not in base_keys]
    if not illegal:
        return out
    edge_faces: dict[tuple[int, int], list[int]] = defaultdict(list)
    for idx, face in enumerate(faces):
        for a, b in ((int(face[0]), int(face[1])), (int(face[1]), int(face[2])), (int(face[2]), int(face[0]))):
            edge_faces[tuple(sorted((a, b)))].append(idx)
    for _ in range(max(8, len(illegal) * 4)):
        if not illegal:
            break
        flipped = False
        idx = illegal[0]
        face = faces[idx]
        for a, b, c in (
            (int(face[0]), int(face[1]), int(face[2])),
            (int(face[1]), int(face[2]), int(face[0])),
            (int(face[2]), int(face[0]), int(face[1])),
        ):
            nbrs = [other for other in edge_faces[tuple(sorted((a, b)))] if other != idx]
            if len(nbrs) != 1 or strict[nbrs[0]]:
                continue
            other = faces[nbrs[0]]
            tips = [int(v) for v in other if int(v) not in (a, b)]
            if len(tips) != 1:
                continue
            tip = tips[0]
            if tuple(sorted((c, tip))) in edge_faces:
                continue
            cand = np.array([[a, c, tip], [c, b, tip]], dtype=np.int64)
            if triangle_mask(verts, cand, sel, mode="outside_strict").any():
                continue
            for u, v in ((a, b), (b, c), (c, a)):
                edge_faces[tuple(sorted((u, v)))].remove(idx)
            for u, v in ((int(other[0]), int(other[1])), (int(other[1]), int(other[2])), (int(other[2]), int(other[0]))):
                edge_faces[tuple(sorted((u, v)))].remove(nbrs[0])
            faces[idx] = (a, c, tip)
            faces[nbrs[0]] = (c, b, tip)
            for fi in (idx, nbrs[0]):
                fa, fb, fc = (int(v) for v in faces[fi])
                for u, v in ((fa, fb), (fb, fc), (fc, fa)):
                    edge_faces[tuple(sorted((u, v)))].append(fi)
            flipped = True
            break
        if not flipped:
            illegal.pop(0)
            continue
        strict = triangle_mask(verts, faces, sel, mode="outside_strict")
        strict_idx = np.nonzero(strict)[0]
        keys = soup_keys(verts[faces[strict_idx]]) if len(strict_idx) else []
        illegal = [int(strict_idx[i]) for i, key in enumerate(keys) if key not in base_keys]
    return weld_mesh(trimesh.Trimesh(vertices=verts, faces=faces, process=False))


def run_local_kernel(
    mesh: trimesh.Trimesh,
    sel: SelectionSpec,
    edit_piece: Callable,
) -> trimesh.Trimesh:
    """Edit the clipped local solid, then put the original outside faces back."""
    base = weld_mesh(mesh)
    if sel is None or sel.is_empty():
        raise ValueError("local kernel edit needs a selection")
    solid, kept = build_local_solid(base, sel)
    if not kept.any():
        solid_m = to_manifold(solid, repair=True)
        edited = edit_piece(solid_m, None)
        return weld_mesh(from_manifold(edited))
    mn, mx = selection_clip_box(base, sel)
    box = _box_solid(mn, mx)
    solid_m = to_manifold(solid, repair=True)
    piece = solid_m ^ box
    if piece.is_empty():
        raise RuntimeError("selection clip produced an empty solid")
    edited = edit_piece(piece, box)
    kernel = weld_mesh(from_manifold((solid_m - box) + edited))
    return stitch_local_result(base, kernel, kept, sel)
