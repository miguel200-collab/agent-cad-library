"""Selection benchmark runs before orbit load; medians match idle samples at 327k."""

from __future__ import annotations

import subprocess
import tempfile
import time
import urllib.request

import pytest
from fixtures.mesh_generators import subdivided_sphere
from playwright.sync_api import sync_playwright


@pytest.mark.timeout(180)
def test_bench_selection_median_within_2x_idle_327k():
    with tempfile.TemporaryDirectory() as td:
        stl = f"{td}/s.stl"
        subdivided_sphere(327_680).export(stl)
        proc = subprocess.Popen(
            ["uv", "run", "point-change", "view", stl, "--port", "18810", "--host", "127.0.0.1"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        url = "http://127.0.0.1:18810/"
        try:
            for _ in range(80):
                if proc.poll() is not None:
                    pytest.fail("viewer exited")
                try:
                    urllib.request.urlopen(url, timeout=1)
                    break
                except Exception:
                    time.sleep(0.25)
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1280, "height": 720})
                page.goto(url)
                page.wait_for_function("window.__viewerReady === true", timeout=120_000)
                timings = page.evaluate(
                    """async () => {
                      await window.drainGpuIdle();
                      document.getElementById('btn-clear').click();
                      await window.runBoxSelectBenchmarkSample();
                      const idleCount = window.__lastReleaseToCountMs;
                      const idlePaint = window.__lastReleaseToPaintMs;
                      const medians = await window.measureSelectionSamples(5);
                      const report = await window.runClientBenchmark();
                      return {
                        idleCount,
                        idlePaint,
                        medians,
                        benchCount: report.selection.release_to_count_ms,
                        benchPaint: report.selection.release_to_paint_ms,
                      };
                    }"""
                )
                browser.close()
            assert timings["medians"]["release_to_count_ms"] <= timings["idleCount"] * 2 + 1
            assert timings["benchCount"] <= timings["idleCount"] * 2 + 1
            assert timings["medians"]["release_to_paint_ms"] <= timings["idlePaint"] * 2 + 1
            assert timings["benchPaint"] <= timings["idlePaint"] * 2 + 1
        finally:
            proc.terminate()
            proc.wait(timeout=15)