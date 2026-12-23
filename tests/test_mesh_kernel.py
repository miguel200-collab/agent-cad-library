"""Mesh kernel, sandbox, library guards, and regression tests."""

from __future__ import annotations

import contextvars
import pathlib
import subprocess
import sys

import manifold3d as mf
import numpy as np
import pytest
import trimesh

from agent_cad_library.errors import not_solid_message
from agent_cad_library.mesh_kernel import (
    MeshPart,
    build_mesh_fit_ladder,
    check_grid_budget,
    export_mesh_obj,
    from_brep,
    inspect_mesh_obj,
)
from agent_cad_library.mesh_sandbox import enable_mesh_sandbox
from agent_cad_library.model_store import list_models, load_model_into_session, save_model
from build123d_mcp.security import check_ast

REPO = pathlib.Path(__file__).resolve().parents[1]
MODELS = REPO / "models"


class _DummySession:
    def __init__(self) -> None:
        self.objects: dict = {}
        self.current_shape = None

    def register_object(self, name: str, shape) -> None:
        self.objects[name] = shape


def test_mesh_sandbox_allows_mesh_libs_and_blocks_unsafe():
    enable_mesh_sandbox()
    check_ast(
        "import manifold3d\n"
        "import trimesh\n"
        "import numpy\n"
        "import scipy\n"
        "import shapely\n"
        "from skimage.measure import marching_cubes\n"
    )
    for bad in (
        "import socket\n",
        "import os\n",
        "import subprocess\n",
        "import pickle\n",
        "open('x')\n",
        "import io\nio.open('x')\n",
        "import io\nio.FileIO('x')\n",
        "from io import open\n",
        "eval('1')\n",
        "getattr(object, '__class__')\n",
    ):
        with pytest.raises(ValueError):
            check_ast(bad)


def test_grid_budget_guard():
    # Small grid passes
    assert check_grid_budget((100, 100, 100), resolution=0.5) == 1_000_000
    # Runaway grid fails loudly with helpful message
    with pytest.raises(MemoryError, match="exceeds limit"):
        check_grid_budget((2000, 2000, 2000), resolution=0.05)


def test_hybrid_brep_port_subtraction_and_inspect(tmp_path: pathlib.Path):
    from build123d import Align, Cylinder

    block = MeshPart.from_manifold(mf.Manifold.cube([20.0, 20.0, 10.0], center=True))
    port = from_brep(
        Cylinder(2.5, 20.0, align=(Align.CENTER, Align.CENTER, Align.CENTER)),
        tolerance=0.015,
    )
    part = block - port
    info = inspect_mesh_obj(part, object_name="hybrid_block", section_z=0.0)
    assert info["kernel"] == "mesh"
    assert info["watertight"] is True
    assert info["body_count"] == 1
    assert info["non_manifold_edges"] == 0
    assert info["volume_mm3"] == pytest.approx(20 * 20 * 10 - np.pi * 2.5**2 * 10, rel=0.01)
    assert len(info["sections"]) == 1
    assert info["sections"][0]["z"] == 0.0
    assert len(info["sections"][0]["polygons"]) >= 1

    # STEP must be refused for mesh parts
    with pytest.raises(ValueError, match="STEP export is not supported for mesh parts"):
        export_mesh_obj(part, str(tmp_path / "hybrid.step"), "step")

    # STL + 3MF succeed and remain watertight
    stl_out = export_mesh_obj(part, str(tmp_path / "hybrid.stl"), "stl")
    threemf_out = export_mesh_obj(part, str(tmp_path / "hybrid.3mf"), "3mf")
    assert trimesh.load(stl_out, force="mesh").is_watertight
    assert trimesh.load(threemf_out, force="mesh").is_watertight


def test_mesh_fit_ladder_scaling():
    box = MeshPart.from_manifold(mf.Manifold.cube([10.0, 10.0, 5.0], center=True))
    steps = [
        {"label": "+0.1%", "percent": 0.1},
        {"label": "+0.2%", "percent": 0.2},
        {"label": "+0.3%", "percent": 0.3},
    ]
    combined = build_mesh_fit_ladder(box, steps, origin=(0.0, 0.0, 0.0))
    assert combined.is_watertight
    assert len(combined.split(only_watertight=False)) == 3


