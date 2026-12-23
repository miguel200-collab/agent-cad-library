"""Register agent-cad-library ops on the build123d-mcp worker (parent and child)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent_cad_library.drawing import render_dimensioned_drawing
from agent_cad_library.inspect_util import inspect_json
from agent_cad_library.ladder import _stl_write_compound, build_fit_ladder
from agent_cad_library.mesh_kernel import (
    build_mesh_fit_ladder,
    export_mesh_obj,
    is_mesh_object,
)
from agent_cad_library.mesh_sandbox import enable_mesh_sandbox
from agent_cad_library.model_store import load_model_into_session


def _library_root(session) -> Path:
    return getattr(session, "_agent_library_root", Path("models"))


def _resolve_any_shape(session: Any, object_name: str) -> Any:
    if object_name:
        if object_name not in session.objects:
            raise ValueError(
                f"Unknown object '{object_name}'. Registered: {list(session.objects.keys())}"
            )
        return session.objects[object_name]
    if session.current_shape is None:
        raise ValueError("No shape in session. Execute code to create geometry first.")
    return session.current_shape


def _inject_session_helpers(session: Any) -> None:
    """Expose hull/make_hull and mesh hybrid helpers inside worker execute() sessions."""
    try:
        from build123d import make_hull

        session.namespace.setdefault("hull", make_hull)
        session.namespace.setdefault("make_hull", make_hull)
    except Exception:
        pass
    from agent_cad_library.mesh_kernel import (
        MeshPart,
        clean_mesh,
        from_brep,
        marching_cubes_to_manifold,
    )

    session.namespace.setdefault("MeshPart", MeshPart)
    session.namespace.setdefault("from_brep", from_brep)
    session.namespace.setdefault("clean_mesh", clean_mesh)
    session.namespace.setdefault("marching_cubes_to_manifold", marching_cubes_to_manifold)


def _op_agent_inspect(session: Any, args: dict, _library_index: Any) -> Any:
    section_z = args.get("section_z")
    return inspect_json(session, object_name=args.get("object_name", ""), section_z=section_z)


def _op_agent_load_model(session: Any, args: dict, _library_index: Any) -> Any:
    name = args["name"]
    overrides = args.get("params") or {}
    if isinstance(overrides, str):
        overrides = json.loads(overrides) if overrides.strip() else {}
    shape, final = load_model_into_session(session, _library_root(session), name, overrides)
    session.save_snapshot("_agent_last_good")
    if is_mesh_object(shape):
        return json.dumps(
            {
                "ok": True,
                "kernel": "mesh",
                "name": name,
                "params": final,
                "volume_mm3": round(float(shape.volume), 4),
                "watertight": bool(getattr(shape, "is_watertight", False)),
            }
        )
    return json.dumps(
        {
            "ok": True,
            "kernel": "brep",
            "name": name,
            "params": final,
            "volume_mm3": round(float(shape.volume), 4),
        }
    )


def _op_agent_checkpoint(session: Any, args: dict, _library_index: Any) -> Any:
    session.save_snapshot("_agent_checkpoint")
    return "ok"


def _op_agent_restore_checkpoint(session: Any, args: dict, _library_index: Any) -> Any:
    session.restore_snapshot("_agent_checkpoint")
    return "ok"


def _op_agent_save_last_good(session: Any, args: dict, _library_index: Any) -> Any:
    session.save_snapshot("_agent_last_good")
    return "ok"


def _op_agent_restore_last_good(session: Any, args: dict, _library_index: Any) -> Any:
    try:
        session.restore_snapshot("_agent_last_good")
    except KeyError:
        pass
    return "ok"


def _op_agent_export(session: Any, args: dict, _library_index: Any) -> Any:
    """Export mesh or B-rep object, allowing absolute output paths / --export-dir."""
    from build123d_mcp.tools._paths import _root_var, safe_output_path

    raw_path = str(args["path"])
    fmt = str(args["format"]).lower()
    object_name = str(args.get("object_name", ""))
    shape = _resolve_any_shape(session, object_name)

    if is_mesh_object(shape):
        if fmt in ("step", "stp"):
            return json.dumps(
                {
                    "ok": False,
                    "error": "E_UNSUPPORTED",
                    "message": (
                        "STEP export is not supported for mesh parts "
                        "(mesh kernel produces STL/3MF only). Use .stl or .3mf."
                    ),
                }
            )
        out_path = Path(raw_path).resolve() if Path(raw_path).is_absolute() else Path(safe_output_path(raw_path))
        exported = export_mesh_obj(shape, str(out_path), fmt)
        return json.dumps(
            {"ok": True, "kernel": "mesh", "path": exported, "format": fmt}
        )

    from build123d_mcp.tools.export import export_file

    export_dir = getattr(session, "_agent_export_dir", None)
    token = None
    if Path(raw_path).is_absolute():
        token = _root_var.set(str(Path(raw_path).resolve().parent))
    elif export_dir is not None:
        token = _root_var.set(str(Path(export_dir).resolve()))
    try:
        detail = export_file(session, raw_path, format=fmt, object_name=object_name)
    finally:
        if token is not None:
            _root_var.reset(token)
    return json.dumps(
        {
            "ok": True,
            "kernel": "brep",
            "path": raw_path,
            "format": fmt,
            "detail": detail[:300] if isinstance(detail, str) else str(detail),
        }
    )


def _op_agent_drawing(session: Any, args: dict, _library_index: Any) -> Any:
    shape = _resolve_any_shape(session, args.get("object_name", ""))
    if is_mesh_object(shape):
        return json.dumps(
            {
                "ok": False,
                "error": "E_UNSUPPORTED",
                "message": "Orthographic SVG drawings are only supported for B-rep parts; export .stl/.3mf for mesh parts.",
            }
        )
    path = Path(args["path"])
    multi = bool(args.get("multi_body"))
    return json.dumps(
        render_dimensioned_drawing(
            shape,
            path,
            title=args.get("title", path.stem),
            notes=args.get("notes") or [],
            multi_body=multi,
        )
    )


def _op_agent_ladder(session: Any, args: dict, _library_index: Any) -> Any:
    shape = _resolve_any_shape(session, args.get("object_name", ""))
    steps = args.get("steps") or []
    if isinstance(steps, str):
        steps = json.loads(steps)
    out = str(args["path"])
    if not out.lower().endswith((".stl", ".3mf")):
        out = out + ".stl"
    if is_mesh_object(shape):
        origin = args.get("origin")
        if isinstance(origin, list) and len(origin) == 3:
            origin = (float(origin[0]), float(origin[1]), float(origin[2]))
        else:
            origin = None
        combined = build_mesh_fit_ladder(
            shape, steps, mode=args.get("mode", "scale"), origin=origin
        )
        fmt = "3mf" if out.lower().endswith(".3mf") else "stl"
        export_mesh_obj(combined, out, fmt)
        return json.dumps(
            {
                "ok": True,
                "kernel": "mesh",
                "path": out,
                "steps": len(steps),
                "bodies": len(combined.split(only_watertight=False)),
                "watertight": bool(combined.is_watertight),
            }
        )
    compound = build_fit_ladder(shape, steps, mode=args.get("mode", "scale"))
    png_path = str(Path(out).with_suffix(".png"))
    from agent_cad_library.ladder import ladder_body_count

    step_notes = [str(s.get("label", s)) for s in steps]
    render_dimensioned_drawing(
        compound,
        Path(png_path),
        title="Fit ladder",
        notes=[f"{len(steps)} steps: " + ", ".join(step_notes[:4])],
        multi_body=True,
    )
    bodies = ladder_body_count(compound)
    if out.lower().endswith(".stl"):
        _stl_write_compound(compound, out)
    else:
        session.register_object("_ladder", compound)
        from build123d_mcp.tools.export import export_file

        export_file(session, out, format="3mf", object_name="_ladder")
        session.remove_object("_ladder")
    payload = {
        "ok": True,
        "kernel": "brep",
        "path": out,
        "steps": len(steps),
        "bodies": bodies,
        "preview_png": png_path,
    }
    return json.dumps(payload)


def _agent_op_specs(bw) -> dict:
    return {
        "agent_inspect": bw._OpSpec(
            _op_agent_inspect, bw._SHORT_TIMEOUT, ("object_name", "section_z")
        ),
        "agent_load_model": bw._OpSpec(_op_agent_load_model, bw._GEOMETRY_TIMEOUT, ("name", "params")),
        "agent_checkpoint": bw._OpSpec(_op_agent_checkpoint, bw._SHORT_TIMEOUT, ()),
        "agent_restore_checkpoint": bw._OpSpec(_op_agent_restore_checkpoint, bw._SHORT_TIMEOUT, ()),
        "agent_save_last_good": bw._OpSpec(_op_agent_save_last_good, bw._SHORT_TIMEOUT, ()),
        "agent_restore_last_good": bw._OpSpec(_op_agent_restore_last_good, bw._SHORT_TIMEOUT, ()),
        "agent_export": bw._OpSpec(
            _op_agent_export, bw._GEOMETRY_TIMEOUT, ("path", "format", "object_name")
        ),
        "agent_drawing": bw._OpSpec(
            _op_agent_drawing,
            bw._GEOMETRY_TIMEOUT,
            ("path", "object_name", "title", "notes", "multi_body"),
        ),
        "agent_ladder": bw._OpSpec(
            _op_agent_ladder, bw._GEOMETRY_TIMEOUT, ("path", "object_name", "steps", "mode", "origin")
        ),
    }


def activate_in_worker(session: Any, library_path: str) -> None:
    """Called inside the spawned worker subprocess (must run in child)."""
    import build123d_mcp.worker as bw

    enable_mesh_sandbox()
    _inject_session_helpers(session)
    bw._OPS.update(_agent_op_specs(bw))
    session._agent_library_root = Path(library_path or "models").resolve()  # type: ignore[attr-defined]


def register_worker_ops(library_root: Path, export_dir: Path | None = None) -> None:
    """Called in the MCP server process before WorkerSession (in-process + parent dispatch)."""
    import build123d_mcp.worker as bw

    enable_mesh_sandbox()
    bw._OPS.update(_agent_op_specs(bw))
    _pending_library_root = library_root.resolve()
    _pending_export_dir = export_dir.resolve() if export_dir is not None else None
    orig = bw._build_session

    def _build_session_patched(*args, **kwargs):
        session, idx = orig(*args, **kwargs)
        enable_mesh_sandbox()
        _inject_session_helpers(session)
        session._agent_library_root = _pending_library_root  # type: ignore[attr-defined]
        session._agent_export_dir = _pending_export_dir  # type: ignore[attr-defined]
        return session, idx

    bw._build_session = _build_session_patched
    bw.worker_main.__globals__["_build_session"] = _build_session_patched