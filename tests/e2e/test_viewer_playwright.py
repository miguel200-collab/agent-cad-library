"""Playwright end-to-end test for the point-change viewer."""

from __future__ import annotations

import subprocess
import time
import urllib.request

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


def _box_select(page, b, margin=0.35):
    x0 = b["x"] + b["width"] * margin
    y0 = b["y"] + b["height"] * margin
    x1 = b["x"] + b["width"] * (1 - margin)
    y1 = b["y"] + b["height"] * (1 - margin)
    page.mouse.move(x0, y0)
    page.mouse.down()
    page.mouse.move(x1, y1)
    page.mouse.up()


@pytest.mark.timeout(180)
def test_viewer_export_apply_matches_cli(viewer_url):
    url, stl, tmp = viewer_url
    cli_out = tmp / "cli_out"
    host = "127.0.0.1:18765"

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("window.__viewerReady === true", timeout=60_000)

        canvas = page.locator('[data-testid="viewport-canvas"]')
        box = canvas.bounding_box()
        assert box is not None
        _box_select(page, box)

        page.select_option('[data-testid="op-select"]', "local_offset")
        slider = page.locator("#param-fields input[type='range']").first
        handle = slider.bounding_box()
        page.mouse.move(handle["x"] + 10, handle["y"] + handle["height"] / 2)
        page.mouse.down()
        page.mouse.move(handle["x"] + handle["width"] * 0.35, handle["y"] + handle["height"] / 2)
        page.mouse.up()
        thick = float(page.locator("#param-thickness_mm").input_value())
        assert thick < 0.75

        page.click('[data-testid="btn-export"]')
        doc = page.evaluate("window.__lastExport")
        Draft202012Validator(load_schema()).validate(doc)
        assert len(doc["selection"].get("face_ids", [])) > 0

        page.click('[data-testid="btn-apply"]')
        page.wait_for_function(
            "() => window.__lastApply && window.__lastApply.report && !window.__lastApply.error",
            timeout=120_000,
        )
        report_ui = page.evaluate("window.__lastApply.report")
        assert "watertight" in report_ui

        stl_tok = page.evaluate("window.__lastApply.tokens.result_stl")
        req = urllib.request.Request(
            f"{url}api/result_stl?token={stl_tok}",
            headers={"Host": host},
        )
        viewer_stl = urllib.request.urlopen(req, timeout=60).read()
        browser.close()

    apply_change(stl, doc, cli_out)
    assert viewer_stl == (cli_out / "out.stl").read_bytes()


@pytest.mark.timeout(120)
def test_right_drag_orbits_left_drag_selects(viewer_url):
    url, _stl, _tmp = viewer_url
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(url)
        page.wait_for_function("window.__viewerReady === true", timeout=60_000)
        b = page.locator('[data-testid="viewport-canvas"]').bounding_box()
        page.mouse.move(b["x"] + 200, b["y"] + 200)
        page.mouse.down(button="right")
        page.mouse.move(b["x"] + 360, b["y"] + 260)
        page.mouse.up(button="right")
        assert page.locator('[data-testid="sel-count"]').inner_text() == "0"
        _box_select(page, b, margin=0.28)
        page.wait_for_function(
            "() => parseInt(document.querySelector('[data-testid=\"sel-count\"]').textContent, 10) > 0",
            timeout=15_000,
        )
        browser.close()


@pytest.mark.timeout(120)
def test_front_facing_gpu_toggle_changes_count(viewer_url):
    url, _stl, _tmp = viewer_url
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(url)
        page.wait_for_function("window.__viewerReady === true", timeout=60_000)
        page.evaluate("() => { window.__gpuBoxThreshold = 0; }")
        b = page.locator('[data-testid="viewport-canvas"]').bounding_box()
        page.locator("#front-facing").check()
        _box_select(page, b, margin=0.25)
        n_front = int(page.locator('[data-testid="sel-count"]').inner_text())
        page.click("#btn-clear")
        page.locator("#front-facing").uncheck()
        _box_select(page, b, margin=0.25)
        n_all = int(page.locator('[data-testid="sel-count"]').inner_text())
        browser.close()
    assert n_all >= n_front
    assert n_front > 0