"""Bench selection phase order and ?bench=1 vs manual drag timing."""

from __future__ import annotations

import pytest
from fixtures.mesh_generators import subdivided_sphere, subdivided_sphere_near
from playwright.sync_api import Page, sync_playwright

from agent_cad_library.point_change.viewer_server import serve_viewer_background

BENCH_SEL_END = "bench_selection_samples_end"
BENCH_SEL_START = "bench_selection_samples_start"
ORBIT_START = "orbit_start"


def assert_selection_before_orbit(phases: list[str]) -> None:
    sel_end = phases.index(BENCH_SEL_END)
    orb_start = phases.index(ORBIT_START)
    assert sel_end < orb_start, phases


def _manual_drag_median(page: Page, *, samples: int = 5, wait_ms: int = 120_000) -> float:
    box = page.locator('[data-testid="viewport-canvas"]').bounding_box()
    x0, y0 = box["x"] + 40, box["y"] + 40
    x1, y1 = box["x"] + box["width"] - 40, box["y"] + box["height"] - 40
    counts: list[float] = []
    for _ in range(samples):
        page.mouse.move(x0, y0)
        page.mouse.down()
        page.mouse.move(x1, y1)
        page.mouse.up()
        page.wait_for_function(
            "() => (window.__lastReleaseToPaintMs || 0) > 0",
            timeout=wait_ms,
        )
        counts.append(float(page.evaluate("() => window.__lastReleaseToCountMs || 0")))
        page.locator("#btn-clear").click()
    counts.sort()
    return counts[len(counts) // 2]


@pytest.mark.timeout(240)
def test_bench_selection_within_1_5x_manual_drag_327k(tmp_path):
    stl = tmp_path / "s.stl"
    subdivided_sphere(327_680).export(stl)
    server, _state, url = serve_viewer_background(stl, port=0)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.set_default_timeout(120_000)
            page.goto(url)
            page.wait_for_function("window.__viewerReady === true", timeout=120_000)
            manual_med = _manual_drag_median(page)
            report = page.evaluate(
                """async () => {
                  const report = await window.runClientBenchmark();
                  return {
                    phases: report.bench_phase_log,
                    benchCount: report.selection_bench.release_to_count_ms,
                    manualDragCount: report.selection_manual_drag.release_to_count_ms,
                  };
                }"""
            )
            browser.close()
    finally:
        server.shutdown()
    assert_selection_before_orbit(report["phases"])
    assert report["benchCount"] <= manual_med * 1.5 + 1
    assert report["benchCount"] <= report["manualDragCount"] * 1.5 + 1


@pytest.mark.timeout(3600)
def test_bench_selection_within_1_5x_manual_drag_2m(tmp_path):
    stl = tmp_path / "m.stl"
    subdivided_sphere_near(2_000_000).export(stl)
    server, _state, url = serve_viewer_background(stl, port=0)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.set_default_timeout(900_000)
            page.goto(url)
            page.wait_for_function("window.__viewerReady === true", timeout=900_000)
            manual_med = _manual_drag_median(page, samples=3, wait_ms=600_000)
            report = page.evaluate(
                """async () => {
                  const report = await window.runClientBenchmark();
                  return {
                    phases: report.bench_phase_log,
                    benchCount: report.selection_bench.release_to_count_ms,
                    manualDragCount: report.selection_manual_drag.release_to_count_ms,
                  };
                }"""
            )
            browser.close()
    finally:
        server.shutdown()
    assert_selection_before_orbit(report["phases"])
    assert report["benchCount"] <= manual_med * 1.5 + 1
    assert report["benchCount"] <= report["manualDragCount"] * 1.5 + 1


def test_phase_order_mutant_log_fails_assertion():
    phases = [ORBIT_START, "orbit_end", BENCH_SEL_START, BENCH_SEL_END]
    with pytest.raises(AssertionError):
        assert_selection_before_orbit(phases)


@pytest.mark.timeout(240)
def test_run_client_benchmark_mutant_order_fails_phase_check(tmp_path):
    stl = tmp_path / "s.stl"
    subdivided_sphere(327_680).export(stl)
    server, _state, url = serve_viewer_background(stl, port=0)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            page.set_default_timeout(120_000)
            page.goto(url)
            page.wait_for_function("window.__viewerReady === true", timeout=120_000)
            phases = page.evaluate(
                """async () => {
                  const report = await window.runClientBenchmark({ selectionBeforeOrbit: false });
                  return report.bench_phase_log;
                }"""
            )
            browser.close()
    finally:
        server.shutdown()
    with pytest.raises(AssertionError):
        assert_selection_before_orbit(phases)