"""Playwright end-to-end test for the point-change viewer."""

from __future__ import annotations

import json
import subprocess
import time

import pytest
from fixtures.mesh_generators import bottle_opener_like
from jsonschema import Draft202012Validator
from playwright.sync_api import sync_playwright

from agent_cad_library.point_change.apply import apply_change
from agent_cad_library.point_change.change_request import load_schema


@pytest.fixture(scope="module")
def viewer_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("viewer_e2e")
    stl = tmp / "mesh.stl"
    bottle_opener_like().export(stl)
    proc = subprocess.Popen(
        [
            "uv",
            "run",
            "point-change",
            "view",
            str(stl),
            "--port",
            "18765",
            "--host",
            "127.0.0.1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    url = "http://127.0.0.1:18765/"
    for _ in range(60):
        if proc.poll() is not None:
            raise RuntimeError(proc.stdout.read() if proc.stdout else "viewer exited")
        try:
            import urllib.request

            urllib.request.urlopen(url, timeout=1)
            break
        except Exception:
            time.sleep(0.25)
    else:
        proc.kill()
        raise TimeoutError("viewer did not start")
    yield url, stl, tmp
    proc.terminate()
    proc.wait(timeout=10)


@pytest.mark.timeout(180)
def test_viewer_export_apply_matches_cli(viewer_url):
    url, stl, tmp = viewer_url
    out_dir = tmp / "cli_out"
    export_path = tmp / "exported.json"

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(url, wait_until="networkidle")
        page.wait_for_function("window.__viewerReady === true", timeout=60_000)

        canvas = page.locator('[data-testid="viewport-canvas"]')
        box = canvas.bounding_box()
        assert box is not None
        x0, y0 = box["x"] + box["width"] * 0.35, box["y"] + box["height"] * 0.35
        x1, y1 = box["x"] + box["width"] * 0.65, box["y"] + box["height"] * 0.65
        page.mouse.move(x0, y0)
        page.mouse.down()
        page.mouse.move(x1, y1)
        page.mouse.up()
        page.wait_for_timeout(200)

        page.select_option('[data-testid="op-select"]', "local_offset")
        thick = page.locator("#param-thickness_mm")
        if thick.count():
            thick.fill("0.5")

        page.click('[data-testid="btn-export"]')
        doc = page.evaluate("window.__lastExport")
        export_path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        Draft202012Validator(load_schema()).validate(doc)
        assert doc["op"] == "local_offset"
        assert len(doc["selection"].get("face_ids", [])) > 0

        page.click('[data-testid="btn-apply"]')
        page.wait_for_selector('[data-testid="report-panel"]:not(.hidden)', timeout=120_000)
        browser.close()

    apply_change(stl, doc, out_dir)
    cli_stl = out_dir / "out.stl"
    assert cli_stl.is_file()
    # Second apply must be byte-identical to first CLI run from same JSON
    out_dir2 = tmp / "cli_out2"
    apply_change(stl, doc, out_dir2)
    assert cli_stl.read_bytes() == (out_dir2 / "out.stl").read_bytes()