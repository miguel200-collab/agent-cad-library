# Acceptance fixtures

Private acceptance meshes stay outside the repo. Put them in one directory and run:

```bash
uv run python scripts/acceptance/run_all.py --fixtures DIR
```

The command prints one row per case: IoU, Hausdorff distance in millimetres, volume change in cubic millimetres, and whether the case passed. The exit code is 0 only when every case passes.

## Directory format

`DIR/params.json` has one object per case: `short_base`, `rings`, `thick_arms`, `loop_arms`, and `smooth_neck`.

Each case object has:

- `input`: mesh path relative to `DIR`
- `reference`: reference mesh path relative to `DIR`
- `iou_min`: minimum voxel IoU
- `change`: a schema v1 change request, or a short request with `ops`

A boolean `tool_path` may be absolute, or relative to `DIR`. Relative paths are resolved against `DIR` before apply.

The five change requests and `params.json` for the private fixture tree are in the cloud artifact `acceptance_requests.zip`. Those files are not committed. Their coordinates and tool paths come from the CC BY-NC adaptive opener meshes.

## Public examples

`examples/change_requests/` holds short requests for the generated meshes in `tests/fixtures/generated/`. Each request has a reference mesh under `examples/references/`. CI applies the request and checks voxel IoU of at least 0.99, watertightness, one body, and the reference Euler number.
