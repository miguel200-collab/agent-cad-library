"""Bench selection phase order and ?bench=1 vs real mouse-drag timing."""

from __future__ import annotations

import statistics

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


def _drag_once(page: Page, *, wait_ms: int) -> float:
    box = page.locator('[data-testid="viewport-canvas"]').bounding_box()
    x0, y0 = box["x"] + 40, box["y"] + 40
    x1, y1 = box["x"] + box["width"] - 40, box["y"] + box["height"] - 40
    page.evaluate("() => { window.__lastReleaseToCountMs = 0; window.__lastReleaseToPaintMs = 0; }")
    page.mouse.move(x0, y0)
    page.mouse.down()
    page.mouse.move(x1, y1)
    page.mouse.up()
    page.wait_for_function(
        "() => (window.__lastReleaseToPaintMs || 0) > 0",
        timeout=wait_ms,
    )
    return float(page.evaluate("() => window.__lastReleaseToCountMs || 0"))


def _bench_once(page: Page) -> float:
    return float(
        page.evaluate(
            """async () => {
              await window.runBoxSelectBenchmarkSample();
              return window.__lastReleaseToCountMs || 0;
            }"""
        )
    )


def _clear_and_settle(page: Page) -> None:
    page.evaluate(
        """() => {
          document.getElementById('btn-clear').click();
          window.settleSelectionGpu();
        }"""
    )


def interleaved_bench_vs_drag(page: Page, *, samples: int, wait_ms: int) -> tuple[float, float]:
    """One uncounted warmup, then alternate bench and real drag samples."""
    _drag_once(page, wait_ms=wait_ms)
    _clear_and_settle(page)
    bench: list[float] = []
    drag: list[float] = []
    for _ in range(samples):
        bench.append(_bench_once(page))
        _clear_and_settle(page)
        drag.append(_drag_once(page, wait_ms=wait_ms))
        _clear_and_settle(page)
    return statistics.median(bench), statistics.median(drag)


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
            bench_med, drag_med = interleaved_bench_vs_drag(page, samples=9, wait_ms=120_000)
            phases = page.evaluate(
                """async () => {
                  const report = await window.runClientBenchmark();
                  return report.bench_phase_log;
                }"""
            )
            browser.close()
    finally:
        server.shutdown()
    assert_selection_before_orbit(phases)
    assert bench_med <= drag_med * 1.5 + 1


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
            bench_med, drag_med = interleaved_bench_vs_drag(page, samples=9, wait_ms=600_000)
            phases = page.evaluate(
                """async () => {
                  const report = await window.runClientBenchmark();
                  return report.bench_phase_log;
                }"""
            )
            browser.close()
    finally:
        server.shutdown()
    assert_selection_before_orbit(phases)
    ratio = bench_med / drag_med if drag_med else float("inf")
    print(
        f"2M interleaved medians: bench={bench_med:.1f} drag={drag_med:.1f} "
        f"ratio={ratio:.3f} limit={drag_med * 1.5 + 1:.1f}"
    )
    assert bench_med <= drag_med * 1.5 + 1, (bench_med, drag_med, ratio)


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