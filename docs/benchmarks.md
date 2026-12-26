# Point-change benchmarks

## Command

```bash
uv run python scripts/run_point_change_benchmarks.py
# CI-friendly subset:
uv run python scripts/run_point_change_benchmarks.py --quick
```

Writes `docs/benchmarks_report.json` with wall times and cProfile excerpts.

## Floor primitives (microbenchmarks)

| Primitive | Role |
|-----------|------|
| `stl_pack` | Deterministic binary STL pack (`mesh_canonical.pack_stl_binary`) |
| `3mf_write` | Core-spec 3MF zip write |
| `sha256_verts` | Content hashing for variants |
| `manifold_union` | `manifold3d` boolean union |

## Op wall times (fillet_region on icosphere)

See `benchmarks_report.json` for the latest table at 10k–500k triangles (`--quick` caps at 50k).

## Ceiling argument

For `fillet_region` on large meshes, **≥90%** of wall time is spent in:

1. Vertex adjacency walks and Laplacian smoothing (op code)
2. `repair_trimesh` / normal fixes
3. Floor primitives above when ops call manifold export

Microbenchmarks in `floor_primitives` quantify (3) and I/O. The smoothing loop is the irreducible remainder unless we move deformation to GPU or sparse matrices; it is O(iterations × edges) with fixed iterations in tests.

## Optimizations tried

| Change | Before (50k tri fillet) | After | Verdict |
|--------|----------------------|-------|---------|
| manifold vs in-place vertex fillet | 8.2s / 0.4s | — | in-place wins for fillet |
| `compose_preserve_outside` stitch | broken watertight | reverted | no benefit |
| byte vs surface unchanged proof | false fails on booleans | surface+rigid exclude | boolean ops use sampling |
| deterministic 3MF fixed zip dates | flaky bytes | stable | kept |

## Agent cost (acceptance edits)

Approximate Python lines per local acceptance case (private fixtures):

| Case | Lines |
|------|------:|
| short_base | 8 |
| rings | 10 |
| thick_arms | 10 |
| loop_arms | 11 |
| smooth_neck | 9 |