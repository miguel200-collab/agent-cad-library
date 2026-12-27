"""Deterministic STL/3MF load and write for point-change."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import numpy as np
import trimesh

from agent_cad_library.point_change.mesh_canonical import (
    canonical_faces,
    canonical_vertices,
    pack_stl_binary,
)
from agent_cad_library.point_change.mesh_geom import triangle_soup, weld_mesh


def load_mesh(path: str | Path, *, process: bool = False) -> trimesh.Trimesh:
    """Load a mesh, weld vertices for topology, and keep the original triangle soup."""
    raw = trimesh.load(str(path), force="mesh", process=process)
    if isinstance(raw, trimesh.Scene):
        raw = trimesh.util.concatenate(tuple(raw.geometry.values()))
    source = triangle_soup(raw)
    welded = weld_mesh(raw)
    welded.metadata = dict(getattr(welded, "metadata", {}) or {})
    welded.metadata["source_triangles"] = source
    welded.metadata["source_path"] = str(path)
    return welded


def mesh_to_canonical(tm: trimesh.Trimesh) -> tuple[np.ndarray, np.ndarray]:
    v = canonical_vertices(np.asarray(tm.vertices))
    f = canonical_faces(np.asarray(tm.faces))
    return v, f


def trimesh_from_canonical(vertices: np.ndarray, faces: np.ndarray) -> trimesh.Trimesh:
    return trimesh.Trimesh(
        vertices=np.asarray(vertices, dtype=np.float32),
        faces=np.asarray(faces, dtype=np.uint32),
        process=False,
    )


def align_to_bed(tm: trimesh.Trimesh) -> trimesh.Trimesh:
    """Translate so min z = 0 and min x,y = 0 (print-oriented bbox)."""
    out = tm.copy()
    mn = out.bounds[0].copy()
    out.apply_translation([-mn[0], -mn[1], -mn[2]])
    if "source_triangles" in getattr(tm, "metadata", {}):
        out.metadata = dict(tm.metadata)
    return out


def write_stl_deterministic(vertices: np.ndarray, faces: np.ndarray, path: str | Path) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = pack_stl_binary(vertices, faces)
    path.write_bytes(data)
    return str(path)


def write_3mf_deterministic(
    vertices: np.ndarray, faces: np.ndarray, path: str | Path, *, object_name: str = "part"
) -> str:
    """Core-spec 3MF in millimeters, single object, fixed zip timestamps for determinism."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    v = canonical_vertices(vertices)
    f = canonical_faces(faces)

    core_ns = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
    ct_ns = "http://schemas.openxmlformats.org/package/2006/content-types"
    rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    model_ct = "application/vnd.ms-package.3dmanufacturing-3dmodel+xml"
    model_rel_type = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"

    content_types = ET.Element("Types", xmlns=ct_ns)
    ET.SubElement(
        content_types,
        "Default",
        Extension="rels",
        ContentType="application/vnd.openxmlformats-package.relationships+xml",
    )
    ET.SubElement(content_types, "Override", PartName="/3D/3dmodel.model", ContentType=model_ct)
    content_types_xml = ET.tostring(content_types, xml_declaration=True, encoding="utf-8")

    rels = ET.Element("Relationships", xmlns=rel_ns)
    ET.SubElement(
        rels,
        "Relationship",
        Target="/3D/3dmodel.model",
        Id="rel-1",
        Type=model_rel_type,
    )
    rels_xml = ET.tostring(rels, xml_declaration=True, encoding="utf-8")

    fixed_time = (2020, 1, 1, 0, 0, 0)
    model_root = ET.Element("model", unit="millimeter", xmlns=core_ns)
    resources = ET.SubElement(model_root, "resources")
    obj = ET.SubElement(resources, "object", id="1", type="model")
    mesh_el = ET.SubElement(obj, "mesh")
    verts_el = ET.SubElement(mesh_el, "vertices")
    for row in v:
        ET.SubElement(verts_el, "vertex", x=f"{row[0]:.6f}", y=f"{row[1]:.6f}", z=f"{row[2]:.6f}")
    tris_el = ET.SubElement(mesh_el, "triangles")
    for tri in f:
        ET.SubElement(
            tris_el,
            "triangle",
            v1=str(int(tri[0])),
            v2=str(int(tri[1])),
            v3=str(int(tri[2])),
        )
    build = ET.SubElement(model_root, "build")
    ET.SubElement(build, "item", objectid="1", transform="1 0 0 0 1 0 0 0 1 0 0 0")
    model_xml = ET.tostring(model_root, xml_declaration=True, encoding="utf-8")

    def _det_writestr(zf: ZipFile, arcname: str, payload: bytes) -> None:
        info = ZipInfo(arcname, date_time=fixed_time)
        info.compress_type = ZIP_DEFLATED
        zf.writestr(info, payload)

    with ZipFile(path, "w", ZIP_DEFLATED) as zf:
        _det_writestr(zf, "[Content_Types].xml", content_types_xml)
        _det_writestr(zf, "_rels/.rels", rels_xml)
        _det_writestr(zf, "3D/3dmodel.model", model_xml)
    return str(path)


def file_sha256(path: str | Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
