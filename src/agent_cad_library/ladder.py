"""Fit-test ladder: small labeled variants for tolerance sweeps."""

from __future__ import annotations

import struct
from typing import Any

from build123d import Align, Box, Compound, Location, Text, extrude


def _label_solid(
    label: str,
    label_size: float,
    at: Location,
    fallback_size: tuple[float, float, float],
    depth: float = 0.4,
):
    try:
        face = Text(
            label,
            font_size=label_size,
            font="Arial",
            align=(Align.CENTER, Align.CENTER),
        )
        solid = extrude(face, amount=depth).move(at)
        solid._agent_label_is_text = True  # type: ignore[attr-defined]
        return solid
    except Exception:
        box = Box(*fallback_size).move(at)
        box._agent_label_is_text = False  # type: ignore[attr-defined]
        return box


def _engrave_piece_and_label(piece, label_shape) -> Any:
    return piece.cut(label_shape)


def build_fit_ladder(
    base_shape,
    steps: list[dict[str, Any]],
    *,
    mode: str = "scale",
    label_size: float = 2.0,
    spacing: float = 5.0,
    labels: bool = True,
) -> Compound:
    """Return a Compound of watertight step solids along +X with engraved text labels."""
    solids = []
    x = 0.0
    bb = base_shape.bounding_box()
    base_dx = max(float(bb.max.X - bb.min.X), 1.0)
    engrave_depth = 0.35

    for step in steps:
        pct = float(step.get("percent", step.get("scale_pct", 0.0)))
        label = str(step.get("label", f"{pct:+.1f}%"))
        factor = 1.0 + pct / 100.0 if mode == "scale" else 1.0
        piece = base_shape.scale(factor) if hasattr(base_shape, "scale") else base_shape
        pbb = piece.bounding_box()
        pdx = max(float(pbb.max.X - pbb.min.X), 1.0)
        z_top = float(pbb.max.Z)
        # Piece is centered on its own axis; move by x along +X.
        piece_m = piece.move(Location((x, 0, 0)))
        if labels:
            # Engrave centered text into the top face (extend slightly above z_top to avoid coplanar artifacts).
            cx = x + float((pbb.min.X + pbb.max.X) / 2)
            cy = float((pbb.min.Y + pbb.max.Y) / 2)
            tag = _label_solid(
                label,
                label_size,
                Location((cx, cy, z_top - engrave_depth)),
                (pdx * 0.25, label_size * 0.8, engrave_depth + 0.05),
                depth=engrave_depth + 0.05,
            )
            step_solid = _engrave_piece_and_label(piece_m, tag)
            step_solid._agent_label = label  # type: ignore[attr-defined]
        else:
            step_solid = piece_m
        solids.append(step_solid)
        x += base_dx + spacing

    return Compound(children=solids)


def ladder_mesh_step_count(stl_path: str, *, min_faces: int = 200, cluster_gap: float = 12.0) -> int:
    """Count ladder steps by clustering mesh islands along +X in the exported STL."""
    import trimesh

    mesh = trimesh.load(stl_path, force="mesh")
    parts = [p for p in mesh.split(only_watertight=False) if len(p.faces) >= min_faces]
    if not parts:
        return 0
    xs = sorted(float(p.centroid[0]) for p in parts)
    reps = [xs[0]]
    for x in xs[1:]:
        if x - reps[-1] > cluster_gap:
            reps.append(x)
    return len(reps)


def ladder_body_count(compound) -> int:
    """One fused step solid per ladder child (not every internal face solid)."""
    children = getattr(compound, "children", None)
    if children is not None:
        return len(children)
    return len(list(compound.solids()))


def _stl_write_compound(compound, abs_path: str) -> None:
    from build123d_mcp._ocp_compat import tessellate

    children = getattr(compound, "children", None)
    pieces = list(children) if children else [compound]
    all_verts: list[Any] = []
    all_tris: list[tuple[int, int, int]] = []
    offset = 0
    for piece in pieces:
        verts, tris = tessellate(piece, 0.001, 0.1)
        for t0, t1, t2 in tris:
            all_tris.append((t0 + offset, t1 + offset, t2 + offset))
        all_verts.extend(verts)
        offset += len(verts)
    verts, tris = all_verts, all_tris
    with open(abs_path, "wb") as f:
        f.write(b"\x00" * 80)
        f.write(struct.pack("<I", len(tris)))
        for tri in tris:
            v0, v1, v2 = verts[tri[0]], verts[tri[1]], verts[tri[2]]
            ax, ay, az = v1.X - v0.X, v1.Y - v0.Y, v1.Z - v0.Z
            bx, by, bz = v2.X - v0.X, v2.Y - v0.Y, v2.Z - v0.Z
            nx, ny, nz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
            length = (nx * nx + ny * ny + nz * nz) ** 0.5 or 1.0
            nx, ny, nz = nx / length, ny / length, nz / length
            f.write(struct.pack("<3f", nx, ny, nz))
            for v in (v0, v1, v2):
                f.write(struct.pack("<3f", v.X, v.Y, v.Z))
            f.write(b"\x00\x00")