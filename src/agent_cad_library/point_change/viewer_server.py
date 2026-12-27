"""Local HTTP server for the point-change mesh viewer."""

from __future__ import annotations

import atexit
import json
import mimetypes
import shutil
import signal
import tempfile
import threading
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from agent_cad_library.point_change.apply import apply_change
from agent_cad_library.point_change.change_request import validate_change_request
from agent_cad_library.point_change.mesh_binary import mesh_path_to_binary
from agent_cad_library.point_change.mesh_io import file_sha256, load_mesh
from agent_cad_library.point_change.op_ui_schema import (
    OP_UI,
    list_ops_for_viewer,
    viewer_params_to_engine,
)
from agent_cad_library.point_change.variants import VariantStore
from agent_cad_library.point_change.viewer_security import SessionAssets, enforce_local_request
from agent_cad_library.point_change.wall_sample import wall_thickness_at_point

STATIC_ROOT = Path(__file__).resolve().parent / "static"


def _register_session_dir_cleanup(session_dir: Path) -> None:
    """Remove tempfile.mkdtemp(prefix=point-change-view-*) on exit or SIGINT/SIGTERM."""

    cleaned = False

    def cleanup() -> None:
        nonlocal cleaned
        if cleaned:
            return
        cleaned = True
        shutil.rmtree(session_dir, ignore_errors=True)

    atexit.register(cleanup)

    def _signal_handler(signum: int, _frame: Any) -> None:
        cleanup()
        raise SystemExit(128 + signum)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _signal_handler)
        except ValueError:
            pass


class ViewerState:
    def __init__(
        self,
        mesh_path: Path,
        variant_store: VariantStore | None,
        session_dir: Path,
        *,
        bind_host: str = "127.0.0.1",
        port: int = 8765,
    ) -> None:
        self.mesh_path = mesh_path.resolve()
        self.source_hash = file_sha256(self.mesh_path)
        self.variant_store = variant_store
        self.session_dir = session_dir
        self.assets = SessionAssets(session_dir)
        self.bind_host = bind_host
        self.port = port
        self.parent_variant_id: str | None = None
        self.active_mesh_path = self.mesh_path
        self._lock = threading.Lock()

    def info(self) -> dict[str, Any]:
        tm = load_mesh(self.active_mesh_path, process=False)
        return {
            "mesh_path": str(self.mesh_path),
            "active_mesh": str(self.active_mesh_path),
            "source_file_sha256": self.source_hash,
            "triangle_count": int(len(tm.faces)),
            "bounds_mm": tm.bounds.round(4).tolist(),
            "ops": list_ops_for_viewer(),
            "op_ui": OP_UI,
            "parent_variant_id": self.parent_variant_id,
        }


