#!/usr/bin/env python3
"""Short Playwright screen recording of the viewer."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = Path("/opt/cursor/artifacts/viewer_demo.webm")
sys.path.insert(0, str(REPO / "tests"))


def main() -> int:
    from fixtures.mesh_generators import bottle_opener_like

    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "mesh.stl"
        bottle_opener_like().export(stl)
        proc = subprocess.Popen(
            ["uv", "run", "point-change", "view", str(stl), "--port", "18890"],
            cwd=REPO,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        url = "http://127.0.0.1:18890/"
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
                context = browser.new_context(
                    viewport={"width": 1280, "height": 720},
                    record_video_dir=str(Path(td)),
                )
                page = context.new_page()
                page.goto(url)
                page.wait_for_function("window.__viewerReady === true", timeout=60_000)
                box = page.locator('[data-testid="viewport-canvas"]').bounding_box()
                page.mouse.move(box["x"] + 400, box["y"] + 250)
                page.mouse.down()
                page.mouse.move(box["x"] + 600, box["y"] + 450)
                page.mouse.up()
                page.select_option('[data-testid="op-select"]', "local_offset")
                page.click('[data-testid="btn-apply"]')
                page.wait_for_timeout(3000)
                context.close()
                browser.close()
                vids = list(Path(td).glob("**/*.webm"))
                if vids:
                    shutil.copy(vids[0], OUT)
                    print(OUT)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())