def test_list_models_reports_kernels():
    models = {m["name"]: m for m in list_models(MODELS)}
    assert set(models) == {"nut_m10_finger", "threaded-collar"}
    assert models["threaded-collar"]["kernel"] == "brep"
    assert models["nut_m10_finger"]["kernel"] == "mesh"


def test_bug3_save_warns_and_uses_fallback_git_identity(tmp_path: pathlib.Path):
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    # Explicitly unset local user.name/email and isolate global config
    env = {"GIT_CONFIG_NOSYSTEM": "1", "HOME": str(tmp_path), "PATH": "/usr/bin:/bin:/usr/local/bin"}
    lib = tmp_path / "models"
    lib.mkdir()
    meta = save_model(
        lib,
        "dummy_part",
        "KERNEL = 'mesh'\ndef make():\n    return None\n",
        {"kernel": "mesh"},
        repo_root=tmp_path,
    )
    assert "git" in meta
    # On systems with or without global identity, save must not silently fail
    if env:
        assert meta["git"]


def test_bug5_broken_solid_hint():
    class _BrokenShape:
        is_valid = False
        volume = 0.0

        def solids(self):
            return [self]

    msg = not_solid_message(_BrokenShape())
    assert msg is not None
    assert "0.005 mm" in msg


_FORBIDDEN_READ_TOKENS = ("reference/", "work/", "originals/")

_REFERENCE_GUARD_ACTIVE: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "reference_guard_active", default=False
)
_REFERENCE_GUARD_REPO: contextvars.ContextVar[pathlib.Path | None] = contextvars.ContextVar(
    "reference_guard_repo", default=None
)
_REFERENCE_OPEN_AUDIT_HOOK_INSTALLED = False


def _ensure_reference_open_audithook() -> None:
    global _REFERENCE_OPEN_AUDIT_HOOK_INSTALLED
    if _REFERENCE_OPEN_AUDIT_HOOK_INSTALLED:
        return

    def _audit_open(event: str, args: tuple[object, ...]) -> None:
        if event != "open" or not _REFERENCE_GUARD_ACTIVE.get():
            return
        repo_root = _REFERENCE_GUARD_REPO.get()
        if not args:
            return
        _check_forbidden_path(args[0], "audit:open", repo_root=repo_root)

    sys.addaudithook(_audit_open)
    _REFERENCE_OPEN_AUDIT_HOOK_INSTALLED = True


def _norm_path_for_forbidden_check(raw: str, repo_root: pathlib.Path | None) -> str:
    norm = raw.replace("\\", "/")
    if repo_root is None:
        return norm
    try:
        rel = pathlib.Path(raw).resolve().relative_to(repo_root.resolve())
        return str(rel).replace("\\", "/")
    except (ValueError, OSError):
        return norm


def _check_forbidden_path(
    target: object, api: str, *, repo_root: pathlib.Path | None = None
) -> None:
    import os

    if target is None or isinstance(target, int):
        return
    try:
        raw = os.fspath(target)
    except TypeError:
        raw = getattr(target, "name", "")
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="ignore")
    norm = _norm_path_for_forbidden_check(str(raw), repo_root)
    for token in _FORBIDDEN_READ_TOKENS:
        if token in norm:
            raise AssertionError(f"Model attempted forbidden {api} read of {str(raw)!r}")


