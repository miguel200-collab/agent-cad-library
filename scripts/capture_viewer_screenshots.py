#!/usr/bin/env python3
"""Capture viewer UI screenshots for PR evidence."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = Path("/opt/cursor/artifacts")
sys.path.insert(0, str(REPO / "tests"))


def main() -> int:
    from fixtures.mesh_generators import bottle_opener_like

    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "mesh.stl"
        bottle_opener_like().export(stl)
        proc = subprocess.Popen(
            ["uv", "run", "point-change", "view", str(stl), "--port", "18888"],
            cwd=REPO,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        url = "http://127.0.0.1:18888/"
        try:
            for _ in range(80):
                if proc.poll() is not None:
                    return 1
                try:
                    urllib.request.urlopen(url, timeout=1)
                    break
                except Exception:
                    time.sleep(0.2)
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1400, "height": 900})
                page.goto(url)
                page.wait_for_function("window.__viewerReady === true", timeout=60_000)
                page.screenshot(path=str(OUT / "viewer_initial.png"), full_page=True)

                box = page.locator('[data-testid="viewport-canvas"]').bounding_box()
                x0, y0 = box["x"] + 300, box["y"] + 200
                x1, y1 = box["x"] + 700, box["y"] + 550
                page.mouse.move(x0, y0)
                page.mouse.down()
                page.mouse.move(x1, y1)
                page.mouse.up()
                page.screenshot(path=str(OUT / "viewer_box_select.png"))

                page.mouse.move(box["x"] + 500, box["y"] + 400)
                page.wait_for_timeout(500)
                page.screenshot(path=str(OUT / "viewer_hover.png"))

                page.select_option('[data-testid="op-select"]', "local_offset")
                page.screenshot(path=str(OUT / "viewer_sliders.png"))

                page.click('[data-testid="btn-apply"]')
                page.wait_for_selector('[data-testid="report-panel"]:not(.hidden)', timeout=120_000)
                page.screenshot(path=str(OUT / "viewer_ghost_report.png"), full_page=True)

                page.click("#btn-branch")
                page.wait_for_timeout(200)
                page.screenshot(path=str(OUT / "viewer_variant_tree.png"), full_page=True)
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=10)
    print("screenshots in", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())