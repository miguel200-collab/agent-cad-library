"""Change requests must pass schema validation before apply runs."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import pytest
from fixtures.mesh_generators import bottle_opener_like

from agent_cad_library.point_change.change_request import validate_change_request
from agent_cad_library.point_change.viewer_server import serve_viewer_background


def test_invalid_request_never_calls_apply(tmp_path: Path):
    stl = tmp_path / "in.stl"
    bottle_opener_like().export(stl)
    server, _state, url = serve_viewer_background(stl, port=0)
    host_hdr = f"127.0.0.1:{server.server_address[1]}"
    bad = {
        "change_request": {
            "schema_version": 1,
            "op": "not_in_schema_enum",
            "params": {},
            "selection": {"face_ids": [0]},
        }
    }
    try:
        with patch("agent_cad_library.point_change.viewer_server.apply_change") as ac:
            req = urllib.request.Request(
                f"{url}api/apply",
                data=json.dumps(bad).encode("utf-8"),
                headers={"Host": host_hdr, "Content-Type": "application/json"},
                method="POST",
            )
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(req, timeout=30)
            assert exc.value.code == 400
            ac.assert_not_called()
    finally:
        server.shutdown()


def test_valid_request_invokes_schema_validator_before_apply(tmp_path: Path):
    stl = tmp_path / "in.stl"
    bottle_opener_like().export(stl)
    server, _state, url = serve_viewer_background(stl, port=0)
    host_hdr = f"127.0.0.1:{server.server_address[1]}"
    change = {
        "change_request": {
            "schema_version": 1,
            "op": "local_offset",
            "params": {"thickness_mm": 0.2},
            "selection": {"face_ids": [1, 2, 3], "transition_band_mm": 1.0},
        }
    }
    calls: list[dict] = []
    real_validate = validate_change_request

    def spy(doc: dict) -> None:
        real_validate(doc)
        calls.append(doc)

    try:
        with patch(
            "agent_cad_library.point_change.viewer_server.validate_change_request",
            side_effect=spy,
        ):
            req = urllib.request.Request(
                f"{url}api/apply",
                data=json.dumps(change).encode("utf-8"),
                headers={"Host": host_hdr, "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                assert resp.status == 200
            assert len(calls) == 1
            assert calls[0]["op"] == "local_offset"
    finally:
        server.shutdown()