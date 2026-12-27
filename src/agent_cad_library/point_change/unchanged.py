"""Two-way unchanged-region proof using real triangle geometry."""

from __future__ import annotations

from typing import Any

import numpy as np

from agent_cad_library.point_change.mesh_geom import triangle_soup
from agent_cad_library.point_change.selection import SelectionSpec, triangle_mask


def _all_vertices_inside(vertices: np.ndarray, faces: np.ndarray, sel: SelectionSpec) -> np.ndarray:
    """Rigid regions keep only triangles whose every vertex lies in the selector."""
    from agent_cad_library.point_change.selection import vertex_inside_mask

    inside = vertex_inside_mask(vertices, sel, band=0.0)
    return inside[faces].all(axis=1)


def _tri_key(tri: np.ndarray) -> bytes:
    t = np.asarray(tri, dtype=np.float32)
    order = np.lexsort((t[:, 2], t[:, 1], t[:, 0]))
    return t[order].tobytes()


def soup_keys(soup: np.ndarray) -> list[bytes]:
    """Bit-identical triangle keys. Same order as `_tri_key`, built in one pass."""
    tris = np.asarray(soup, dtype=np.float32)
    if tris.size == 0:
        return []
    order = np.lexsort((tris[:, :, 2], tris[:, :, 1], tris[:, :, 0]), axis=1)
    ordered = np.take_along_axis(tris, order[:, :, None], axis=1)
    flat = np.ascontiguousarray(ordered.reshape(len(ordered), 9))
    return [flat[i].tobytes() for i in range(len(flat))]


def _keys_from_soup(soup: np.ndarray) -> list[bytes]:
    return soup_keys(soup)


def _ordered_key_rows(soup: np.ndarray) -> np.ndarray:
    tris = np.asarray(soup, dtype=np.float32)
    if len(tris) == 0:
        return np.zeros((0, 9), dtype=np.float32)
    order = np.lexsort((tris[:, :, 2], tris[:, :, 1], tris[:, :, 0]), axis=1)
    ordered = np.take_along_axis(tris, order[:, :, None], axis=1)
    return np.ascontiguousarray(ordered.reshape(len(ordered), 9))


def _rows_missing(query: np.ndarray, base: np.ndarray) -> np.ndarray:
    """True where a query triangle row is absent from base. Both sides are ordered float32 rows."""
    if len(query) == 0:
        return np.zeros(0, dtype=bool)
    if len(base) == 0:
        return np.ones(len(query), dtype=bool)

    def _keys(rows: np.ndarray) -> np.ndarray:
        bits = np.ascontiguousarray(rows, dtype=np.float32).view(np.uint32)
        hashed = np.zeros(len(rows), dtype=np.uint64)
        for col in range(bits.shape[1]):
            hashed = hashed * np.uint64(16777619) ^ bits[:, col].astype(np.uint64)
        return hashed

    base_hash = _keys(base)
    order = np.argsort(base_hash, kind="mergesort")
    base_hash = base_hash[order]
    base_ordered = base[order]
    query_hash = _keys(query)
    left = np.searchsorted(base_hash, query_hash, side="left")
    right = np.searchsorted(base_hash, query_hash, side="right")
    missing = left >= right
    hit = np.nonzero(~missing)[0]
    if len(hit) == 0:
        return missing
    first = np.minimum(left[hit], len(base_ordered) - 1)
    same = np.all(base_ordered[first] == query[hit], axis=1)
    missing[hit[same]] = False
    collide = hit[(~same) & ((right[hit] - left[hit]) > 1)]
    for i in collide:
        if np.any(np.all(base_ordered[left[i] : right[i]] == query[i], axis=1)):
            missing[i] = False
    return missing


def _strict_mask_from_soup(soup: np.ndarray, sel: SelectionSpec) -> np.ndarray:
    """Strict-outside mask from triangle vertices. Empty selection means the whole mesh is selected."""
    n = len(soup)
    if n == 0:
        return np.zeros(0, dtype=bool)
    verts = soup.reshape(-1, 3)
    faces = np.arange(n * 3, dtype=np.int64).reshape(n, 3)
    return triangle_mask(verts, faces, sel, mode="outside_strict")


