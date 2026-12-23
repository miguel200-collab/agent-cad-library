"""Reloadable models/<name>/ library (script, params, version, fit log)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")


def _params_path(model_dir: Path) -> Path:
    for name in ("params.toml", "params.json"):
        p = model_dir / name
        if p.is_file():
            return p
    return model_dir / "params.toml"


def load_params(model_dir: Path) -> dict[str, Any]:
    path = _params_path(model_dir)
    if not path.is_file():
        return {}
    if path.suffix == ".json":
        return json.loads(path.read_text(encoding="utf-8"))
    return tomllib.loads(path.read_text(encoding="utf-8"))


def write_params(model_dir: Path, params: dict[str, Any]) -> Path:
    path = model_dir / "params.toml"
    lines = ["# Default parameters (millimeters unless noted)", ""]
    for key, value in params.items():
        if isinstance(value, bool):
            lines.append(f"{key} = {'true' if value else 'false'}")
        elif isinstance(value, (int, float)):
            lines.append(f"{key} = {value}")
        elif isinstance(value, str):
            lines.append(f'{key} = "{value}"')
        else:
            lines.append(f"{key} = {json.dumps(value)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def model_dir(library_root: Path, name: str) -> Path:
    if not _NAME_RE.match(name):
        raise ValueError(f"Invalid model name '{name}'")
    return library_root / name


def script_path(model_dir: Path) -> Path:
    for candidate in ("build.py", "part.py"):
        p = model_dir / candidate
        if p.is_file():
            return p
    return model_dir / "build.py"


_METADATA_KEYS = frozenset({"kernel", "kind"})


def detect_kind(model_dir: Path, params: dict[str, Any] | None = None) -> str:
    """Return 'parametric' (default) or 'imported_mesh' declared by a model."""
    p = params if params is not None else load_params(model_dir)
    if isinstance(p, dict) and p.get("kind"):
        val = str(p["kind"]).strip().lower()
        if val in ("parametric", "imported_mesh"):
            return val
        raise ValueError(
            f"Unknown kind '{val}' in {model_dir.name}; expected 'parametric' or 'imported_mesh'."
        )
    return "parametric"


def _imported_mesh_loader(model_dir: Path):
    """Return a loader that reads only this model's own mesh/*.stl.gz asset."""
    mesh_root = (model_dir / "mesh").resolve()

    def load_imported_mesh():
        from agent_cad_library.mesh_kernel import MeshPart, load_stl_maybe_gz

        assets = sorted(mesh_root.glob("*.stl.gz"))
        if len(assets) != 1:
            raise ValueError(
                f"Imported model '{model_dir.name}' needs exactly one mesh/*.stl.gz asset."
            )
        asset = assets[0].resolve()
        if asset.parent != mesh_root:
            raise ValueError(f"Imported mesh for '{model_dir.name}' must stay in its mesh folder.")
        return MeshPart.from_trimesh(load_stl_maybe_gz(asset), label=model_dir.name)

    return load_imported_mesh


def detect_kernel(model_dir: Path, params: dict[str, Any] | None = None) -> str:
    """Return 'brep' (default) or 'mesh' declared by a model."""
    p = params if params is not None else load_params(model_dir)
    if isinstance(p, dict) and p.get("kernel"):
        val = str(p["kernel"]).strip().lower()
        if val in ("brep", "mesh"):
            return val
        raise ValueError(f"Unknown kernel '{val}' in {model_dir.name}; expected 'brep' or 'mesh'.")
    sp = script_path(model_dir)
    if sp.is_file():
        text = sp.read_text(encoding="utf-8")
        m = re.search(r'^\s*KERNEL\s*=\s*["\'](brep|mesh)["\']', text, flags=re.MULTILINE)
        if m:
            return m.group(1)
    return "brep"


def list_models(library_root: Path) -> list[dict[str, Any]]:
    if not library_root.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for child in sorted(library_root.iterdir()):
        if not child.is_dir() or child.name.startswith("."):
            continue
        sp = script_path(child)
        if not sp.is_file():
            continue
        params = load_params(child)
        kernel = detect_kernel(child, params)
        kind = detect_kind(child, params)
        param_keys = [k for k in params.keys() if k not in _METADATA_KEYS]
        out.append(
            {
                "name": child.name,
                "kernel": kernel,
                "kind": kind,
                "params": param_keys,
                "script": sp.name,
            }
        )
    return out


def _inject_sandbox_helpers(namespace: dict[str, Any], *, kernel: str) -> None:
    """Provide safe CAD helpers (hull, MeshPart/from_brep) in model exec namespaces."""
    try:
        from build123d import make_hull

        namespace.setdefault("hull", make_hull)
        namespace.setdefault("make_hull", make_hull)
    except Exception:
        pass
    if kernel == "mesh":
        from agent_cad_library.mesh_kernel import (
            MeshPart,
            clean_mesh,
            from_brep,
            marching_cubes_to_manifold,
        )

        namespace.setdefault("MeshPart", MeshPart)
        namespace.setdefault("from_brep", from_brep)
        namespace.setdefault("clean_mesh", clean_mesh)
        namespace.setdefault("marching_cubes_to_manifold", marching_cubes_to_manifold)


