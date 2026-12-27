# Point-change viewer benchmarks

Procedural icosphere meshes only (no third-party STLs). **Software-rendered** headless Chromium on this Linux agent VM (`machine` + optional `host_note` in JSON). GPU timings on Miguel's Mac: [`docs/mac_gpu_timing.md`](mac_gpu_timing.md).

```bash
cd viewer && npm ci && npm run build
uv sync --group dev
uv run playwright install chromium
uv run python scripts/run_viewer_benchmarks.py
uv run python scripts/viewer_parse_microbench.py
```

Defaults: **median of 5** full page loads per mesh size. Each load measures **manual** Playwright box-drag `release_to_count_ms` (no drain) beside **bench** medians from `measureSelectionSamples` (`drainGpuIdle` = 1px `readPixels` only, **before** orbit). Target: bench ≤ **1.5×** manual at 327k and ~2M.

CI uses `--quick` (skips 5.24M).

## End-to-end viewer stages (software rendering)

`nav_until_ready_ms` is browser goto until `__viewerReady`. Load stages from `window.__profile`: **fetch**, **parse**, **bvh_ms**, **gpu_upload_ms**, **first_frame_ms**.

| Label | Actual tris | Nav ready | Fetch | BVH | First frame | Manual rel→count | Bench rel→count | Bench rel→paint | Orbit med |
|-------|-------------|-----------|-------|-----|-------------|------------------|-----------------|-----------------|-----------|
| 20k | 20,480 | 927 ms | 72 ms | 51 ms | 87 ms | 150 ms | 14 ms | 130 ms | 155 ms |
| 327k | 327,680 | 6921 ms | 971 ms | 415 ms | 322 ms | 588 ms | 584 ms | 2200 ms | 1734 ms |
| ~2M | 2,000,000 | 38602 ms | 3702 ms | 1947 ms | 792 ms | 2302 ms | 2346 ms | 10211 ms | 8138 ms |
| 5.24M | 5,242,880 | 52654 ms | 8534 ms | 3708 ms | 2060 ms | 1458 ms | 1416 ms | 6449 ms | 4927 ms |

From `docs/viewer_benchmarks_report.json` (5 run medians × 5 selection samples). **This host** had elevated load during the capture (`host_note` in JSON); absolute ms differ from the verifier row below. **Verifier reference** (software render medians): manual/bench release→count / release→paint — 20k **16 / 39**; 327k **39 / 140**; ~2M **150 / 723**; 5.24M **381 / 1,771 ms**.

Orbit uses `__orbitStep` rotation, not wheel zoom.

## Floor microbenchmarks (Python)

`scripts/viewer_parse_microbench.py` — see script output for STL→PCM times.

## Mac GPU capture

[`docs/mac_gpu_timing.md`](mac_gpu_timing.md): `?bench=1` reports `selection_manual_drag` and `selection_bench` side by side in the downloaded JSON.