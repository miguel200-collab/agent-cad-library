# Point-change benchmarks

## Command

```bash
uv run python scripts/run_point_change_benchmarks.py
# CI-friendly subset:
uv run python scripts/run_point_change_benchmarks.py --quick
```

The script writes `docs/benchmarks_report.json`. Each timed call uses a fresh cache directory, then checks watertightness, one body, and the unchanged-region proof.

The sphere generator returns the icosphere subdivision closest to the request. A 2,000,000 request lands on 1,310,720 faces.

## Before and after

Before is the vertex fillet, offset, and smooth from commit `bdc1578`, timed on the current spheres with the same box selection. Those ops moved vertices. They did not rebuild a solid. The old smooth ignores `refine_mm` and smooths the mesh z bounds when the selection has no z range. After is the manifold kernel plus restore of the original outside triangles. Each row is one run. The after run checks watertightness, one body, and the unchanged proof.

| Faces | Op | Before s | After s |
|------:|----|---------:|--------:|
| 5120 | fillet | 0.036 | 1.209 |
| 5120 | offset | 0.035 | 1.180 |
| 5120 | smooth | 0.030 | 0.780 |
| 81920 | fillet | 0.542 | 12.844 |
| 81920 | offset | 0.526 | 12.574 |
| 81920 | smooth | 0.375 | 9.973 |
| 327680 | fillet | 2.317 | 58.141 |
| 327680 | offset | 2.239 | 60.686 |
| 327680 | smooth | 1.542 | 52.605 |
| 1310720 | fillet | 8.585 | 361.655 |
| 1310720 | offset | 8.811 | 379.917 |
| 1310720 | smooth | 7.999 | 304.600 |

Boolean has no before row. The old registry had no boolean op. After, boolean on 1,310,720 faces took 310.454 s and passed the same checks.

The new path is slower. The old path was a local vertex move. The new path calls manifold, then puts the original outside triangles back so the unchanged proof can compare real triangles.

## Ceiling

A cold profile of an 81,920-face fillet took 13.207 s. `restore_outside` took 12.059 s. `clip_selection` took 0.361 s. `offset_selection` spent 0.421 s outside its callees, which covers the manifold offset and union. The remaining time is seam restore. It is not the kernel call, and it is not STL or 3MF I/O.

Restore stays because manifold rewrites the solid, and the unchanged proof requires the original triangles outside the selection and band. The fillet already calls `manifold3d.minkowski_sum`. OpenCascade fillet is not used on an imported STL, because that mesh has no analytic edges. The restore loops were left as they are.

Floor primitives on the 5,120-face sphere, median of 3:

| Primitive | Wall s |
|-----------|-------:|
| STL pack | 0.214 |
| 3MF write | 0.071 |
| SHA-256 of vertices | 0.000 |
| manifold union | 0.015 |
| manifold sphere offset | 7.015 |

The SHA-256 row is 0.000 because the script rounds to 4 decimals and the hash is shorter than that. The sphere offset floor is a full-mesh Minkowski sum. The fillet op offsets only the clipped selection, so the op kernel time is below that floor.

## Short requests

Each public example is one JSON line in `examples/change_requests/`.

| Case | Lines | Ops |
|------|------:|----:|
| short_base | 1 | 1 |
| rings | 1 | 1 |
| thick_arms | 1 | 2 |
| loop_arms | 1 | 2 |
| smooth_neck | 1 | 1 |
