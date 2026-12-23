"""Compact MCP server (5–6 tools) for agent-cad-library."""

from __future__ import annotations

import functools
import json
import os
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from agent_cad_library import __version__
from agent_cad_library.errors import classify_execute_result, classify_value_error, err, ok
from agent_cad_library.export_util import format_from_path
from agent_cad_library.model_store import list_models, save_model
from agent_cad_library.worker_hooks import register_worker_ops
from build123d_mcp.worker import InProcessSession, WorkerSession

_READ = ToolAnnotations(read_only_hint=True)
_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False)

mcp = MCPServer(
    "agent-cad-library",
    instructions=(
        "Headless build123d CAD for coding agents: load library parts, build with "
        "show(), inspect, export STEP/STL/3MF/drawings, save to models/. See SKILL.md."
    ),
    version=__version__,
)

_ws: WorkerSession | InProcessSession | None = None
_library: Path = Path("models")
_repo_root: Path = Path.cwd()
_export_dir: Path | None = None


def _session() -> WorkerSession | InProcessSession:
    if _ws is None:
        raise ToolError("Server not initialized")
    return _ws


def _report(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(str(exc) or type(exc).__name__) from exc

    return wrapper


def configure(
    *,
    library_path: str | Path = "models",
    repo_root: str | Path | None = None,
    export_dir: str | Path | None = None,
    in_process: bool = False,
    exec_timeout: int = 120,
) -> None:
    global _ws, _library, _repo_root, _export_dir
    _library = Path(library_path).resolve()
    _library.mkdir(parents=True, exist_ok=True)
    _repo_root = Path(repo_root or os.getcwd()).resolve()
    _export_dir = Path(export_dir).resolve() if export_dir else None
    if _export_dir is not None:
        _export_dir.mkdir(parents=True, exist_ok=True)
    register_worker_ops(_library, export_dir=_export_dir)
    if in_process:
        _ws = InProcessSession(exec_timeout=exec_timeout, library_path=str(_library))
    else:
        _ws = WorkerSession(exec_timeout=exec_timeout, library_path=str(_library))


def _checkpoint(ws: Any) -> None:
    if hasattr(ws, "_call"):
        ws._call("agent_checkpoint", {}, 30)


def _restore_checkpoint(ws: Any) -> None:
    if hasattr(ws, "_call"):
        ws._call("agent_restore_checkpoint", {}, 30)


def _save_good(ws: Any) -> None:
    if hasattr(ws, "_call"):
        ws._call("agent_save_last_good", {}, 30)


@mcp.tool(annotations=_WRITE)
@_report
def build(code: str) -> str:
    """Run build123d Python in the sandbox. Register solids with show(shape, 'name')."""
    ws = _session()
    _checkpoint(ws)
    raw = ws.execute(code)
    code_err, msg = classify_execute_result(raw)
    if code_err:
        _restore_checkpoint(ws)
        return err(code_err, msg)
    try:
        _save_good(ws)
    except Exception:
        pass
    return ok(message=msg.split("\n\nSession objects:")[0][:500])


@mcp.tool(annotations=_WRITE)
@_report
def load(name: str, params: str = "") -> str:
    """Load a saved models/<name>/ part; params is a JSON object overriding defaults (mm)."""
    ws = _session()
    overrides: dict[str, Any] = {}
    if params.strip():
        try:
            overrides = json.loads(params)
        except json.JSONDecodeError as e:
            return err("E_SYNTAX", f"Invalid params JSON: {e}")
    _checkpoint(ws)
    try:
        if hasattr(ws, "_call"):
            raw = ws._call("agent_load_model", {"name": name, "params": overrides}, 120)
        else:
            raise ToolError("load requires worker session")
    except ValueError as e:
        _restore_checkpoint(ws)
        return err(classify_value_error(e), str(e))
    except Exception as e:
        _restore_checkpoint(ws)
        msg = str(e)
        if "Unknown parameters" in msg:
            return err("E_UNKNOWN_PARAM", msg)
        return err("E_RUNTIME", msg)
    return raw if raw.startswith("{") else ok(message=raw)


@mcp.tool(annotations=_READ)
@_report
def inspect(object_name: str = "", section_z: str = "") -> str:
    """Bodies, volume, bbox (mm), mesh watertight/non-manifold/section-at-Z, and solid errors as JSON."""
    ws = _session()
    parsed_z: float | list[float] | None = None
    if section_z.strip():
        try:
            z_val = json.loads(section_z)
            if isinstance(z_val, (int, float)):
                parsed_z = float(z_val)
            elif isinstance(z_val, list):
                parsed_z = [float(v) for v in z_val]
            else:
                return err("E_SYNTAX", "section_z must be a number or JSON list of numbers")
        except (json.JSONDecodeError, ValueError, TypeError) as e:
            return err("E_SYNTAX", f"Invalid section_z JSON: {e}")
    try:
        raw = ws._call("agent_inspect", {"object_name": object_name, "section_z": parsed_z}, 60)
    except ValueError as e:
        return err("E_NOT_FOUND", str(e))
    data = json.loads(raw)
    if data.get("solid_error"):
        return err("E_NOT_SOLID", data["solid_error"], **{k: v for k, v in data.items() if k != "solid_error"})
    return ok(**data)


@mcp.tool(annotations=_WRITE)
@_report
def save(
    name: str,
    code: str = "",
    params: str = "",
    version_note: str = "",
    fit_note: str = "",
) -> str:
    """Write models/<name>/ (build.py, params.toml, VERSION.md, FITLOG.md) and git commit."""
    if not code.strip():
        return err("E_RUNTIME", "code is required for save")
    try:
        param_obj = json.loads(params) if params.strip() else {}
    except json.JSONDecodeError as e:
        return err("E_SYNTAX", f"Invalid params JSON: {e}")
    try:
        meta = save_model(
            _library,
            name,
            code,
            param_obj,
            version_note=version_note,
            fit_note=fit_note,
            repo_root=_repo_root,
        )
    except ValueError as e:
        return err("E_RUNTIME", str(e))
    return ok(**meta)


@mcp.tool(name="list", annotations=_READ)
@_report
def list_library() -> str:
    """List saved models in the library."""
    return ok(models=list_models(_library))


@mcp.tool(annotations=_WRITE)
@_report
def export(
    path: str,
    object_name: str = "",
    ladder_steps: str = "",
    drawing_dims: str = "",
    title: str = "",
) -> str:
    """Export by extension: .step .stl .3mf .svg .pdf .png. ladder_steps: JSON list of {label, percent}."""
    ws = _session()
    fmt = format_from_path(path)
    if ladder_steps.strip():
        try:
            steps = json.loads(ladder_steps)
        except json.JSONDecodeError as e:
            return err("E_SYNTAX", f"Invalid ladder_steps JSON: {e}")
        raw = ws._call(
            "agent_ladder",
            {"path": path, "object_name": object_name, "steps": steps, "mode": "scale"},
            180,
        )
        return raw if raw.startswith("{") else ok(message=raw)

    if fmt in ("svg", "pdf", "png"):
        _ = drawing_dims  # ignored — dimensions are measured from geometry
        raw = ws._call(
            "agent_drawing",
            {
                "path": path,
                "object_name": object_name,
                "title": title or Path(path).stem,
                "notes": [],
            },
            180,
        )
        data = json.loads(raw)
        if data.get("ok") is False:
            return raw
        return ok(**data)

    raw = ws._call(
        "agent_export",
        {"path": path, "format": fmt, "object_name": object_name},
        180,
    )
    return raw if raw.startswith("{") else ok(path=path, format=fmt, detail=str(raw)[:300])