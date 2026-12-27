"""Before/after ghost tokens must reference different mesh bytes."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from fixtures.mesh_generators import bottle_opener_like

from agent_cad_library.point_change.viewer_server import serve_viewer_background


def test_before_after_tokens_differ(tmp_path: Path):
    stl = tmp_path / "in.stl"
    bottle_opener_like().export(stl)
    server, state, url = serve_viewer_background(stl, port=0)
    host_hdr = f"127.0.0.1:{server.server_address[1]}"
    try:
        change = {
            "schema_version": 1,
            "op": "local_offset",
            "params": {"thickness_mm": 0.5},
            "selection": {"face_ids": [5, 6, 7, 8, 9], "transition_band_mm": 1.0},
        }
        body = json.dumps({"change_request": change}).encode("utf-8")
        req = urllib.request.Request(
            f"{url}api/apply",
            data=body,
            headers={"Host": host_hdr, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        before_b = state.assets.read_bytes(data["tokens"]["before_mesh"])
        after_b = state.assets.read_bytes(data["tokens"]["after_mesh"])
        assert before_b != after_b
        assert len(before_b) > 32
    finally:
        server.shutdown()