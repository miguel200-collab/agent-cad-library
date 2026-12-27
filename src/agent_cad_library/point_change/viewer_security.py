"""Session-scoped file tokens and Host checks for the local viewer."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from http.server import BaseHTTPRequestHandler


class SessionAssets:
    """Opaque tokens mapped to files under a single session directory."""

    def __init__(self, session_dir: Path) -> None:
        self.root = session_dir.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._tokens: dict[str, Path] = {}

    def register(self, path: Path) -> str:
        path = Path(path)
        if path.is_symlink():
            raise ValueError("symlink not allowed")
        resolved = path.resolve(strict=False)
        if not _path_contained(resolved, self.root):
            raise ValueError("path outside session root")
        if not resolved.is_file():
            raise FileNotFoundError(resolved)
        token = secrets.token_urlsafe(24)
        self._tokens[token] = resolved
        return token

    def read_bytes(self, token: str) -> bytes:
        if token not in self._tokens:
            raise KeyError("unknown token")
        path = self._tokens[token]
        if path.is_symlink():
            raise PermissionError("symlink")
        resolved = path.resolve(strict=False)
        if not _path_contained(resolved, self.root):
            raise PermissionError("escapes session")
        fd = os.open(resolved, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            with os.fdopen(fd, "rb") as fh:
                return fh.read()
        except Exception:
            os.close(fd)
            raise

    def path_for_token(self, token: str) -> Path:
        if token not in self._tokens:
            raise KeyError("unknown token")
        path = self._tokens[token]
        resolved = path.resolve(strict=False)
        if not _path_contained(resolved, self.root):
            raise PermissionError("escapes session")
        return resolved


def _path_contained(path: Path, root: Path) -> bool:
    root_r = root.resolve()
    path_r = path.resolve()
    try:
        path_r.relative_to(root_r)
    except ValueError:
        return False
    return True


def allowed_host_header(host_header: str, *, bind_host: str, port: int) -> bool:
    host_header = (host_header or "").split(",")[0].strip().lower()
    if not host_header:
        return False
    if host_header in (f"127.0.0.1:{port}", f"localhost:{port}"):
        return True
    if bind_host in ("0.0.0.0", "::") and host_header.endswith(f":{port}"):
        h = host_header.rsplit(":", 1)[0]
        return h in ("127.0.0.1", "localhost", "[::1]")
    return host_header == f"{bind_host.lower()}:{port}"


def allowed_origin(origin: str | None, *, bind_host: str, port: int) -> bool:
    if not origin:
        return True
    origin = origin.strip().lower()
    ok = {
        f"http://127.0.0.1:{port}",
        f"http://localhost:{port}",
        f"http://[::1]:{port}",
    }
    if bind_host not in ("0.0.0.0", "::", "127.0.0.1", "localhost"):
        ok.add(f"http://{bind_host.lower()}:{port}")
    return origin in ok


def enforce_local_request(
    handler: BaseHTTPRequestHandler,
    *,
    bind_host: str,
    port: int,
) -> bool:
    if not allowed_host_header(handler.headers.get("Host", ""), bind_host=bind_host, port=port):
        return False
    if not allowed_origin(handler.headers.get("Origin"), bind_host=bind_host, port=port):
        return False
    return True