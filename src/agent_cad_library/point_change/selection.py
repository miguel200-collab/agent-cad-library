"""Selection specs for localized mesh edits."""

from __future__ import annotations

from dataclasses import dataclass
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
    # Future viewer PR: resolve (part, card_hash) to face_ids via cached part card JSON.
    part_name: str | None = None
    part_card_hash: str | None = None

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

    def ensure_resolved(self) -> SelectionSpec:
        """Reject unresolved part-card selections until the viewer/part-card PR lands."""
        if self.part_name and not self.face_ids:
            raise PartCardSelectionError(
                f"Selection references part '{self.part_name}' "
                f"(card_hash={self.part_card_hash or 'missing'}) but part cards are not "
                "implemented yet. Use face_ids or a geometric selector for schema v1, or "
                "resolve part to face_ids before apply."
            )
        return self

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


def _vertex_outside_mask(vertices: np.ndarray, sel: SelectionSpec, *, band: float) -> np.ndarray:
    """Vertices farther than band from the selection interior."""
    v = vertices
    inside_v = np.zeros(len(v), dtype=bool)
    if sel.z_range is not None:
        z0, z1 = sel.z_range
        if z0 > z1:
            z0, z1 = z1, z0
        inside_v |= (v[:, 2] >= z0 - band) & (v[:, 2] <= z1 + band)
    if sel.axis_aligned_box is not None:
        mn, mx = sel.axis_aligned_box
        mn_a = np.array(mn, dtype=np.float64) - band
        mx_a = np.array(mx, dtype=np.float64) + band
        inside_v |= np.all(v >= mn_a, axis=1) & np.all(v <= mx_a, axis=1)
    return ~inside_v


def triangle_mask(
    vertices: np.ndarray,
    faces: np.ndarray,
    sel: SelectionSpec,
    *,
    mode: Literal["inside", "outside", "outside_strict"] = "inside",
) -> np.ndarray:
    """Boolean mask over faces. outside_strict excludes transition band from inside."""
    import trimesh

    cent = triangle_centroids(vertices, faces)
    inside = np.zeros(len(faces), dtype=bool)

    if sel.face_ids:
        fid_set = set(sel.face_ids)
        for i, f in enumerate(faces):
            if int(f[0]) in fid_set or int(i) in fid_set:
                inside[i] = True

    if sel.axis_aligned_box is not None:
        mn, mx = sel.axis_aligned_box
        in_box = np.all(cent >= np.array(mn), axis=1) & np.all(cent <= np.array(mx), axis=1)
        inside |= in_box

    if sel.z_range is not None:
        z0, z1 = sel.z_range
        if z0 > z1:
            z0, z1 = z1, z0
        inside |= (cent[:, 2] >= z0) & (cent[:, 2] <= z1)

    if sel.plane is not None:
        n = np.array(sel.plane["normal"], dtype=np.float64)
        n = n / max(np.linalg.norm(n), 1e-12)
        d = float(sel.plane.get("offset", 0.0))
        side = sel.plane.get("side", "positive")
        signed = cent @ n - d
        if side == "negative":
            inside |= signed <= 0
        else:
            inside |= signed >= 0

    if mode == "inside":
        return inside

    band = float(sel.transition_band_mm)
    if mode == "outside_strict":
        dist_outside = _distance_outside_selection(cent, sel, inside)
        return (~inside) & (dist_outside > band)
    return ~inside


def triangle_centroids(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    tri = vertices[faces]
    return tri.mean(axis=1)


def _distance_outside_selection(
    centroids: np.ndarray, sel: SelectionSpec, inside: np.ndarray
) -> np.ndarray:
    """Per-face distance to the selection boundary (0 if inside)."""
    d = np.zeros(len(centroids), dtype=np.float64)
    if sel.axis_aligned_box is not None:
        mn, mx = sel.axis_aligned_box
        mn_a = np.array(mn, dtype=np.float64)
        mx_a = np.array(mx, dtype=np.float64)
        below = np.maximum(mn_a - centroids, 0)
        above = np.maximum(centroids - mx_a, 0)
        box_d = np.linalg.norm(below + above, axis=1)
        d = np.maximum(d, box_d)
    if sel.z_range is not None:
        z0, z1 = sel.z_range
        if z0 > z1:
            z0, z1 = z1, z0
        zd = np.maximum(z0 - centroids[:, 2], 0) + np.maximum(centroids[:, 2] - z1, 0)
        d = np.maximum(d, zd)
    d[inside] = 0.0
    return d


def selection_volume_bounds(sel: SelectionSpec, mesh_bounds: np.ndarray) -> np.ndarray:
    """Axis-aligned bounds covering the selection (for rigid-region checks)."""
    mn = mesh_bounds[0].copy()
    mx = mesh_bounds[1].copy()
    if sel.axis_aligned_box is not None:
        bmn, bmx = sel.axis_aligned_box
        mn = np.minimum(mn, bmn)
        mx = np.maximum(mx, bmx)
    if sel.z_range is not None:
        z0, z1 = sel.z_range
        mn[2] = min(mn[2], z0, z1)
        mx[2] = max(mx[2], z0, z1)
    return np.vstack([mn, mx])