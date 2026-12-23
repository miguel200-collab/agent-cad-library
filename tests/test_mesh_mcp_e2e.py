"""MCP stdio e2e test for mesh mode, STEP refusal, absolute export paths, and hull helper."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import trimesh

REPO = Path(__file__).resolve().parents[1]


def _tool_json(result) -> dict:
    assert not result.is_error, getattr(result, "content", result)
    return json.loads(result.content[0].text)


@pytest.mark.asyncio
async def test_mcp_stdio_mesh_build_inspect_export(tmp_path: Path):
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    lib = tmp_path / "models"
    lib.mkdir()
    outside = tmp_path / "outside_exports"
    outside.mkdir()

    params = StdioServerParameters(
        command="uv",
        args=[
            "run",
            "agent-cad-library",
            "--library",
            str(REPO / "models"),
            "--export-dir",
            str(outside),
            "--exec-timeout",
            "60",
        ],
        cwd=str(REPO),
        env={k: v for k, v in os.environ.items() if k != "AGENT_CAD_IN_PROCESS"},
    )

    mesh_code = (
        "import manifold3d as mf\n"
        "from build123d import Align, Cylinder\n"
        "outer = MeshPart.from_manifold(mf.Manifold.cube([24.0, 18.0, 10.0], center=True))\n"
        "hole = from_brep(Cylinder(2.5, 16.0, align=(Align.CENTER, Align.CENTER, Align.CENTER)), tolerance=0.015)\n"
        "part = outer - hole\n"
        "show(part, 'hybrid_box')\n"
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            listed = _tool_json(await session.call_tool("list", {}))
            by_name = {m["name"]: m for m in listed["models"]}
            assert by_name["nut_m10_finger"]["kernel"] == "mesh"
            assert by_name["threaded-collar"]["kernel"] == "brep"

            r = _tool_json(await session.call_tool("build", {"code": mesh_code}))
            assert r["ok"] is True

            insp = _tool_json(
                await session.call_tool(
                    "inspect", {"object_name": "hybrid_box", "section_z": "0.0"}
                )
            )
            assert insp["ok"] is True
            assert insp["kernel"] == "mesh"
            assert insp["watertight"] is True
            assert insp["body_count"] == 1
            assert insp["non_manifold_edges"] == 0
            assert len(insp["sections"]) == 1

            # STEP export must be refused for mesh parts
            step_r = _tool_json(
                await session.call_tool(
                    "export",
                    {"path": str(outside / "hybrid.step"), "object_name": "hybrid_box"},
                )
            )
            assert step_r["ok"] is False
            assert step_r["error"] == "E_UNSUPPORTED"

            # Export STL + 3MF to absolute path outside repo root (Bug #1)
            stl_path = outside / "hybrid.stl"
            stl_r = _tool_json(
                await session.call_tool(
                    "export", {"path": str(stl_path), "object_name": "hybrid_box"}
                )
            )
            assert stl_r["ok"] is True
            assert trimesh.load(str(stl_path), force="mesh").is_watertight

            mf_path = outside / "hybrid.3mf"
            mf_r = _tool_json(
                await session.call_tool(
                    "export", {"path": str(mf_path), "object_name": "hybrid_box"}
                )
            )
            assert mf_r["ok"] is True
            assert trimesh.load(str(mf_path), force="mesh").is_watertight

            # Export mesh fit ladder
            ladder_path = outside / "hybrid-ladder.stl"
            lr = _tool_json(
                await session.call_tool(
                    "export",
                    {
                        "path": str(ladder_path),
                        "object_name": "hybrid_box",
                        "ladder_steps": json.dumps(
                            [
                                {"label": "+0.1%", "percent": 0.1},
                                {"label": "+0.2%", "percent": 0.2},
                                {"label": "+0.3%", "percent": 0.3},
                            ]
                        ),
                    },
                )
            )
            assert lr["ok"] is True
            assert lr["watertight"] is True
            assert lr["bodies"] == 3

            # Bug #4: hull() is available in B-rep build sandbox
            hull_r = _tool_json(
                await session.call_tool(
                    "build",
                    {
                        "code": (
                            "from build123d import Circle, Pos, extrude\n"
                            "edges = list(Circle(2).edges()) + list((Pos(6, 0) * Circle(2)).edges())\n"
                            "s = extrude(hull(edges), 4.0)\n"
                            "show(s, 'hulled')\n"
                        )
                    },
                )
            )
            assert hull_r["ok"] is True, hull_r