def _read_json(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length", 0))
    raw = handler.rfile.read(length) if length else b"{}"
    return json.loads(raw.decode("utf-8"))


def _send_json(handler: BaseHTTPRequestHandler, payload: dict[str, Any], status: int = 200) -> None:
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _send_bytes(handler: BaseHTTPRequestHandler, data: bytes, content_type: str) -> None:
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


def make_handler(state: ViewerState):  # noqa: C901
    class Handler(BaseHTTPRequestHandler):
        server_version = "point-change-viewer/1"

        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _guard_local(self) -> bool:
            if enforce_local_request(self, bind_host=state.bind_host, port=state.port):
                return True
            self.send_error(HTTPStatus.FORBIDDEN)
            return False

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path.startswith("/api/"):
                if not self._guard_local():
                    return
                return self._api_get(path, parsed.query)
            if not self._guard_local():
                return
            return self._static_get(path)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api/"):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if not self._guard_local():
                return
            self._api_post(parsed.path)

        def _send_session_file(self, token: str, content_type: str) -> None:
            try:
                data = state.assets.read_bytes(token)
            except KeyError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            except PermissionError:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            _send_bytes(self, data, content_type)

        def _api_get(self, path: str, query: str) -> None:
            qs = parse_qs(query)
            if path == "/api/info":
                return _send_json(self, state.info())
            if path == "/api/mesh":
                mesh_file = state.active_mesh_path
                data = mesh_path_to_binary(mesh_file)
                return _send_bytes(self, data, "application/octet-stream")
            if path == "/api/variants":
                if state.variant_store is None:
                    return _send_json(self, {"variants": {}, "roots": {}})
                return _send_json(self, state.variant_store.list_variants())
            if path == "/api/schema":
                schema_path = Path(__file__).resolve().parents[3] / "schemas" / "change_request.v1.json"
                return _send_json(self, json.loads(schema_path.read_text(encoding="utf-8")))
            if path == "/api/download":
                token = qs.get("token", [""])[0]
                if not token:
                    self.send_error(HTTPStatus.BAD_REQUEST)
                    return
                return self._send_session_file(
                    token, "application/vnd.ms-package.3dmanufacturing-3dmodel+xml"
                )
            if path == "/api/result_mesh":
                token = qs.get("token", [""])[0]
                if not token:
                    self.send_error(HTTPStatus.BAD_REQUEST)
                    return
                return self._send_session_file(token, "application/octet-stream")
            if path == "/api/result_stl":
                token = qs.get("token", [""])[0]
                if not token:
                    self.send_error(HTTPStatus.BAD_REQUEST)
                    return
                return self._send_session_file(token, "application/octet-stream")
            self.send_error(HTTPStatus.NOT_FOUND)

        def _api_post(self, path: str) -> None:
            body = _read_json(self)
            if path == "/api/wall_thickness":
                tm = load_mesh(state.active_mesh_path, process=False)
                pt = body.get("point", [0, 0, 0])
                n = body.get("normal", [0, 0, 1])
                import numpy as np

                rep = wall_thickness_at_point(tm, np.array(pt), np.array(n))
                return _send_json(self, rep)
            if path == "/api/parent_variant":
                state.parent_variant_id = body.get("parent_variant_id")
                return _send_json(self, {"parent_variant_id": state.parent_variant_id})
            if path == "/api/switch_variant":
                vid = body.get("variant_id")
                if not state.variant_store or not vid:
                    self.send_error(HTTPStatus.BAD_REQUEST)
                    return
                try:
                    rec = state.variant_store.get_variant(vid)
                except KeyError:
                    return _send_json(self, {"error": "variant not found"}, status=404)
                stl = rec["outputs"].get("stl")
                if stl and Path(stl).is_file():
                    with state._lock:
                        state.active_mesh_path = Path(stl)
                        state.parent_variant_id = vid
                return _send_json(self, state.info())
            if path == "/api/apply":
                return self._apply(body)
            self.send_error(HTTPStatus.NOT_FOUND)

        def _apply(self, body: dict[str, Any]) -> None:
            change = dict(body.get("change_request", body))
            change.setdefault("schema_version", 1)
            change.setdefault("source_file_sha256", state.source_hash)
            if state.parent_variant_id:
                change["parent_variant_id"] = state.parent_variant_id
            try:
                validate_change_request(change)
            except Exception as exc:
                return _send_json(self, {"error": str(exc)}, status=400)

            job_id = uuid.uuid4().hex[:12]
            out_dir = state.session_dir / job_id
            out_dir.mkdir(parents=True, exist_ok=True)

            from agent_cad_library.point_change.mesh_binary import pack_mesh_binary
            from agent_cad_library.point_change.mesh_io import mesh_to_canonical

            try:
                before = load_mesh(state.active_mesh_path, process=False)
                vb, fb = mesh_to_canonical(before)
                (out_dir / "before.pcm").write_bytes(pack_mesh_binary(vb, fb))

                mesh_for_apply = state.active_mesh_path

                params = change.get("params", {})
                if isinstance(params, dict) and change.get("op"):
                    change["params"] = viewer_params_to_engine(change["op"], params)

                store = state.variant_store
                res = apply_change(
                    mesh_for_apply,
                    change,
                    out_dir,
                    variant_store=store,
                    align_bed=True,
                )
                after = load_mesh(out_dir / "out.stl", process=False)
                va, fa = mesh_to_canonical(after)
                (out_dir / "after.pcm").write_bytes(pack_mesh_binary(va, fa))

                if res.get("variant_id"):
                    state.parent_variant_id = res["variant_id"]
                    with state._lock:
                        state.active_mesh_path = out_dir / "out.stl"

                token_before = state.assets.register(out_dir / "before.pcm")
                token_after = state.assets.register(out_dir / "after.pcm")
                token_3mf = state.assets.register(out_dir / "out.3mf")
                token_stl = state.assets.register(out_dir / "out.stl")

                payload = {
                    "job_id": job_id,
                    "compact": res["compact"],
                    "report": res["report_data"],
                    "variant_id": res.get("variant_id"),
                    "tokens": {
                        "before_mesh": token_before,
                        "after_mesh": token_after,
                        "download_3mf": token_3mf,
                        "result_stl": token_stl,
                    },
                    "download_3mf": f"/api/download?token={token_3mf}",
                }
                return _send_json(self, payload)
            except Exception as exc:
                return _send_json(self, {"error": str(exc)}, status=400)

        def _static_get(self, path: str) -> None:
            if path in ("/", ""):
                path = "/index.html"
            rel = path.lstrip("/")
            fpath = (STATIC_ROOT / rel).resolve()
            if not str(fpath).startswith(str(STATIC_ROOT.resolve())):
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if not fpath.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data = fpath.read_bytes()
            ctype = mimetypes.guess_type(str(fpath))[0] or "application/octet-stream"
            _send_bytes(self, data, ctype)

    return Handler


def serve_viewer(
    mesh_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    variant_store: str | Path | None = None,
) -> None:
    mesh_path = Path(mesh_path)
    if not mesh_path.is_file():
        raise FileNotFoundError(mesh_path)

    session_dir = Path(tempfile.mkdtemp(prefix="point-change-view-"))
    _register_session_dir_cleanup(session_dir)
    store = VariantStore(variant_store) if variant_store else VariantStore(session_dir / "variants")
    state = ViewerState(mesh_path, store, session_dir, bind_host=host, port=port)

    if not (STATIC_ROOT / "index.html").is_file():
        raise FileNotFoundError(
            f"Viewer assets missing at {STATIC_ROOT}. Run: cd viewer && npm ci && npm run build"
        )

    Handler = make_handler(state)
    server = ThreadingHTTPServer((host, port), Handler)
    state.port = server.server_address[1]
    url = f"http://{host}:{state.port}/"
    print(f"Point-change viewer: {url}")
    print(f"Mesh: {mesh_path}")
    try:
        server.serve_forever()
    finally:
        shutil.rmtree(session_dir, ignore_errors=True)
        server.server_close()


def serve_viewer_background(
    mesh_path: str | Path,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    variant_store: str | Path | None = None,
) -> tuple[ThreadingHTTPServer, ViewerState, str]:
    """Start server in a daemon thread; port 0 picks a free port. For tests."""
    mesh_path = Path(mesh_path)
    session_dir = Path(tempfile.mkdtemp(prefix="point-change-view-"))
    _register_session_dir_cleanup(session_dir)
    store = VariantStore(variant_store) if variant_store else VariantStore(session_dir / "variants")
    state = ViewerState(mesh_path, store, session_dir, bind_host=host, port=port or 0)
    Handler = make_handler(state)
    server = ThreadingHTTPServer((host, port), Handler)
    bind_host, bound_port = server.server_address
    state.bind_host = bind_host
    state.port = bound_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    _orig_shutdown = server.shutdown

    def shutdown() -> None:
        _orig_shutdown()
        shutil.rmtree(session_dir, ignore_errors=True)

    server.shutdown = shutdown  # type: ignore[method-assign]
    return server, state, f"http://{bind_host}:{bound_port}/"