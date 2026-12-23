"""MCP stdio finish line must run with a worker subprocess, not in-process."""

from __future__ import annotations

import os
import subprocess

import pytest
from test_mcp_stdio_e2e import REPO, _assert_mcp_server_worker_mode


@pytest.mark.asyncio
async def test_stdio_in_process_has_no_worker_child(tmp_path):
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    lib = tmp_path / "models"
    lib.mkdir()
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    params = StdioServerParameters(
        command="uv",
        args=[
            "run",
            "agent-cad-library",
            "--library",
            str(lib),
            "--repo-root",
            str(tmp_path),
            "--in-process",
        ],
        cwd=str(REPO),
        env={k: v for k, v in os.environ.items() if k != "AGENT_CAD_IN_PROCESS"},
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            _assert_mcp_server_worker_mode(expect_worker=False)