def prove_unchanged_region(
    before: Any,
    after: Any,
    sel: SelectionSpec,
    *,
    rigid_regions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Two-way proof: strict-outside triangles are bit-identical, or match a declared rigid transform."""
    soup_b = before if isinstance(before, np.ndarray) and before.ndim == 3 else triangle_soup(before)
    soup_a = after if isinstance(after, np.ndarray) and after.ndim == 3 else triangle_soup(after)
    soup_b = np.asarray(soup_b, dtype=np.float32)
    soup_a = np.asarray(soup_a, dtype=np.float32)

    rigid_regions = rigid_regions or []
    rigid_reports = []
    rigid_before = np.zeros(len(soup_b), dtype=bool)
    for reg in rigid_regions:
        rsel = SelectionSpec.from_dict(reg.get("selection"))
        transform = np.asarray(reg["transform_4x4"], dtype=np.float64)
        report = prove_rigid_region(soup_b, soup_a, rsel, transform)
        rigid_reports.append(report)
        verts = soup_b.reshape(-1, 3)
        faces = np.arange(len(soup_b) * 3, dtype=np.int64).reshape(len(soup_b), 3)
        rigid_before |= _all_vertices_inside(verts, faces, rsel)

    strict_b = _strict_mask_from_soup(soup_b, sel) & ~rigid_before
    # After mesh: a triangle is strict-outside when its vertices are outside the same selector.
    strict_a = _strict_mask_from_soup(soup_a, sel)

    checked = int(strict_b.sum())
    after_checked = int(strict_a.sum())
    if checked == 0 and after_checked == 0 and not rigid_reports:
        return {
            "passed": False,
            "triangles_checked": 0,
            "triangles_checked_after": 0,
            "reason": "no triangles outside the selection and band",
            "method": "two_way_byte_identity",
            "transition_band_mm": sel.transition_band_mm,
            "rigid_regions": rigid_reports,
        }

    after_rows = _ordered_key_rows(soup_a)
    before_rows = _ordered_key_rows(soup_b)
    rigid_rows = []
    for reg in rigid_regions:
        t = np.asarray(reg["transform_4x4"], dtype=np.float64)
        rsel = SelectionSpec.from_dict(reg.get("selection"))
        verts = soup_b.reshape(-1, 3)
        faces = np.arange(len(soup_b) * 3, dtype=np.int64).reshape(len(soup_b), 3)
        inside = _all_vertices_inside(verts, faces, rsel)
        if inside.any():
            moved = np.asarray(soup_b[inside], dtype=np.float64)
            hom = np.concatenate([moved, np.ones((*moved.shape[:2], 1))], axis=2)
            rigid_rows.append(_ordered_key_rows((t @ hom.reshape(-1, 4).T).T[:, :3].reshape(-1, 3, 3)))
    missing_forward = int(_rows_missing(before_rows[strict_b], after_rows).sum()) if strict_b.any() else 0
    extra_mask = _rows_missing(after_rows[strict_a], before_rows) if strict_a.any() else np.zeros(0, dtype=bool)
    if rigid_rows and len(extra_mask):
        extra_mask &= _rows_missing(after_rows[strict_a], np.vstack(rigid_rows))
    extra_reverse = int(extra_mask.sum()) if len(extra_mask) else 0

    rigid_ok = all(r.get("passed") for r in rigid_reports) if rigid_reports else True
    # If the selection covers the whole mesh, the rigid reports are the proof and must check triangles.
    if checked == 0 and rigid_reports:
        rigid_checked = sum(int(r.get("triangles_checked", 0)) for r in rigid_reports)
        passed = rigid_ok and rigid_checked > 0
        return {
            "passed": passed,
            "triangles_checked": rigid_checked,
            "triangles_checked_after": after_checked,
            "triangles_missing_forward": missing_forward,
            "triangles_extra_reverse": extra_reverse,
            "max_vertex_deviation_mm": max((r.get("max_vertex_deviation_mm", 0.0) for r in rigid_reports), default=0.0),
            "method": "rigid_transform",
            "transition_band_mm": sel.transition_band_mm,
            "rigid_regions": rigid_reports,
        }

    passed = missing_forward == 0 and extra_reverse == 0 and checked > 0 and rigid_ok
    return {
        "passed": passed,
        "triangles_checked": checked,
        "triangles_checked_after": after_checked,
        "triangles_missing_forward": int(missing_forward),
        "triangles_extra_reverse": int(extra_reverse),
        "max_vertex_deviation_mm": 0.0 if missing_forward == 0 else None,
        "method": "two_way_byte_identity",
        "transition_band_mm": sel.transition_band_mm,
        "rigid_regions": rigid_reports,
    }


def prove_rigid_region(
    soup_before: np.ndarray,
    soup_after: np.ndarray,
    sel: SelectionSpec,
    transform_4x4: np.ndarray,
    *,
    atol_mm: float = 1e-5,
) -> dict[str, Any]:
    """Every selected before-triangle must appear after the declared transform, within float32 rounding."""
    verts = soup_before.reshape(-1, 3)
    faces = np.arange(len(soup_before) * 3, dtype=np.int64).reshape(len(soup_before), 3)
    inside = _all_vertices_inside(verts, faces, sel)
    idx = np.where(inside)[0]
    if len(idx) == 0:
        return {
            "passed": False,
            "triangles_checked": 0,
            "reason": "empty rigid selection",
            "max_vertex_deviation_mm": None,
        }
    t = np.asarray(transform_4x4, dtype=np.float64)
    after_keys = {}
    for tri in np.asarray(soup_after, dtype=np.float32):
        after_keys.setdefault(_tri_key(tri), []).append(tri)

    max_dev = 0.0
    missing = 0
    nearest_dev = None
    for fi in idx:
        tri = np.asarray(soup_before[fi], dtype=np.float64)
        hom = np.c_[tri, np.ones(3)]
        moved = (t @ hom.T).T[:, :3].astype(np.float32)
        key = _tri_key(moved)
        if key in after_keys:
            continue
        missing += 1
        if nearest_dev is None:
            from scipy.spatial import cKDTree

            after_cent = np.asarray(soup_after, dtype=np.float64).mean(axis=1)
            nearest_dev = cKDTree(after_cent) if len(after_cent) else None
        if nearest_dev is None:
            max_dev = max(max_dev, 1e9)
            continue
        _d, j = nearest_dev.query(moved.mean(axis=0))
        cand = np.asarray(soup_after[int(j)], dtype=np.float64)
        a = moved[np.lexsort((moved[:, 2], moved[:, 1], moved[:, 0]))]
        b = cand[np.lexsort((cand[:, 2], cand[:, 1], cand[:, 0]))]
        max_dev = max(max_dev, float(np.max(np.linalg.norm(a - b, axis=1))))
    # Exact byte matches count as deviation 0. Missing triangles use measured deviation.
    if missing == 0:
        max_dev = 0.0
    passed = missing == 0 or max_dev <= atol_mm
    # Prefer exact identity: if any triangle is missing as bytes, require deviation within atol.
    if missing:
        passed = max_dev <= atol_mm
    return {
        "passed": bool(passed and len(idx) > 0),
        "triangles_checked": int(len(idx)),
        "triangles_missing_bytes": int(missing),
        "max_vertex_deviation_mm": float(max_dev),
        "target_max_mm": atol_mm,
    }


# Compatibility names used by older tests; both call the two-way proof.
def prove_unchanged_strict(verts_before, faces_before, verts_after, faces_after, sel, **_kwargs):
    before = np.asarray(verts_before, dtype=np.float32)[np.asarray(faces_before)]
    after = np.asarray(verts_after, dtype=np.float32)[np.asarray(faces_after)]
    return prove_unchanged_region(before, after, sel)


def prove_unchanged_byte_identity(verts_before, faces_before, verts_after, faces_after, sel):
    return prove_unchanged_strict(verts_before, faces_before, verts_after, faces_after, sel)
