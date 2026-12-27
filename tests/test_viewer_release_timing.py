"""Box-select release_to_count vs release_to_paint timings."""

from __future__ import annotations

import subprocess
import time
import urllib.request

import pytest
from fixtures.mesh_generators import bottle_opener_like
from playwright.sync_api import sync_playwright


@pytest.mark.timeout(120)
def test_release_to_paint_after_count(tmp_path):
    stl = tmp_path / "m.stl"
    bottle_opener_like().export(stl)
    proc = subprocess.Popen(
        ["uv", "run", "point-change", "view", str(stl), "--port", "18801", "--host", "127.0.0.1"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = "http://127.0.0.1:18801/"
    try:
        for _ in range(60):
            if proc.poll() is not None:
                pytest.fail("viewer exited")
            try:
                urllib.request.urlopen(url, timeout=1)
                break
            except Exception:
                time.sleep(0.2)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.goto(url)
            page.wait_for_function("window.__viewerReady === true", timeout=60_000)
            box = page.locator('[data-testid="viewport-canvas"]').bounding_box()
            x0, y0 = box["x"] + 50, box["y"] + 50
            x1, y1 = box["x"] + box["width"] - 50, box["y"] + box["height"] - 50
            page.mouse.move(x0, y0)
            page.mouse.down()
            page.mouse.move(x1, y1)
            page.mouse.up()
            page.wait_for_function("() => (window.__lastReleaseToPaintMs || 0) > 0", timeout=30_000)
            t = page.evaluate(
                """() => ({
                  count: window.__lastReleaseToCountMs,
                  paint: window.__lastReleaseToPaintMs,
                  highlight: window.__lastSelectionHighlightMs,
                })"""
            )
            browser.close()
        assert t["paint"] >= t["count"]
        assert t["count"] >= t["highlight"]
    finally:
        proc.terminate()
        proc.wait(timeout=10)