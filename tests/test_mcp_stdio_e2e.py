"""End-to-end finish line via MCP stdio client (default worker subprocess)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import psutil
import pytest
from post_model import POST_CODE

from agent_cad_library.svg_checks import analyze_drawing_svg

REPO = Path(__file__).resolve().parents[1]
BUNDLED_MODELS = REPO / "models"
COLLAR_CODE = (BUNDLED_MODELS / "threaded-collar" / "build.py").read_text(encoding="utf-8")
MODEL_THREADED = "threaded-collar"
MODEL_NUT = "nut_m10_finger"
OBJECT_GROOVE = "groove_sample"
COLLAR_DEFAULT_VOLUME = 1453.45
COLLAR_DEFAULT_FACES = 22


def _tool_json(result) -> dict:
    assert not result.is_error, getattr(result, "content", result)
    text = result.content[0].text
    return json.loads(text)


@pytest.fixture
def git_repo(tmp_path):
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@test.com"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(["git", "config", "user.name", "test"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "--allow-empty", "-m", "init"], cwd=tmp_path, check=True)
    return tmp_path


@pytest.fixture
def mcp_env(git_repo):
    assert os.environ.get("AGENT_CAD_IN_PROCESS") not in ("1", "true", "yes")
    os.environ.pop("AGENT_CAD_IN_PROCESS", None)
    lib = git_repo / "models"
    lib.mkdir()
    for name in (MODEL_THREADED, MODEL_NUT):
        shutil.copytree(BUNDLED_MODELS / name, lib / name)
    art = git_repo / "artifacts"
    art.mkdir()
    return git_repo, lib, art


def _assert_mcp_server_worker_mode(*, expect_worker: bool = True) -> None:
    proc = psutil.Process()
    servers = [
        c
        for c in proc.children(recursive=True)
        if c.is_running()
        and any("agent-cad-library" in (part or "") for part in c.cmdline())
    ]
    assert servers, "expected agent-cad-library MCP server child process"
    in_process = any(
        "--in-process" in (part or "") for s in servers for part in s.cmdline()
    )
    workers = [w for s in servers for w in s.children(recursive=False) if w.is_running()]
    if expect_worker:
        assert not in_process, "AGENT_CAD_IN_PROCESS / --in-process must not be set for stdio e2e"
        assert workers, "expected build123d worker subprocess under MCP server (worker mode)"
    else:
        assert in_process or not workers


def _server_params(lib: Path, exec_timeout: int = 120):
    from mcp.client.stdio import StdioServerParameters

    return StdioServerParameters(
        command="uv",
        args=[
            "run",
            "agent-cad-library",
            "--library",
            str(lib),
            "--repo-root",
            str(lib.parent),
            "--exec-timeout",
            str(exec_timeout),
        ],
        cwd=str(REPO),
        env={k: v for k, v in os.environ.items() if k != "AGENT_CAD_IN_PROCESS"},
    )


@pytest.mark.asyncio
async def test_mcp_stdio_finish_line(mcp_env):
    root, lib, art = mcp_env
    from mcp.client.session import ClientSession
    from mcp.client.stdio import stdio_client

    params = _server_params(lib)

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            _assert_mcp_server_worker_mode(expect_worker=True)
            tools = {t.name for t in (await session.list_tools()).tools}
            assert tools == {"build", "load", "inspect", "save", "export", "list"}

            listed = _tool_json(await session.call_tool("list", {}))
            names = {m["name"] for m in listed["models"]}
            assert names == {MODEL_THREADED, MODEL_NUT}

            r = _tool_json(
                await session.call_tool(
                    "load", {"name": MODEL_THREADED, "params": json.dumps({})}
                )
            )
            assert r["ok"] is True

            insp = _tool_json(
                await session.call_tool("inspect", {"object_name": MODEL_THREADED})
            )
            assert insp["faces"] == COLLAR_DEFAULT_FACES
            assert abs(insp["volume_mm3"] - COLLAR_DEFAULT_VOLUME) < 2.0

            param_json = json.dumps(
                {
                    "inner_diameter": 10.0,
                    "collar_height": 12.0,
                    "outer_diameter": 16.0,
                    "thread_pitch": 1.5,
                    "groove_depth": 0.5,
                    "groove_count": 6,
                }
            )
            r = _tool_json(
                await session.call_tool(
                    "save",
                    {
                        "name": MODEL_THREADED,
                        "code": COLLAR_CODE,
                        "params": param_json,
                        "version_note": "e2e save",
                    },
                )
            )
            assert r["ok"] is True
            assert (lib / MODEL_THREADED / "VERSION.md").read_text(encoding="utf-8").find(
                "e2e save"
            ) >= 0
            log = subprocess.run(
                ["git", "log", "-1", "--oneline"],
                cwd=root,
                capture_output=True,
                text=True,
                check=True,
            )
            assert f"cad: save model {MODEL_THREADED}" in log.stdout

            r = _tool_json(
                await session.call_tool(
                    "load",
                    {
                        "name": MODEL_THREADED,
                        "params": json.dumps({"outer_diameter": 15.8}),
                    },
                )
            )
            assert r["ok"] is True

            insp = _tool_json(
                await session.call_tool("inspect", {"object_name": MODEL_THREADED})
            )
            assert abs(insp["bbox_mm"]["dx"] - 15.8) < 0.05
            assert insp["faces"] == COLLAR_DEFAULT_FACES
            assert insp["volume_mm3"] < COLLAR_DEFAULT_VOLUME - 1.0

            step = art / "collar.step"
            stl = art / "collar.stl"
            assert _tool_json(
                await session.call_tool(
                    "export", {"path": str(step), "object_name": MODEL_THREADED}
                )
            )["ok"]
            assert _tool_json(
                await session.call_tool(
                    "export", {"path": str(stl), "object_name": MODEL_THREADED}
                )
            )["ok"]

            from build123d import import_step

            solid = import_step(str(step))
            assert len(solid.solids()) >= 1

            import trimesh

            from agent_cad_library.stl_checks import assert_stl_watertight

            mesh = trimesh.load(str(stl), force="mesh")
            assert mesh.is_watertight
            assert_stl_watertight(str(stl))

            r = _tool_json(
                await session.call_tool(
                    "load", {"name": MODEL_NUT, "params": json.dumps({})}
                )
            )
            assert r["ok"] is True
            nut_stl = art / "nut.stl"
            assert _tool_json(
                await session.call_tool(
                    "export", {"path": str(nut_stl), "object_name": MODEL_NUT}
                )
            )["ok"]
            nut_mesh = trimesh.load(str(nut_stl), force="mesh")
            assert nut_mesh.is_watertight

            drawing = art / "collar-drawing.png"
            dr = _tool_json(
                await session.call_tool(
                    "export",
                    {
                        "path": str(drawing),
                        "object_name": MODEL_THREADED,
                        "title": "Threaded collar",
                        "drawing_dims": json.dumps({"ignored": True}),
                    },
                )
            )
            analysis = dr["svg_analysis"]
            assert analysis["geometry_paths"] >= 1
            assert analysis["dim_lines"] >= 2
            assert dr["svg_contains_diameter"] is True
            assert abs(dr["measured"]["diameter_mm"] - 15.8) < 0.1
            svg_path = Path(dr["written"][0])
            reanalysis = analyze_drawing_svg(svg_path)
            assert reanalysis["dim_lines"] == analysis["dim_lines"]
            from agent_cad_library.svg_checks import validate_drawing_layout

            validate_drawing_layout(
                svg_path,
                groove_from_top_mm=dr["measured"].get("groove_from_top_mm"),
                measured=dr["measured"],
            )

            groove_build = POST_CODE + f"\nshow(make(), '{OBJECT_GROOVE}')\n"
            assert _tool_json(
                await session.call_tool("build", {"code": groove_build})
            )["ok"]

            grooved_drawing = art / "groove-drawing.png"
            gdr = _tool_json(
                await session.call_tool(
                    "export",
                    {
                        "path": str(grooved_drawing),
                        "object_name": OBJECT_GROOVE,
                        "title": "Groove sample",
                        "drawing_dims": json.dumps(
                            {"diameter_mm": "99.9", "groove_mm": "7x7"}
                        ),
                    },
                )
            )
            g_analysis = gdr["svg_analysis"]
            assert g_analysis["geometry_paths"] >= 3
            assert g_analysis["dim_lines"] >= 4
            assert g_analysis["dim_arrows"] >= g_analysis["dim_lines"]
            assert gdr["svg_contains_diameter"] is True
            g_svg_path = Path(gdr["written"][0])
            g_svg = g_svg_path.read_text(encoding="utf-8")
            assert "99.9" not in g_svg and "7x7" not in g_svg
            validate_drawing_layout(
                g_svg_path, groove_from_top_mm=5.0, measured=gdr["measured"]
            )

            steps = json.dumps(
                [
                    {"label": "+0.1%", "percent": 0.1},
                    {"label": "+0.2%", "percent": 0.2},
                    {"label": "+0.3%", "percent": 0.3},
                ]
            )
            ladder_stl = art / "groove-ladder.stl"
            lr = _tool_json(
                await session.call_tool(
                    "export",
                    {
                        "path": str(ladder_stl),
                        "object_name": OBJECT_GROOVE,
                        "ladder_steps": steps,
                    },
                )
            )
            assert lr["ok"]
            from agent_cad_library.ladder import ladder_mesh_step_count

            assert ladder_mesh_step_count(str(ladder_stl)) == 3
            assert ladder_stl.stat().st_size > 0


@pytest.mark.asyncio
async def test_mcp_unknown_param(mcp_env):
    _, lib, _ = mcp_env
    from mcp.client.session import ClientSession
    from mcp.client.stdio import stdio_client

    async with stdio_client(_server_params(lib)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            _assert_mcp_server_worker_mode(expect_worker=True)
            r = _tool_json(
                await session.call_tool(
                    "load",
                    {
                        "name": MODEL_THREADED,
                        "params": json.dumps({"not_a_real_param": 1}),
                    },
                )
            )
            assert r["ok"] is False and r["error"] == "E_UNKNOWN_PARAM"


@pytest.mark.asyncio
async def test_mcp_rollback_after_bad_build(mcp_env):
    _, lib, _ = mcp_env
    from mcp.client.session import ClientSession
    from mcp.client.stdio import stdio_client

    async with stdio_client(_server_params(lib)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            _assert_mcp_server_worker_mode(expect_worker=True)
            await session.call_tool(
                "load",
                {"name": MODEL_THREADED, "params": json.dumps({"outer_diameter": 16.0})},
            )
            before = _tool_json(
                await session.call_tool("inspect", {"object_name": MODEL_THREADED})
            )
            bad = (
                COLLAR_CODE
                + f"\nshow(make(outer_diameter=99.0), '{MODEL_THREADED}')\n"
                "raise RuntimeError('fail')\n"
            )
            r = _tool_json(await session.call_tool("build", {"code": bad}))
            assert r["ok"] is False
            after = _tool_json(
                await session.call_tool("inspect", {"object_name": MODEL_THREADED})
            )
            assert abs(after["volume_mm3"] - before["volume_mm3"]) < 0.5
            assert abs(after["bbox_mm"]["dx"] - before["bbox_mm"]["dx"]) < 0.05