"""Sandbox checks in default worker mode via MCP stdio."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _tool_json(result) -> dict:
    text = result.content[0].text
    return json.loads(text)


@pytest.mark.asyncio
async def test_blocked_import_and_timeout(tmp_path):
    os.environ.pop("AGENT_CAD_IN_PROCESS", None)
    lib = tmp_path / "models"
    lib.mkdir()
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(
        command="uv",
        args=[
            "run",
            "agent-cad-library",
            "--library",
            str(lib),
            "--exec-timeout",
            "8",
        ],
        cwd=str(REPO),
        env={k: v for k, v in os.environ.items() if k != "AGENT_CAD_IN_PROCESS"},
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            r = _tool_json(await session.call_tool("build", {"code": "import socket\n"}))
            assert r["ok"] is False

            r = _tool_json(
                await session.call_tool("build", {"code": "while True:\n    pass\n"})
            )
            assert r["ok"] is False
            assert r.get("error") in ("E_TIMEOUT", "E_RUNTIME")