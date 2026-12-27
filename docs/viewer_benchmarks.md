# Point-change viewer benchmarks

Procedural icosphere meshes only. Build the viewer, then run:

```bash
cd viewer && npm ci && npm run build
uv sync --group dev
uv run playwright install chromium
uv run python scripts/run_viewer_benchmarks.py
uv run python scripts/viewer_parse_microbench.py
```

CI uses `--quick` (skips 5.24M). GPU timings on your Mac may differ from headless Chromium on Linux.

## End-to-end viewer stages (headless Chromium)

Labels use **actual** triangle counts. Rows marked `~2M` target about two million triangles (not the old 5.24M row mislabeled as 2M).

| Label | Actual tris | Nav until ready (ms) | Fetch | Parse | BVH | GPU upload | First frame | Sel. compute | Sel. highlight | Sel. visible | Hover pick | Orbit frame (median) |
|-------|-------------|----------------------|-------|-------|-----|------------|-------------|--------------|----------------|--------------|------------|----------------------|
| 20k | 20,480 | see JSON | | | | | | | | | | |
| 327k | 327,680 | | | | | | | | | | | |
| ~2M | ~2,097,152 | | | | | | | | | | | |
| 5.24M | 5,242,880 | | | | | | | | | | | |

Full numbers: `docs/viewer_benchmarks_report.json` (refreshed by the benchmark script).

Orbit uses **camera rotation** (`rotateLeft`), not wheel zoom.

Verifier reference on software rendering (no discrete GPU): 20k load 211 ms, selection visible 139 ms, frame 16.7 ms; 327k 1.2 s / 2.0 s / 92 ms; ~2M 7.2 s / 11.0 s / 574 ms; 5.24M 19.2 s / 27.1 s / 1.37 s. Hover pick ~0.2 ms. Box-select **compute** ~155 ms at 2M; most of "selection visible" was highlight upload (addressed with diff-only vertex color updates).

## Floor microbenchmarks (Python, same machine class)

`scripts/viewer_parse_microbench.py` isolates STL read + canonical pack and PCM unpack (no browser):

| Label | STL bytes | PCM bytes | STL to PCM (ms) | PCM unpack (ms) |
|-------|-----------|-----------|-----------------|-----------------|
| 20k | ~1 MB | ~0.98 MB | ~27 | ~0.03 |
| 327k | ~16 MB | ~15 MB | ~378 | ~0.03 |
| 2M-near | ~262 MB | ~252 MB | ~8008 | ~0.04 |

At multi-million triangles, **STL parse + canonicalize** is a hard floor before the browser runs. **GPU buffer upload** scales with PCM bytes; **BVH build** scales O(n log n). **Hover** stays BVH-limited (sub-ms). **Box select** above 50k triangles uses a GPU id buffer (cost ~ pick pixels + one draw). **Selection highlight** updates only changed faces after diffing the mask.

Further gains without breaking face-id stability would need streamed LOD or wasm parse, deferred to a later PR.