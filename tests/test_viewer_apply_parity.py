"""Viewer HTTP apply matches CLI byte-identical STL."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from fixtures.mesh_generators import bottle_opener_like

from agent_cad_library.point_change.apply import apply_change
from agent_cad_library.point_change.viewer_server import serve_viewer_background


def test_viewer_api_apply_matches_cli(tmp_path: Path):
    stl = tmp_path / "in.stl"
    bottle_opener_like().export(stl)
    server, _state, url = serve_viewer_background(stl, port=0)
    try:
        change = {
            "schema_version": 1,
            "op": "local_offset",
            "params": {"thickness_mm": 0.4},
            "selection": {"face_ids": [10, 11, 12, 13], "transition_band_mm": 1.0},
            "note": "parity",
        }
        body = json.dumps({"change_request": change}).encode("utf-8")
        req = urllib.request.Request(
            f"{url}api/apply",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert "error" not in data
        job_id = data["job_id"]

        cli_out = tmp_path / "cli"
        apply_change(stl, change, cli_out)
        api_stl = _state.session_dir / job_id / "out.stl"
        assert cli_out.joinpath("out.stl").read_bytes() == api_stl.read_bytes()
    finally:
        server.shutdown()