def load_model_into_session(session, library_root: Path, name: str, overrides: dict[str, Any]) -> Any:
    """Exec model script and call make(**params). Registers object under `name`."""
    import inspect

    from agent_cad_library.mesh_kernel import is_mesh_object
    from agent_cad_library.mesh_sandbox import enable_mesh_sandbox
    from build123d_mcp.security import check_ast, make_restricted_builtins

    enable_mesh_sandbox()

    mdir = model_dir(library_root, name)
    sp = script_path(mdir)
    if not sp.is_file():
        raise ValueError(f"Unknown model '{name}' (no build script).")

    defaults = load_params(mdir)
    kernel = detect_kernel(mdir, defaults)
    kind = detect_kind(mdir, defaults)
    param_defaults = {k: v for k, v in defaults.items() if k not in _METADATA_KEYS}
    final: dict[str, Any] = dict(param_defaults)
    for key, value in overrides.items():
        if key in _METADATA_KEYS:
            continue
        if key not in param_defaults:
            raise ValueError(
                f"Unknown parameters: ['{key}']. Expected: {list(param_defaults.keys())}"
            )
        final[key] = value

    source = sp.read_text(encoding="utf-8")
    check_ast(source)
    namespace: dict[str, Any] = {"__builtins__": make_restricted_builtins()}
    _inject_sandbox_helpers(namespace, kernel=kernel)
    if kind == "imported_mesh":
        namespace["load_imported_mesh"] = _imported_mesh_loader(mdir)
    exec(compile(source, str(sp), "exec"), namespace)  # noqa: S102
    if "make" not in namespace:
        raise ValueError(f"Model '{name}' has no make() function.")
    make_fn = namespace["make"]
    sig = inspect.signature(make_fn)
    call_kwargs = dict(final)
    if "kernel" in sig.parameters:
        call_kwargs["kernel"] = kernel
    shape = make_fn(**call_kwargs)
    session.register_object(name, shape)
    session.current_shape = shape
    kernels = getattr(session, "_object_kernels", None)
    if kernels is None:
        kernels = {}
        session._object_kernels = kernels
    effective_kernel = "mesh" if (kernel == "mesh" or is_mesh_object(shape)) else "brep"
    kernels[name] = effective_kernel
    return shape, final


def save_model(
    library_root: Path,
    name: str,
    source: str,
    params: dict[str, Any],
    *,
    version_note: str = "",
    fit_note: str = "",
    git_commit: bool = True,
    repo_root: Path | None = None,
) -> dict[str, str]:
    if not _NAME_RE.match(name):
        raise ValueError(f"Invalid model name '{name}'")
    mdir = model_dir(library_root, name)
    mdir.mkdir(parents=True, exist_ok=True)
    sp = mdir / "build.py"
    sp.write_text(source.rstrip() + "\n", encoding="utf-8")
    write_params(mdir, params)
    vpath = mdir / "VERSION.md"
    if version_note.strip():
        stamp = datetime.now(UTC).strftime("%Y-%m-%d")
        block = f"## {stamp}\n\n{version_note.strip()}\n\n"
        if vpath.is_file():
            vpath.write_text(vpath.read_text(encoding="utf-8") + block, encoding="utf-8")
        else:
            vpath.write_text(f"# {name}\n\n{block}", encoding="utf-8")
    fpath = mdir / "FITLOG.md"
    if not fpath.is_file():
        fpath.write_text(
            f"# {name} fit log\n\nRecord print results here (clearance %, slicer notes).\n\n",
            encoding="utf-8",
        )
    if fit_note.strip():
        stamp = datetime.now(UTC).strftime("%Y-%m-%d")
        with fpath.open("a", encoding="utf-8") as fh:
            fh.write(f"- {stamp}: {fit_note.strip()}\n")

    committed = ""
    git_warning = ""
    if git_commit:
        root = repo_root or library_root
        while root != root.parent and not (root / ".git").is_dir():
            root = root.parent
        if (root / ".git").is_dir():
            rel = os.path.relpath(mdir, root)
            try:
                subprocess.run(
                    ["git", "add", rel],
                    cwd=root,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                msg = f"cad: save model {name}"
                name_cfg = subprocess.run(
                    ["git", "config", "user.name"],
                    cwd=root,
                    capture_output=True,
                    text=True,
                )
                email_cfg = subprocess.run(
                    ["git", "config", "user.email"],
                    cwd=root,
                    capture_output=True,
                    text=True,
                )
                cmd = ["git"]
                if not name_cfg.stdout.strip() or not email_cfg.stdout.strip():
                    cmd += [
                        "-c",
                        "user.name=agent-cad-library",
                        "-c",
                        "user.email=agent-cad-library@local",
                    ]
                    git_warning = (
                        "git user.name/user.email not configured; committed with fallback "
                        "identity 'agent-cad-library <agent-cad-library@local>'."
                    )
                cmd += ["commit", "-m", msg, "--only", rel]
                subprocess.run(
                    cmd,
                    cwd=root,
                    check=True,
                    capture_output=True,
                    text=True,
                )
                committed = msg
            except subprocess.CalledProcessError as e:
                detail = (e.stderr or e.stdout or "").strip()[:200]
                committed = f"git skipped: {detail}"
                git_warning = committed

    out: dict[str, str] = {"path": str(mdir), "script": str(sp), "git": committed}
    if git_warning:
        out["git_warning"] = git_warning
    return out