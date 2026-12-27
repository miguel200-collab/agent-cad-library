"""Variant switch API errors."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from fixtures.mesh_generators import bottle_opener_like

from agent_cad_library.point_change.viewer_server import serve_viewer_background


def test_switch_variant_unknown_returns_404_json(tmp_path: Path):
    stl = tmp_path / "in.stl"
    bottle_opener_like().export(stl)
    server, _state, url = serve_viewer_background(stl, port=0)
    host_hdr = f"127.0.0.1:{server.server_address[1]}"
    body = json.dumps({"variant_id": "deadbeefdeadbeef"}).encode("utf-8")
    req = urllib.request.Request(
        f"{url}api/switch_variant",
        data=body,
        headers={"Host": host_hdr, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=10)
        assert exc.value.code == 404
        payload = json.loads(exc.value.read().decode("utf-8"))
        assert payload.get("error")
    finally:
        server.shutdown()