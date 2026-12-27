# Point-change viewer benchmarks

Procedural icosphere meshes only (no third-party STLs). **Software-rendered** headless Chromium on Linux CI hardware; GPU timings on Miguel's Mac are manual ([`docs/mac_gpu_timing.md`](mac_gpu_timing.md)).

```bash
cd viewer && npm ci && npm run build
uv sync --group dev
uv run playwright install chromium
uv run python scripts/run_viewer_benchmarks.py
uv run python scripts/viewer_parse_microbench.py
```

Defaults: **median of 5** full page loads per mesh size; each load records the **median of 5** box-select samples (GPU drained, **before** the orbit stress loop). `docs/viewer_benchmarks_report.json` includes `machine`, `runs_median_of`, and `selection_samples_per_run`.

CI uses `--quick` (skips 5.24M) but keeps the same repeat counts.

## End-to-end viewer stages (software rendering)

`nav_until_ready_ms` is browser goto until `__viewerReady`. Split timings from `window.__profile` after mesh load: **fetch**, **parse**, **bvh_ms**, **gpu_upload_ms** (mesh colors + scene attach, not BVH), **first_frame_ms**.

Box-select release timings: **release_to_count_ms** (mouseup through count DOM update, including compute) and **release_to_paint_ms** (double `requestAnimationFrame` after highlight). Reported values are medians of 5 in-page samples per benchmark run, then medians across 5 runs (see JSON).

| Label | Actual tris | Nav ready (ms) | Fetch | Parse | BVH | GPU upload | First frame | Sel. compute | Sel. highlight | Release→count | Release→paint | Hover | Orbit (med) |
|-------|-------------|----------------|-------|-------|-----|------------|-------------|--------------|----------------|---------------|---------------|-------|-------------|
| 20k | 20,480 | 1244 | 109 | 0.1 | 62 | 18 | 67 | 182 | 0.3 | 183 | 286 | 0.4 | 110 |
| 327k | 327,680 | 6191 | 678 | 0.1 | 279 | 60 | 183 | 1509 | 4 | 1524 | 2809 | 0.5 | 1189 |
| ~2M | 2,000,000 | 37591 | 3715 | 0.1 | 1640 | 340 | 757 | 9965 | 26 | 10016 | 17335 | 0.5 | 7417 |
| 5.24M | 5,242,880 | 76691 | 10053 | 0.2 | 4214 | 900 | 2434 | 20948 | 57 | 21021 | 37909 | 0.5 | 15577 |

Source: `docs/viewer_benchmarks_report.json` (this host: 5 runs × 5 selection samples, medians).

**Verifier reference** (software render, medians): release→count / release→paint — 20k **16 / 39 ms**; 327k **39 / 140 ms**; ~2M **150 / 723 ms**; 5.24M **381 / 1,771 ms**. Absolute numbers vary by machine and Chromium build.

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