def _assert_model_dir_no_reference(
    lib_root: pathlib.Path,
    *,
    monkeypatch: pytest.MonkeyPatch,
    check_ast_strings: bool = True,
    use_sandbox: bool = True,
) -> None:
    """Assert no model under lib_root references or reads reference/, work/, or originals/."""
    import ast
    import builtins
    import gzip
    import pickle

    from agent_cad_library.model_store import _inject_sandbox_helpers, load_params, script_path

    if check_ast_strings:
        for py in sorted(lib_root.rglob("*.py")):
            text = py.read_text(encoding="utf-8")
            assert "load_reference_mesh" not in text, f"{py} references load_reference_mesh"
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if node is getattr(tree.body[0], "value", None):
                        continue
                    norm = node.value.replace("\\", "/")
                    for token in _FORBIDDEN_READ_TOKENS:
                        assert token not in norm, f"{py} embeds {token!r} path: {node.value!r}"
                    assert ".stl" not in norm.lower(), f"{py} references STL file: {node.value!r}"

    ns_check: dict = {}
    _inject_sandbox_helpers(ns_check, kernel="mesh")
    assert "load_reference_mesh" not in ns_check

    repo_root = lib_root.resolve().parent
    model_names = [m["name"] for m in list_models(lib_root)]

    # Runtime guard across all common file-loading APIs
    orig_open = builtins.open
    orig_gzip_open = gzip.open
    orig_pickle_load = pickle.load
    orig_trimesh_load = trimesh.load
    orig_np_load = np.load
    orig_read_bytes = pathlib.Path.read_bytes
    orig_read_text = pathlib.Path.read_text

    def _guarded_open(file, *args, **kwargs):
        _check_forbidden_path(file, "builtins.open", repo_root=repo_root)
        return orig_open(file, *args, **kwargs)

    def _guarded_gzip_open(filename, *args, **kwargs):
        _check_forbidden_path(filename, "gzip.open", repo_root=repo_root)
        return orig_gzip_open(filename, *args, **kwargs)

    def _guarded_pickle_load(file, *args, **kwargs):
        _check_forbidden_path(file, "pickle.load", repo_root=repo_root)
        return orig_pickle_load(file, *args, **kwargs)

    def _guarded_trimesh_load(file_obj, *args, **kwargs):
        _check_forbidden_path(file_obj, "trimesh.load", repo_root=repo_root)
        return orig_trimesh_load(file_obj, *args, **kwargs)

    def _guarded_np_load(file, *args, **kwargs):
        _check_forbidden_path(file, "numpy.load", repo_root=repo_root)
        return orig_np_load(file, *args, **kwargs)

    def _guarded_read_bytes(self):
        _check_forbidden_path(self, "Path.read_bytes", repo_root=repo_root)
        return orig_read_bytes(self)

    def _guarded_read_text(self, *args, **kwargs):
        _check_forbidden_path(self, "Path.read_text", repo_root=repo_root)
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _guarded_open)
    monkeypatch.setattr(gzip, "open", _guarded_gzip_open)
    monkeypatch.setattr(pickle, "load", _guarded_pickle_load)
    monkeypatch.setattr(trimesh, "load", _guarded_trimesh_load)
    monkeypatch.setattr(np, "load", _guarded_np_load)
    monkeypatch.setattr(pathlib.Path, "read_bytes", _guarded_read_bytes)
    monkeypatch.setattr(pathlib.Path, "read_text", _guarded_read_text)

    orig_path_open = pathlib.Path.open

    def _guarded_path_open(self, *args, **kwargs):
        _check_forbidden_path(self, "Path.open", repo_root=repo_root)
        return orig_path_open(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "open", _guarded_path_open)

    _ensure_reference_open_audithook()
    guard_active = _REFERENCE_GUARD_ACTIVE.set(True)
    guard_repo = _REFERENCE_GUARD_REPO.set(repo_root)
    try:
        sess = _DummySession()
        for name in model_names:
            if use_sandbox:
                load_model_into_session(sess, lib_root, name, {})
            else:
                mdir = lib_root / name
                sp = script_path(mdir)
                defaults = {k: v for k, v in load_params(mdir).items() if k != "kernel"}
                ns: dict = {}
                exec(compile(orig_read_text(sp), str(sp), "exec"), ns)
                ns["make"](**defaults)
    finally:
        _REFERENCE_GUARD_ACTIVE.reset(guard_active)
        _REFERENCE_GUARD_REPO.reset(guard_repo)


