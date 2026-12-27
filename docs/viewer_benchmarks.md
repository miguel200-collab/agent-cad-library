# Point-change viewer benchmarks

Procedural icosphere meshes only (no third-party STLs). **Software-rendered** headless Chromium on Linux CI hardware; GPU timings on Miguel's Mac are still manual.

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

| Label | Actual tris | Nav ready (ms) | Fetch | Parse | BVH | GPU upload | First frame | Sel. compute | Sel. highlight | Sel. visible | Hover | Orbit (med) |
|-------|-------------|----------------|-------|-------|-----|------------|-------------|--------------|----------------|--------------|-------|-------------|
| 20k | 20,480 | 697 | 55 | 0.1 | 44 | 7 | 41 | 0 | 0 | 0 | 0.3 | 52 |
| 327k | 327,680 | 3513 | 672 | 0.1 | 159 | 52 | 114 | 216 | 6 | 20 | 0.9 | 444 |
| ~2M | 2,000,000 | 16324 | 3563 | 0 | 1289 | 346 | 979 | 820 | 17 | 41 | 1.2 | 3397 |
| 5.24M | 5,242,880 | 69295 | 8062 | 0.1 | 4090 | 906 | 2131 | 1655 | 40 | 92 | 1.7 | 5885 |

Source: `docs/viewer_benchmarks_report.json`.

Verifier reference (~1,999,072 tris, software render): fetch 1532 ms, BVH 642 ms, upload 941 ms, first frame 286 ms. Same buckets; absolute numbers vary by host.

Orbit uses camera `__orbitStep` rotation, not wheel zoom.

## Floor microbenchmarks (Python)

`scripts/viewer_parse_microbench.py` (STL read + canonicalize + PCM pack):

| Label | Actual tris | STL→PCM (ms) |
|-------|-------------|--------------|
| 20k | 20,480 | ~27 |
| 327k | 327,680 | ~378 |
| ~2M | ~2,000,000 | see script output |

`~2M` meshes use `fast-simplification` decimation when uniform subdiv overshoots.

## Ceilings

- **Parse/fetch (Python + HTTP):** scales with STL/PCM bytes (microbench).
- **BVH + GPU upload + first frame:** reported separately in the table above.
- **Box select:** GPU id-buffer when front-facing on; CPU frustum when off (occluded faces).
- **Selection highlight:** diff-only vertex colors (milliseconds at 2M in table).
- **Hover:** BVH raycast sub-ms.