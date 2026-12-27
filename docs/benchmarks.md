# Point-change benchmarks

## Command

```bash
uv run python scripts/run_point_change_benchmarks.py
# CI-friendly subset:
uv run python scripts/run_point_change_benchmarks.py --quick
uv run python scripts/profile_kernel_share.py --faces 50000 --runs 5
```

Each timed call uses a fresh cache directory, then checks watertightness, one body, and the unchanged-region proof.

The sphere generator returns the icosphere subdivision closest to the request. A 2,000,000 request lands on 1,310,720 faces. The next icosphere has 5,242,880 faces. The ~2M row is a UV sphere with count 700, which has 1,954,400 faces.

## Before and after

Before is the vertex fillet, offset, and smooth from commit `bdc1578`, timed on the same box selection. Those ops moved vertices. They did not rebuild a solid. After is the local manifold edit. Untouched faces are copied back by index.

The 81,920 and 1,310,720 after rows are the median of 5 cold runs. The 1,954,400 after rows are one cold run, because a fillet or offset on that mesh spends about 21 minutes in the Minkowski sum. Every after row passed watertightness, one body, and the unchanged proof.

| Faces | Op | Before s | After s | Kernel+I/O share |
|------:|----|---------:|--------:|-----------------:|
| 81920 | fillet | 0.542 | 1.071 | 0.828 |
| 81920 | offset | 0.526 | 1.028 | 0.829 |
| 81920 | smooth | 0.375 | 0.222 | 0.172 |
| 1310720 | fillet | 8.585 | 11.025 | 0.816 |
| 1310720 | offset | 8.811 | 10.947 | 0.830 |
| 1310720 | smooth | 7.999 | 4.269 | 0.063 |
| 1954400 | fillet | 19.425 | 1376.070 | 0.989 |
| 1954400 | offset | 17.928 | 1258.092 | 0.993 |
| 1954400 | smooth | 17.809 | 14.355 | 0.176 |

The 1,954,400 before rows are one run of the `bdc1578` vertex ops on the same UV sphere. The old smooth ignores the box and smooths the mesh z bounds.

Fillet and offset stay slower than the old vertex moves at 81,920 and 1,310,720 faces. Their median kernel-plus-cache-store share is at least 0.80. Smooth is faster than the old vertex smooth at every reported size. At 1,954,400 faces, fillet and offset are slower than the old vertex moves because the clipped UV patch has 259,542 faces, and the Minkowski sum dominates the wall.

## Ceiling

The engine builds a closed solid from the editable faces, runs manifold on that solid clipped to the selection box, and copies the original strict-outside faces back by index. Those copied faces are byte-identical to the input.

Kernel time counts `minkowski_sum`, `smooth_by_normals`, `refine_to_length`, the clip and boolean operators, `to_manifold`, and `from_manifold`. I/O time is the cache store of the result mesh.

One cold stage profile on the final code:

| Faces | Op | Wall s | Minkowski or smooth s | Stitch s | Build s | Weld s | Share |
|------:|----|-------:|----------------------:|---------:|--------:|-------:|------:|
| 81920 | fillet | 1.252 | 1.004 | 0.156 | 0.017 | 0.013 | 0.831 |
| 81920 | offset | 1.155 | 0.857 | 0.202 | 0.020 | 0.014 | 0.775 |
| 81920 | smooth | 0.286 | 0.012 | 0.155 | 0.020 | 0.016 | 0.191 |
| 1310720 | fillet | 10.806 | 8.672 | 0.955 | 0.324 | 0.285 | 0.824 |
| 1310720 | offset | 9.497 | 7.525 | 0.910 | 0.283 | 0.254 | 0.816 |
| 1310720 | smooth | 3.688 | 0.008 | 2.468 | 0.307 | 0.346 | 0.059 |
| 1954400 | fillet | 1376.070 | 1359.765 | 12.129 | 0.821 | 0.381 | 0.989 |
| 1954400 | offset | 1258.092 | 1247.590 | 6.611 | 0.858 | 0.406 | 0.993 |
| 1954400 | smooth | 14.355 | 0.955 | 9.073 | 0.799 | 0.422 | 0.176 |

The 1,954,400 smooth stage row is the same final-code run as the after wall. Stitch is still the smooth limiter. The op beats the old vertex wall.

A single 81,920-face offset profile can fall under 0.80 when the Minkowski sum is short. The 5-run median share for that op is 0.829, range 0.812 to 0.851.

Smooth kernel time is a few milliseconds. Smooth meets the ceiling check by beating the old vertex wall, not by kernel share.

## Short requests

Each public example is one JSON line in `examples/change_requests/`.

| Case | Lines | Ops |
|------|------:|----:|
| short_base | 1 | 1 |
| rings | 1 | 1 |
| thick_arms | 1 | 2 |
| loop_arms | 1 | 2 |
| smooth_neck | 1 | 1 |
