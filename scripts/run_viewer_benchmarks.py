#!/usr/bin/env python3
"""Headless Playwright benchmarks with per-stage viewer timings."""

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


def _write_mesh(tris: int, path: Path, *, near: bool = False) -> int:
    from fixtures.mesh_generators import subdivided_sphere, subdivided_sphere_near

    m = subdivided_sphere_near(tris) if near else subdivided_sphere(tris)
    m.export(path)
    return len(m.faces)


def _wait_url(url: str, proc: subprocess.Popen[str], timeout: float = 600) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc.poll() is not None:
            raise RuntimeError("viewer exited early")
        try:
            urllib.request.urlopen(url, timeout=2)
            return
        except Exception:
            time.sleep(0.25)
    proc.kill()
    raise TimeoutError(url)


def run_case(label: str, tris: int, port: int, *, near: bool, quick: bool) -> dict:
    heavy = tris >= 1_500_000
    if quick and heavy:
        return {"label": label, "target_tris": tris, "skipped": True}

    with tempfile.TemporaryDirectory() as td:
        stl = Path(td) / "mesh.stl"
        actual = _write_mesh(tris, stl, near=near)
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
            t_server = time.perf_counter()
            _wait_url(url, proc, timeout=900 if heavy else 120)
            server_ready_ms = (time.perf_counter() - t_server) * 1000

            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1280, "height": 720})
                page.set_default_timeout(900_000)
                t_nav = time.perf_counter()
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_function("window.__viewerReady === true", timeout=900_000)
                nav_ms = (time.perf_counter() - t_nav) * 1000
                profile = page.evaluate("() => window.__profile || {}")
                page.evaluate("() => { window.__skipWallHover = true; }")

                box = page.locator('[data-testid="viewport-canvas"]').bounding_box()
                x0, y0 = box["x"] + 40, box["y"] + 40
                x1, y1 = box["x"] + box["width"] - 40, box["y"] + box["height"] - 40
                page.mouse.move(x0, y0)
                page.mouse.down()
                page.mouse.move(x1, y1)
                page.mouse.up()
                page.wait_for_function(
                    "() => (window.__lastReleaseToPaintMs || 0) > 0",
                    timeout=120_000,
                )
                sel = page.evaluate(
                    """() => ({
                      compute: window.__lastBoxSelectComputeMs || 0,
                      highlight: window.__lastSelectionHighlightMs || 0,
                      release_to_count_ms: window.__lastReleaseToCountMs || 0,
                      release_to_paint_ms: window.__lastReleaseToPaintMs || 0,
                    })"""
                )

                for i in range(5):
                    hx = box["x"] + box["width"] * (0.25 + i * 0.1)
                    page.mouse.move(hx, box["y"] + box["height"] * 0.5)
                    page.wait_for_timeout(25)
                hover_med = page.evaluate(
                    """() => {
                      const s = window.__hoverSamples || [];
                      if (!s.length) return window.__lastHoverPickMs || 0;
                      const t = [...s].sort((a,b)=>a-b);
                      return t[Math.floor(t.length/2)];
                    }"""
                )

                orbit_frames = page.evaluate(
                    """() => {
                      const out = [];
                      for (let i = 0; i < 30; i++) {
                        out.push(window.__orbitStep() || 0);
                      }
                      return out;
                    }"""
                )
                orbit_med = sorted(orbit_frames)[len(orbit_frames) // 2]
                browser.close()
        finally:
            proc.terminate()
            proc.wait(timeout=30)

    return {
        "label": label,
        "target_tris": tris,
        "actual_tris": actual,
        "server_ready_ms": round(server_ready_ms, 1),
        "nav_until_ready_ms": round(nav_ms, 1),
        "fetch_ms": round(float(profile.get("fetchMs", 0)), 2),
        "parse_ms": round(float(profile.get("parseMs", 0)), 2),
        "bvh_ms": round(float(profile.get("bvhMs", 0)), 2),
        "gpu_upload_ms": round(float(profile.get("gpuUploadMs", 0)), 2),
        "first_frame_ms": profile.get("firstFrameMs", 0),
        "selection_compute_ms": round(float(sel["compute"]), 2),
        "selection_highlight_ms": round(float(sel["highlight"]), 2),
        "release_to_count_ms": round(float(sel["release_to_count_ms"]), 2),
        "release_to_paint_ms": round(float(sel["release_to_paint_ms"]), 2),
        "hover_pick_median_ms": round(float(hover_med), 3),
        "orbit_frame_median_ms": round(float(orbit_med), 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("-o", "--output", default=str(REPO / "docs" / "viewer_benchmarks_report.json"))
    args = parser.parse_args()

    cases = [
        ("20k", 20_000, False),
        ("327k", 327_680, False),
        ("~2M", 2_000_000, True),
        ("5.24M", 5_242_880, False),
    ]
    rows = []
    port = 19300
    for label, tris, near in cases:
        port += 1
        print(f"benchmark {label} ({tris})...", flush=True)
        rows.append(run_case(label, tris, port, near=near, quick=args.quick))

    out = Path(args.output)
    out.write_text(json.dumps({"cases": rows}, indent=2), encoding="utf-8")
    print(json.dumps(rows, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())