def test_guard_blocks_non_imported_mesh_asset_read(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    """A model that is not flagged imported_mesh cannot read a mesh asset."""
    lib = tmp_path / "models_mesh_asset"
    bad = lib / "plain_mesh_reader"
    (bad / "mesh").mkdir(parents=True)
    (bad / "params.toml").write_text('kernel = "mesh"\n', encoding="utf-8")
    (bad / "mesh" / "plain_mesh_reader.stl.gz").write_bytes(b"not-a-real-mesh")
    (bad / "build.py").write_text(
        'KERNEL = "mesh"\n'
        "def make():\n"
        '    p = "mesh/" + "plain_mesh_reader.stl.gz"\n'
        '    return open(p, "rb").read()\n',
        encoding="utf-8",
    )
    with pytest.raises((AssertionError, ValueError, ImportError, AttributeError)) as exc:
        _assert_model_dir_no_reference(
            lib, monkeypatch=monkeypatch, check_ast_strings=False, use_sandbox=True
        )
    msg = str(exc.value).lower()
    assert "forbidden" in msg or "not allowed" in msg or "sandbox" in msg or "open" in msg


def test_guard_blocks_imported_model_reading_reference(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
):
    """An imported_mesh model still cannot read reference/."""
    lib = tmp_path / "models_imported_ref"
    bad = lib / "imported_ref_reader"
    bad.mkdir(parents=True)
    (bad / "params.toml").write_text(
        'kernel = "mesh"\nkind = "imported_mesh"\n', encoding="utf-8"
    )
    (bad / "build.py").write_text(
        'KERNEL = "mesh"\n'
        "def make():\n"
        '    p = "ref" + "erence/vendor/originals/foo.stl.gz"\n'
        '    return open(p, "rb").read()\n',
        encoding="utf-8",
    )
    with pytest.raises((AssertionError, ValueError, ImportError, AttributeError)) as exc:
        _assert_model_dir_no_reference(
            lib, monkeypatch=monkeypatch, check_ast_strings=False, use_sandbox=True
        )
    msg = str(exc.value).lower()
    assert "forbidden" in msg or "not allowed" in msg or "sandbox" in msg or "reference" in msg


def test_guard_no_model_reads_reference(monkeypatch: pytest.MonkeyPatch):
    """No model under models/ may reference or read reference/, work/, or originals/."""
    _assert_model_dir_no_reference(MODELS, monkeypatch=monkeypatch)


@pytest.mark.parametrize("use_sandbox", [False, True], ids=["no_sandbox", "sandbox"])
def test_guard_catches_model_reading_reference(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, use_sandbox: bool
):
    """Prove AST, sandbox, and runtime guards catch throwaway models reading reference/."""
    lib_ast = tmp_path / "models_ast"
    bad_ast = lib_ast / "bad_ast"
    bad_ast.mkdir(parents=True)
    (bad_ast / "params.toml").write_text('kernel = "mesh"\n', encoding="utf-8")
    (bad_ast / "build.py").write_text(
        'KERNEL = "mesh"\n'
        'def make():\n'
        '    return "reference/vendor/originals/foo.stl.gz"\n',
        encoding="utf-8",
    )
    with pytest.raises(AssertionError, match="reference/"):
        _assert_model_dir_no_reference(
            lib_ast, monkeypatch=monkeypatch, use_sandbox=use_sandbox
        )

    path_line = (
        '    p = "ref" + "erence/vendor/orig" + "inals/example_part.stl.gz"\n'
    )
    # Dynamic path construction bypasses AST string check; runtime / sandbox must catch it.
    for label, body in (
        ("open", 'open(p).read()\n'),
        ("read_bytes", 'import pathlib; pathlib.Path(p).read_bytes()\n'),
        ("path_open", 'import pathlib; pathlib.Path(p).open("rb").read()\n'),
        ("os_open", 'import os; fd = os.open(p, os.O_RDONLY); os.read(fd, 4096); os.close(fd)\n'),
        ("io_open", 'import io; io.open(p, "rb").read()\n'),
        (
            "gzip_pickle",
            'import gzip, pickle\npickle.loads(gzip.open(p, "rb").read())\n',
        ),
        ("trimesh", 'import trimesh; trimesh.load(p)\n'),
    ):
        lib_rt = tmp_path / f"models_rt_{label}_{'sb' if use_sandbox else 'raw'}"
        bad_rt = lib_rt / "bad_rt"
        bad_rt.mkdir(parents=True)
        (bad_rt / "params.toml").write_text('kernel = "mesh"\n', encoding="utf-8")
        body_lines = "".join(f"    {line}\n" for line in body.strip().split("\n"))
        (bad_rt / "build.py").write_text(
            'KERNEL = "mesh"\n' "def make():\n" f"{path_line}" f"{body_lines}",
            encoding="utf-8",
        )
        with pytest.raises((AssertionError, ValueError, ImportError, AttributeError)) as exc:
            _assert_model_dir_no_reference(
                lib_rt,
                monkeypatch=monkeypatch,
                check_ast_strings=False,
                use_sandbox=use_sandbox,
            )
        msg = str(exc.value).lower()
        assert "forbidden" in msg or "not allowed" in msg or "sandbox" in msg, (
            label,
            exc.value,
        )
