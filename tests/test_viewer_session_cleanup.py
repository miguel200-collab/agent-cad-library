"""Viewer temp session dirs under /tmp are removed on shutdown."""

from __future__ import annotations

import tempfile

from fixtures.mesh_generators import bottle_opener_like

from agent_cad_library.point_change.viewer_server import serve_viewer_background


def test_session_dir_removed_on_shutdown(tmp_path):
    stl = tmp_path / "m.stl"
    bottle_opener_like().export(stl)
    server, state, _url = serve_viewer_background(stl, port=0)
    session_dir = state.session_dir
    assert session_dir.is_dir()
    assert "point-change-view-" in session_dir.name
    assert str(session_dir).startswith(tempfile.gettempdir())
    server.shutdown()
    assert not session_dir.exists()