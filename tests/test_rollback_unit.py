"""Rollback and checkpoint behavior."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from post_model import POST_CODE


@pytest.fixture
def inproc(tmp_path):
    from agent_cad_library import server

    server.configure(in_process=True, library_path=tmp_path / "models", repo_root=tmp_path)
    return server


def test_session_rollback_sufficient_without_checkpoint(inproc):
    """Session rollback alone restores shape when server checkpoint restore is disabled."""
    srv = inproc
    good = POST_CODE + "\nshow(make(diameter=10.0), 'post')\n"
    assert json.loads(srv.build(good))["ok"]
    before = json.loads(srv.inspect("post"))

    with patch.object(srv, "_restore_checkpoint", lambda *a, **k: None):
        bad = POST_CODE + "\nshow(make(diameter=50.0), 'post')\nraise RuntimeError('x')\n"
        assert json.loads(srv.build(bad))["ok"] is False
        after = json.loads(srv.inspect("post"))
        assert abs(after["volume_mm3"] - before["volume_mm3"]) < 0.05

    bad = POST_CODE + "\nshow(make(diameter=50.0), 'post')\nraise RuntimeError('x')\n"
    assert json.loads(srv.build(bad))["ok"] is False
    after = json.loads(srv.inspect("post"))
    assert abs(after["volume_mm3"] - before["volume_mm3"]) < 0.05


def test_checkpoint_restore_required_when_session_rollback_disabled(inproc):
    """MCP build() checkpoint restore must undo failed executes when session rollback is off."""
    import build123d_mcp.session as sess_mod

    srv = inproc
    good = POST_CODE + "\nshow(make(diameter=10.0), 'post')\n"
    assert json.loads(srv.build(good))["ok"]
    before = json.loads(srv.inspect("post"))
    bad = POST_CODE + "\nshow(make(diameter=50.0), 'post')\nraise RuntimeError('x')\n"

    prev = sess_mod.DISABLE_EXECUTE_ROLLBACK_FOR_TESTS
    sess_mod.DISABLE_EXECUTE_ROLLBACK_FOR_TESTS = True
    try:
        assert json.loads(srv.build(bad))["ok"] is False
        restored = json.loads(srv.inspect("post"))
        assert abs(restored["volume_mm3"] - before["volume_mm3"]) < 0.05

        with patch.object(srv, "_restore_checkpoint", lambda *a, **k: None):
            assert json.loads(srv.build(bad))["ok"] is False
            corrupted = json.loads(srv.inspect("post"))
            assert abs(corrupted["bbox_mm"]["dx"] - 50.0) < 0.5
    finally:
        sess_mod.DISABLE_EXECUTE_ROLLBACK_FOR_TESTS = prev


def test_agent_checkpoint_snapshot(inproc):
    """Worker snapshot ops restore geometry after manual corruption."""
    srv = inproc
    srv._ws._call(
        "execute",
        {"code": POST_CODE + "\nshow(make(diameter=10.0), 'post')\n"},
        120,
    )
    ws = srv._ws._session  # type: ignore[attr-defined]
    before_v = float(ws.objects["post"].volume)
    srv._ws._call("agent_checkpoint", {}, 30)
    from build123d import Cylinder

    ws.register_object("post", Cylinder(3, 5))
    assert float(ws.objects["post"].volume) != before_v
    srv._ws._call("agent_restore_checkpoint", {}, 30)
    assert abs(float(ws.objects["post"].volume) - before_v) < 0.1