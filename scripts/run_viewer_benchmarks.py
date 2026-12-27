#!/usr/bin/env python3
"""Headless Playwright benchmarks for the point-change viewer."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))


def _write_mesh(tris: int, path: Path) -> int:
    from fixtures.mesh_generators import subdivided_sphere
    m = subdivided_sphere(tris)
    m.export(path)
    return len(m.faces)


def _wait_url(url: str, proc: subprocess.Popen[str], timeout: float = 120) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc.poll() is not None:
            raise RuntimeError("viewer exited early")
        try:
            urllib.request.urlopen(url, timeout=1)
            return
        except Exception:
            time.sleep(0.2)
    proc.kill()
    raise TimeoutError(url)


def run_case(tris: int, port: int, quick: bool) -> dict:
    if quick and tris > 50_000:
        return {"target_tris": tris, "skipped": True}

    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "mesh.stl"
        actual = _write_mesh(tris, stl)
        proc = subprocess.Popen(
            [
                "uv",
                "run",
                "point-change",
                "view",
                str(stl),
                "--port",
                str(port),
                "--host",
                "127.0.0.1",
            ],
            cwd=REPO,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        url = f"http://127.0.0.1:{port}/"
        try:
            _wait_url(url, proc)
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1280, "height": 720})
                page.set_default_timeout(600_000)
                t_load = time.perf_counter()
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_function("window.__viewerReady === true", timeout=600_000)
                load_ms = (time.perf_counter() - t_load) * 1000
                page.evaluate("() => { window.__skipWallHover = true; }")

                canvas = page.locator('[data-testid="viewport-canvas"]')
                box = canvas.bounding_box()
                assert box is not None
                x0, y0 = box["x"] + 40, box["y"] + 40
                x1, y1 = box["x"] + box["width"] - 40, box["y"] + box["height"] - 40
                t_box = time.perf_counter()
                page.mouse.move(x0, y0)
                page.mouse.down()
                page.mouse.move(x1, y1)
                page.mouse.up()
                page.wait_for_timeout(100)
                box_ms = float(
                    page.evaluate("() => window.__lastBoxSelectMs || 0") or 0
                ) or (time.perf_counter() - t_box) * 1000

                hover_samples = []
                for i in range(5):
                    hx = box["x"] + box["width"] * (0.3 + i * 0.08)
                    hy = box["y"] + box["height"] * 0.5
                    page.mouse.move(hx, hy)
                    page.wait_for_timeout(40)
                    hover_samples.append(
                        float(page.evaluate("() => window.__lastHoverPickMs || 0") or 0)
                    )

                for _ in range(20):
                    page.mouse.wheel(0, 30)
                    page.wait_for_timeout(16)
                orbit_frame_ms = page.evaluate(
                    "() => window.__lastFrameMs || 0"
                )

                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=15)

    return {
        "target_tris": tris,
        "actual_tris": actual,
        "load_ms": round(load_ms, 1),
        "box_select_ms": round(box_ms, 1),
        "hover_ms_median": round(sorted(hover_samples)[len(hover_samples) // 2], 2),
        "orbit_frame_ms": round(float(orbit_frame_ms), 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("-o", "--output", default=str(REPO / "docs" / "viewer_benchmarks_report.json"))
    args = parser.parse_args()

    targets = [10_000, 200_000, 2_000_000]
    rows = []
    port = 19200
    for tris in targets:
        port += 1
        print(f"benchmark {tris} tris...", flush=True)
        rows.append(run_case(tris, port, args.quick))

    out = Path(args.output)
    out.write_text(json.dumps({"cases": rows}, indent=2), encoding="utf-8")
    print(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())