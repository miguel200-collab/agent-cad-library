"""Selection specs for localized mesh edits."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Literal

import numpy as np


class PartCardSelectionError(ValueError):
    """part + card_hash present but part cards are not implemented yet."""


@dataclass(frozen=True)
class SelectionSpec:
    """Where an edit applies. Unselected geometry must stay unchanged (see checks)."""

    face_ids: tuple[int, ...] = ()
    axis_aligned_box: tuple[tuple[float, float, float], tuple[float, float, float]] | None = None
    oriented_box: dict[str, Any] | None = None
    plane: dict[str, Any] | None = None
    z_range: tuple[float, float] | None = None
    transition_band_mm: float = 0.5
    part_name: str | None = None
    part_card_hash: str | None = None
    face_triangles: tuple[tuple[tuple[float, float, float], ...], ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> SelectionSpec:
        if not data:
            return cls()
        box = data.get("axis_aligned_box")
        aab = None
        if box is not None:
            mn = tuple(float(x) for x in box["min"])
            mx = tuple(float(x) for x in box["max"])
            aab = (mn, mx)
        zr = data.get("z_range")
        z_range = None
        if zr is not None:
            z_range = (float(zr["z_min"]), float(zr["z_max"]))
        face_ids = tuple(int(i) for i in data.get("face_ids", ()))
        part = data.get("part")
        card_hash = data.get("card_hash")
        return cls(
            face_ids=face_ids,
            axis_aligned_box=aab,
            oriented_box=data.get("oriented_box"),
            plane=data.get("plane"),
            z_range=z_range,
            transition_band_mm=float(data.get("transition_band_mm", 0.5)),
            part_name=str(part) if part is not None else None,
            part_card_hash=str(card_hash) if card_hash is not None else None,
        )

    def resolve_face_ids(self, mesh) -> SelectionSpec:
        """Freeze selected triangles so later remeshes still know the edited region."""
        if not self.face_ids or self.face_triangles:
            return self
        faces = np.asarray(mesh.faces, dtype=np.int64)
        verts = np.asarray(mesh.vertices, dtype=np.float64)
        tris = []
        for idx in self.face_ids:
            if 0 <= int(idx) < len(faces):
                tri = verts[faces[int(idx)]]
                tris.append(tuple(tuple(float(c) for c in pt) for pt in tri))
        return replace(self, face_triangles=tuple(tris))

    def ensure_resolved(self) -> SelectionSpec:
        if self.part_name and not self.face_ids:
            raise PartCardSelectionError(
                f"Selection references part '{self.part_name}' "
                f"(card_hash={self.part_card_hash or 'missing'}) but part cards are not "
                "implemented yet. Use face_ids or a geometric selector for schema v1, or "
                "resolve part to face_ids before apply."
            )
        return self

    def is_empty(self) -> bool:
        return not (
            self.face_ids
            or self.axis_aligned_box is not None
            or self.oriented_box is not None
            or self.plane is not None
            or self.z_range is not None
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"transition_band_mm": self.transition_band_mm}
        if self.face_ids:
            out["face_ids"] = list(self.face_ids)
        if self.axis_aligned_box is not None:
            mn, mx = self.axis_aligned_box
            out["axis_aligned_box"] = {"min": list(mn), "max": list(mx)}
        if self.oriented_box is not None:
            out["oriented_box"] = self.oriented_box
        if self.plane is not None:
            out["plane"] = self.plane
        if self.z_range is not None:
            out["z_range"] = {"z_min": self.z_range[0], "z_max": self.z_range[1]}
        if self.part_name is not None:
            out["part"] = self.part_name
        if self.part_card_hash is not None:
            out["card_hash"] = self.part_card_hash
        return out


def _oriented_axes(box: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    center = np.asarray(box.get("center", [0.0, 0.0, 0.0]), dtype=np.float64)
    half = np.asarray(box.get("half_extents", box.get("extents", [1.0, 1.0, 1.0])), dtype=np.float64)
    if "axes" in box:
        axes = np.asarray(box["axes"], dtype=np.float64)
    else:
        axes = np.eye(3, dtype=np.float64)
    if axes.shape != (3, 3):
        raise ValueError("oriented_box.axes must be a 3x3 matrix")
    return center, axes, half


def vertex_inside_mask(vertices: np.ndarray, sel: SelectionSpec, *, band: float = 0.0) -> np.ndarray:
    """True when a vertex lies inside the selection expanded by band."""
    v = np.asarray(vertices, dtype=np.float64)
    if sel.is_empty():
        return np.ones(len(v), dtype=bool)
    inside = np.zeros(len(v), dtype=bool)
    if sel.z_range is not None:
        z0, z1 = sel.z_range
        if z0 > z1:
            z0, z1 = z1, z0
        inside |= (v[:, 2] >= z0 - band) & (v[:, 2] <= z1 + band)
    if sel.axis_aligned_box is not None:
        mn, mx = sel.axis_aligned_box
        mn_a = np.asarray(mn, dtype=np.float64) - band
        mx_a = np.asarray(mx, dtype=np.float64) + band
        inside |= np.all(v >= mn_a, axis=1) & np.all(v <= mx_a, axis=1)
    if sel.oriented_box is not None:
        center, axes, half = _oriented_axes(sel.oriented_box)
        local = (v - center) @ axes.T
        inside |= np.all(np.abs(local) <= (half + band), axis=1)
    if sel.plane is not None:
        n = np.asarray(sel.plane["normal"], dtype=np.float64)
        n = n / max(float(np.linalg.norm(n)), 1e-12)
        d = float(sel.plane.get("offset", 0.0))
        side = sel.plane.get("side", "positive")
        signed = v @ n - d
        if side == "negative":
            inside |= signed <= band
        else:
            inside |= signed >= -band
    return inside


def triangle_mask(
    vertices: np.ndarray,
    faces: np.ndarray,
    sel: SelectionSpec,
    *,
    mode: Literal["inside", "outside", "outside_strict"] = "inside",
) -> np.ndarray:
    """Boolean mask over faces using real triangle geometry, not centroids."""
    v = np.asarray(vertices, dtype=np.float64)
    f = np.asarray(faces, dtype=np.int64)
    n = len(f)
    inside = np.zeros(n, dtype=bool)
    # Strict-outside with no face ids only needs the banded overlap. The
    # unbanded hit test is unused on that path.
    need_inside = mode != "outside_strict" or bool(sel.face_ids)

    if need_inside and sel.face_triangles:
        keys = {_triangle_key(tri) for tri in np.asarray(sel.face_triangles, dtype=np.float64)}
        inside |= np.array([_triangle_key(tri) in keys for tri in v[f]], dtype=bool)
    elif need_inside and sel.face_ids:
        fid_set = {int(i) for i in sel.face_ids}
        inside |= np.array([i in fid_set for i in range(n)], dtype=bool)

    if need_inside and sel.is_empty() and not sel.face_ids:
        inside[:] = True
    elif need_inside and not sel.is_empty():
        inside |= _triangles_hit_selection(v, f, sel, band=0.0)

    if mode == "inside":
        return inside
    if mode == "outside":
        return ~inside

    if sel.is_empty() and not sel.face_ids:
        return np.zeros(n, dtype=bool)
    band = float(sel.transition_band_mm)
    # A triangle that hits the unbanded selection also hits the band, so the
    # strict-outside test is one banded overlap check when no face ids are set.
    if sel.face_ids:
        strict = ~(inside | _triangles_hit_selection(v, f, sel, band=band))
    else:
        strict = ~_triangles_hit_selection(v, f, sel, band=band)
    if sel.face_ids:
        selected_verts = np.zeros(len(v), dtype=bool)
        if inside.any():
            selected_verts[f[inside].ravel()] = True
        strict &= ~selected_verts[f].any(axis=1)
    return strict


def _closest_point_on_triangle(point: np.ndarray, tri: np.ndarray) -> np.ndarray:
    a, b, c = tri
    ab, ac, ap = b - a, c - a, point - a
    d1, d2 = float(ab @ ap), float(ac @ ap)
    if d1 <= 0.0 and d2 <= 0.0:
        return a
    bp = point - b
    d3, d4 = float(ab @ bp), float(ac @ bp)
    if d3 >= 0.0 and d4 <= d3:
        return b
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / (d1 - d3)
        return a + v * ab
    cp = point - c
    d5, d6 = float(ab @ cp), float(ac @ cp)
    if d6 >= 0.0 and d5 <= d6:
        return c
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / (d2 - d6)
        return a + w * ac
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        return b + w * (c - b)
    denom = 1.0 / (va + vb + vc)
    v, w = vb * denom, vc * denom
    return a + ab * v + ac * w


def _segment_segment_distance(p1, q1, p2, q2) -> float:
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    a, e, f = float(d1 @ d1), float(d2 @ d2), float(d2 @ r)
    if a <= 1e-18 and e <= 1e-18:
        return float(np.linalg.norm(p1 - p2))
    if a <= 1e-18:
        s, t = 0.0, min(1.0, max(0.0, f / e))
    else:
        c = float(d1 @ r)
        if e <= 1e-18:
            t, s = 0.0, min(1.0, max(0.0, -c / a))
        else:
            b = float(d1 @ d2)
            denom = a * e - b * b
            s = min(1.0, max(0.0, (b * f - c * e) / denom)) if denom > 1e-18 else 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t, s = 0.0, min(1.0, max(0.0, -c / a))
            elif t > 1.0:
                t, s = 1.0, min(1.0, max(0.0, (b - c) / a))
    return float(np.linalg.norm((p1 + d1 * s) - (p2 + d2 * t)))


def _triangle_triangle_distance(a: np.ndarray, b: np.ndarray) -> float:
    best = min(
        float(np.linalg.norm(_closest_point_on_triangle(p, b) - p)) for p in a
    )
    best = min(best, min(float(np.linalg.norm(_closest_point_on_triangle(p, a) - p)) for p in b))
    for i in range(3):
        for j in range(3):
            best = min(best, _segment_segment_distance(a[i], a[(i + 1) % 3], b[j], b[(j + 1) % 3]))
    return best


def _triangle_key(tri: np.ndarray) -> tuple:
    pts = np.round(np.asarray(tri, dtype=np.float64), 6)
    order = np.lexsort((pts[:, 2], pts[:, 1], pts[:, 0]))
    return tuple(map(tuple, pts[order]))


def _faces_near_face_ids(
    vertices: np.ndarray,
    faces: np.ndarray,
    face_ids: tuple[int, ...],
    band: float,
    selected_tris=None,
) -> np.ndarray:
    """Faces whose triangles lie within band of any selected triangle."""
    hit = np.zeros(len(faces), dtype=bool)
    tri = vertices[faces]
    if selected_tris is not None and len(selected_tris):
        selected = np.asarray(selected_tris, dtype=np.float64)
    else:
        ids = [int(i) for i in face_ids if 0 <= int(i) < len(faces)]
        if not ids or band <= 0.0:
            return hit
        selected = tri[ids]
    if band <= 0.0 or len(selected) == 0:
        return hit
    sel_min = selected.min(axis=1) - band
    sel_max = selected.max(axis=1) + band
    face_min = tri.min(axis=1)
    face_max = tri.max(axis=1)
    for i in range(len(faces)):
        if hit[i]:
            continue
        overlap = np.all(face_max[i] >= sel_min, axis=1) & np.all(face_min[i] <= sel_max, axis=1)
        if not overlap.any():
            continue
        for cand in selected[overlap]:
            if _triangle_triangle_distance(tri[i], cand) <= band + 1e-9:
                hit[i] = True
                break
    return hit


def _triangles_hit_selection(
    vertices: np.ndarray, faces: np.ndarray, sel: SelectionSpec, *, band: float
) -> np.ndarray:
    tri = vertices[faces]
    hit = np.zeros(len(faces), dtype=bool)
    if band > 0.0 and (sel.face_triangles or sel.face_ids):
        hit |= _faces_near_face_ids(
            vertices, faces, sel.face_ids, band, selected_tris=sel.face_triangles or None
        )
    if sel.z_range is not None:
        z0, z1 = sel.z_range
        if z0 > z1:
            z0, z1 = z1, z0
        hit |= (tri[:, :, 2].max(axis=1) >= z0 - band) & (tri[:, :, 2].min(axis=1) <= z1 + band)
    if sel.axis_aligned_box is not None:
        mn = np.asarray(sel.axis_aligned_box[0], dtype=np.float64) - band
        mx = np.asarray(sel.axis_aligned_box[1], dtype=np.float64) + band
        hit |= np.all(tri.max(axis=1) >= mn, axis=1) & np.all(tri.min(axis=1) <= mx, axis=1)
    if sel.oriented_box is not None:
        center, axes, half = _oriented_axes(sel.oriented_box)
        local = (tri - center) @ axes.T
        hit |= np.all(local.max(axis=1) >= -(half + band), axis=1) & np.all(
            local.min(axis=1) <= (half + band), axis=1
        )
    if sel.plane is not None:
        nrm = np.asarray(sel.plane["normal"], dtype=np.float64)
        nrm = nrm / max(float(np.linalg.norm(nrm)), 1e-12)
        d = float(sel.plane.get("offset", 0.0))
        signed = tri @ nrm - d
        if sel.plane.get("side", "positive") == "negative":
            hit |= signed.min(axis=1) <= band
        else:
            hit |= signed.max(axis=1) >= -band
    return hit


def triangle_centroids(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    tri = np.asarray(vertices)[np.asarray(faces)]
    return tri.mean(axis=1)


def selection_covers_mesh(sel: SelectionSpec, vertices: np.ndarray, faces: np.ndarray) -> bool:
    if sel.is_empty() and not sel.face_ids:
        return True
    strict = triangle_mask(vertices, faces, sel, mode="outside_strict")
    return not bool(strict.any())
