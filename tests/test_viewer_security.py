"""Viewer session file tokens and Host/Origin enforcement."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import pytest
from fixtures.mesh_generators import bottle_opener_like

from agent_cad_library.point_change.viewer_security import SessionAssets, allowed_host_header
from agent_cad_library.point_change.viewer_server import serve_viewer_background


def test_session_assets_rejects_unknown_and_traversal_tokens(tmp_path: Path):
    root = tmp_path / "session"
    root.mkdir()
    good = root / "job" / "out.3mf"
    good.parent.mkdir()
    good.write_bytes(b"GOOD")
    assets = SessionAssets(root)
    token = assets.register(good)
    assert assets.read_bytes(token) == b"GOOD"
    with pytest.raises(KeyError):
        assets.read_bytes("../../../etc/passwd")
    with pytest.raises(KeyError):
        assets.read_bytes("%2e%2e%2f%2e%2e%2f")
    with pytest.raises(KeyError):
        assets.read_bytes("/etc/passwd")


def test_session_assets_no_symlink(tmp_path: Path):
    root = tmp_path / "session"
    root.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("nope", encoding="utf-8")
    link = root / "link.3mf"
    link.symlink_to(secret)
    assets = SessionAssets(root)
    with pytest.raises(ValueError, match="symlink"):
        assets.register(link)


def test_api_download_rejects_bad_tokens(tmp_path: Path):
    stl = tmp_path / "m.stl"
    bottle_opener_like().export(stl)
    server, _state, _base = serve_viewer_background(stl, port=0)
    _host, port = server.server_address
    host = f"127.0.0.1:{port}"
    try:
        for token in ("../etc/passwd", "..%2f..%2fsecret", "totally-unknown"):
            url = f"http://127.0.0.1:{port}/api/download?token={token}"
            req = urllib.request.Request(url, headers={"Host": host})
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, timeout=5)
            assert exc.value.code in (403, 404)
    finally:
        server.shutdown()


def test_dns_rebinding_host_blocked(tmp_path: Path):
    stl = tmp_path / "m.stl"
    bottle_opener_like().export(stl)
    server, _state, _base = serve_viewer_background(stl, port=0)
    _host, port = server.server_address
    try:
        url = f"http://127.0.0.1:{port}/api/info"
        req = urllib.request.Request(url, headers={"Host": f"evil.com:{port}"})
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=5)
        assert exc.value.code == 403
        assert allowed_host_header(f"127.0.0.1:{port}", bind_host="127.0.0.1", port=port)
    finally:
        server.shutdown()


def test_apply_schema_validation_enforced(tmp_path: Path):
    stl = tmp_path / "m.stl"
    bottle_opener_like().export(stl)
    server, _state, _base = serve_viewer_background(stl, port=0)
    _host, port = server.server_address
    host_hdr = f"127.0.0.1:{port}"
    bad = {
        "change_request": {
            "schema_version": 1,
            "op": "not_a_real_op",
            "params": {},
            "selection": {"face_ids": [1]},
        }
    }
    body = json.dumps(bad).encode("utf-8")
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/apply",
            data=body,
            headers={"Host": host_hdr, "Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=30)
        assert exc.value.code == 400

        with patch(
            "agent_cad_library.point_change.viewer_server.validate_change_request",
            lambda _doc: None,
        ):
            req2 = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/apply",
                data=body,
                headers={"Host": host_hdr, "Content-Type": "application/json"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as exc2:
                urllib.request.urlopen(req2, timeout=30)
            assert exc2.value.code == 400
    finally:
        server.shutdown()