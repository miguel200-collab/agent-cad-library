"""Front-facing toggle on a 327k sphere (GPU on, CPU when off)."""

from __future__ import annotations

import subprocess
import time
import urllib.request

import pytest
from fixtures.mesh_generators import subdivided_sphere
from playwright.sync_api import sync_playwright


@pytest.fixture(scope="module")
def sphere327_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("s327")
    stl = tmp / "sphere.stl"
    subdivided_sphere(327_680).export(stl)
    proc = subprocess.Popen(
        [
            "uv",
            "run",
            "point-change",
            "view",
            str(stl),
            "--port",
            "18767",
            "--host",
            "127.0.0.1",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = "http://127.0.0.1:18767/"
    for _ in range(120):
        if proc.poll() is not None:
            raise RuntimeError("viewer exited")
        try:
            urllib.request.urlopen(url, timeout=2)
            break
        except Exception:
            time.sleep(0.25)
    else:
        proc.kill()
        raise TimeoutError("viewer timeout")
    yield url
    proc.terminate()
    proc.wait(timeout=15)


def _full_box(page, b):
    x0, y0 = b["x"] + 8, b["y"] + 8
    x1, y1 = b["x"] + b["width"] - 8, b["y"] + b["height"] - 8
    page.mouse.move(x0, y0)
    page.mouse.down()
    page.mouse.move(x1, y1)
    page.mouse.up()
    page.wait_for_timeout(500)


@pytest.mark.timeout(300)
def test_front_facing_strict_on_327k_sphere(sphere327_url):
    _url = sphere327_url
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(_url)
        page.wait_for_function("window.__viewerReady === true", timeout=180_000)
        page.wait_for_function(
            """async () => {
              const i = await fetch('/api/info').then((r) => r.json());
              return i.triangle_count >= 300000;
            }""",
            timeout=180_000,
        )

        cpu_counts = page.evaluate(
            """() => {
              const rect = document.querySelector('canvas').getBoundingClientRect();
              const x0 = rect.left + 4, y0 = rect.top + 4, x1 = rect.right - 4, y1 = rect.bottom - 4;
              return {
                front: window.facesInScreenBox(x0, y0, x1, y1, true).length,
                all: window.facesInScreenBox(x0, y0, x1, y1, false).length,
              };
            }"""
        )

        page.evaluate("() => { window.__gpuBoxThreshold = 0; }")
        b = page.locator('[data-testid="viewport-canvas"]').bounding_box()
        page.locator("#front-facing").check()
        _full_box(page, b)
        n_front = int(page.locator('[data-testid="sel-count"]').inner_text())
        page.click("#btn-clear")
        page.locator("#front-facing").uncheck()
        _full_box(page, b)
        n_all = int(page.locator('[data-testid="sel-count"]').inner_text())
        browser.close()

    assert cpu_counts["all"] > cpu_counts["front"]
    assert abs(cpu_counts["front"] - 163_840) / 163_840 < 0.2
    assert abs(cpu_counts["all"] - 327_680) / 327_680 < 0.2
    assert n_all > n_front
    assert n_all >= n_front * 1.5
    assert n_all > 200_000