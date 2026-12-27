# Point-change viewer benchmarks

Procedural icosphere meshes only (no third-party STLs). **Software-rendered** headless Chromium on this Linux agent VM (`machine` + optional `host_note` in JSON). GPU timings on Miguel's Mac: [`docs/mac_gpu_timing.md`](mac_gpu_timing.md).

```bash
cd viewer && npm ci && npm run build
uv sync --group dev
uv run playwright install chromium
uv run python scripts/run_viewer_benchmarks.py
uv run python scripts/viewer_parse_microbench.py
```

Defaults: **median of 5** full page loads per mesh size. Each load measures a **Playwright mouse-drag** `release_to_count_ms` beside **bench** medians from `measureSelectionSamples` (GPU settled with a 1px `readPixels` fence, **before** orbit). Target: bench ≤ **1.5×** drag at 327k and ~2M.

CI uses `--quick` (skips 5.24M).

## End-to-end viewer stages (software rendering)

`nav_until_ready_ms` is browser goto until `__viewerReady`. Load stages from `window.__profile`: **fetch**, **parse**, **bvh_ms**, **gpu_upload_ms**, **first_frame_ms**.

| Label | Actual tris | Nav ready | Fetch | BVH | First frame | Drag rel→count | Bench rel→count | Bench rel→paint | Orbit med |
|-------|-------------|-----------|-------|-----|-------------|------------------|-----------------|-----------------|-----------|
| 20k | 20,480 | 546 ms | 86 ms | 27 ms | 30 ms | 46 ms | 8 ms | 47 ms | 43 ms |
| 327k | 327,680 | 5904 ms | 2000 ms | 183 ms | 77 ms | 91 ms | 85 ms | 390 ms | 290 ms |
| ~2M | 2,000,000 | 50952 ms | 19296 ms | 1350 ms | 265 ms | 436 ms | 428 ms | 2144 ms | 1811 ms |
| 5.24M | 5,242,880 | 140683 ms | 61220 ms | 3827 ms | 569 ms | 979 ms | 1063 ms | 5322 ms | 4292 ms |

From `docs/viewer_benchmarks_report.json` (5 run medians × 5 selection samples). **This host** had elevated load during the capture (`host_note` in JSON); absolute ms differ from the verifier row below. **Verifier reference** (software-render **drag** medians only): release→count / release→paint — 20k **16 / 39**; 327k **39 / 140**; ~2M **150 / 723**; 5.24M **381 / 1,771 ms**.

The previous committed 5.24M row (1,458 / 1,416 ms) was faster than ~2M (2,302 / 2,346 ms) because that ~2M capture included cold GPU picks and post-highlight `readPixels` stalls. After warmup and settle, the regenerated medians put 5.24M above ~2M, as triangle count and viewport readback predict.

Orbit uses `__orbitStep` rotation, not wheel zoom.

## Floor microbenchmarks (Python)

`scripts/viewer_parse_microbench.py` — see script output for STL→PCM times.

## Mac GPU capture

[`docs/mac_gpu_timing.md`](mac_gpu_timing.md): `?bench=1` reports `selection_programmatic` (scripted box-select) and `selection_bench` side by side in the downloaded JSON.