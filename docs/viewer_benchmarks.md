# Point-change viewer benchmarks

Procedural icosphere meshes only (no third-party STLs). **Software-rendered** headless Chromium on Linux CI hardware; GPU timings on Miguel's Mac are still manual ([`docs/mac_gpu_timing.md`](mac_gpu_timing.md)).

```bash
cd viewer && npm ci && npm run build
uv sync --group dev
uv run playwright install chromium
uv run python scripts/run_viewer_benchmarks.py
uv run python scripts/viewer_parse_microbench.py
```

CI uses `--quick` (skips 5.24M).

## End-to-end viewer stages (software rendering)

`nav_until_ready_ms` is browser goto until `__viewerReady`. Split timings from `window.__profile` after mesh load: **fetch**, **parse**, **bvh_ms**, **gpu_upload_ms** (mesh colors + scene attach, not BVH), **first_frame_ms**.

Box-select release timings (mouseup on drag): **release_to_count_ms** includes GPU/CPU face-id compute plus counter DOM update; **release_to_paint_ms** waits for double `requestAnimationFrame` after the highlight mesh update. **Sel. highlight** is the `setSelectedFaces` attribute pass only (counted once).

| Label | Actual tris | Nav ready (ms) | Fetch | Parse | BVH | GPU upload | First frame | Sel. compute | Sel. highlight | Release→count | Release→paint | Hover | Orbit (med) |
|-------|-------------|----------------|-------|-------|-----|------------|-------------|--------------|----------------|---------------|---------------|-------|-------------|
| 20k | 20,480 | 1102 | 97 | 0.1 | 45 | 19 | 74 | 574 | 5 | 583 | 699 | 0.9 | 60 |
| 327k | 327,680 | 6214 | 726 | 0.1 | 463 | 82 | 190 | 404 | 6 | 421 | 1363 | 0.9 | 1119 |
| ~2M | 2,000,000 | 22972 | 3276 | 0.2 | 1444 | 315 | 709 | 1200 | 36 | 1244 | 7592 | 0.8 | 2606 |
| 5.24M | 5,242,880 | 48301 | 8066 | 0.0 | 3527 | 686 | 2015 | 1810 | 43 | 1867 | 11205 | 1.0 | 14836 |

Source: `docs/viewer_benchmarks_report.json`.

**Verifier reference** (same buckets, software render on verifier host): ~2M **release→count / release→paint** ≈ **195 / 800 ms**; 5.24M ≈ **402 / 1,795 ms**. Absolute numbers vary by CPU/GPU and Chromium build.

Orbit uses camera `__orbitStep` rotation, not wheel zoom.

## Floor microbenchmarks (Python)

`scripts/viewer_parse_microbench.py` (STL read + canonicalize + PCM pack):

| Label | Actual tris | STL→PCM (ms) |
|-------|-------------|--------------|
| 20k | 20,480 | ~27 |
| 327k | 327,680 | ~378 |
| ~2M | 2,000,000 | see script output |
| 5.24M | 5,242,880 | see script output |

## Mac GPU capture

See [`docs/mac_gpu_timing.md`](mac_gpu_timing.md): open `http://127.0.0.1:<port>/?bench=1` or `await window.runClientBenchmark()` in the console; paste `bench_meshes/results/mac_2m.json` and `mac_5_24m.json` back into the PR.