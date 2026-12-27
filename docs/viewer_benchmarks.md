# Point-change viewer benchmarks

Headless Chromium drives the bundled viewer against procedural icosphere meshes (no third-party STLs). Run:

```bash
cd viewer && npm ci && npm run build
uv sync --group dev
uv run playwright install chromium
uv run python scripts/run_viewer_benchmarks.py
```

Use `--quick` to skip 200k and 2M cases in local dev and CI.

## Results (GPU box select, BVH hover)

| Target tris | Actual tris | Load (ms) | Box select (ms) | Hover pick median (ms) | Orbit frame (ms) |
|-------------|-------------|-----------|-----------------|------------------------|------------------|
| 10,000 | 20,480 | 654.5 | 563.7 | 0.5 | 75.3 |
| 200,000 | 327,680 | 3218.6 | 148.4 | 0.3 | 735.0 |
| 2,000,000 | 5,242,880 | 34204.6 | 3429.6 | 0.3 | 9033.5 |

Machine-readable copy: `docs/viewer_benchmarks_report.json`.

Box select uses a CPU worker below 50k triangles and a GPU face-id buffer above that. Hover uses `three-mesh-bvh` raycast only (wall thickness fetch is debounced and excluded from the benchmark).

## Profiling and ceiling

1. **STL parse + canonicalize (Python)** — linear in triangles; required so face ids match `point-change apply`.

2. **GPU upload + BVH build** — dominates load time at 2M (tens of seconds). Cannot be removed without losing id stability or offline delivery.

3. **GPU box select** — one render pass over the pick buffer sized to the screen rectangle, then pixel readback. Cost scales with pick pixels and fragment load, not triangle count alone. This replaced an O(n) CPU centroid loop that took ~55s at 5M triangles.

4. **Orbit frame time** — draw-heavy on multi-million triangle meshes; picking stays sub-millisecond.

Further work (LOD streaming, wasm parse) would need a separate design for canonical face ids.