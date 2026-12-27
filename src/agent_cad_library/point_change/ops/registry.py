"""Edit operation registry."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import trimesh

from agent_cad_library.point_change.ops.add_ring import op_add_ring
from agent_cad_library.point_change.ops.blend_smooth import op_blend_smooth
from agent_cad_library.point_change.ops.boolean_op import op_boolean
from agent_cad_library.point_change.ops.clip_op import op_clip
from agent_cad_library.point_change.ops.cut_slab import op_cut_slab
from agent_cad_library.point_change.ops.extrude_op import op_extrude
from agent_cad_library.point_change.ops.fillet_region import op_fillet_region
from agent_cad_library.point_change.ops.local_offset import op_local_offset
from agent_cad_library.point_change.ops.loft_op import op_loft
from agent_cad_library.point_change.ops.mirror_op import op_mirror
from agent_cad_library.point_change.selection import SelectionSpec

OpFn = Callable[[trimesh.Trimesh, dict[str, Any], SelectionSpec], tuple[trimesh.Trimesh, dict[str, Any]]]

OP_REGISTRY: dict[str, OpFn] = {
    "cut_slab": op_cut_slab,
    "local_offset": op_local_offset,
    "blend_smooth": op_blend_smooth,
    "add_ring": op_add_ring,
    "fillet_region": op_fillet_region,
    "mirror": op_mirror,
    "loft": op_loft,
    "extrude": op_extrude,
    "boolean": op_boolean,
    "clip": op_clip,
}


def run_op(
    op: str, mesh: trimesh.Trimesh, params: dict[str, Any], sel: SelectionSpec
) -> tuple[trimesh.Trimesh, dict[str, Any]]:
    if op not in OP_REGISTRY:
        raise ValueError(f"Unknown op '{op}'. Choose from: {sorted(OP_REGISTRY)}")
    from agent_cad_library.point_change.op_cache import cache_key, lookup, store

    key = cache_key(mesh, op, params, sel.to_dict())
    cached = lookup(key)
    if cached is not None:
        return cached
    sel = sel.resolve_face_ids(mesh)
    out, meta = OP_REGISTRY[op](mesh, params, sel)
    store(key, out, meta)
    return out, meta
