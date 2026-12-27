# agent-cad-library (MCP)

Use this server for **parametric B-rep (`build123d`) and mesh (`manifold3d` + `trimesh`) parts** stored under `models/`, not one-off shell scripts.

## Kernels

Models declare `kernel = "brep"` (default) or `kernel = "mesh"` in `params.toml` (or `KERNEL = "mesh"` in `build.py`).

- **brep** (`build123d`): exact mechanical parts; exports `.step`, `.stl`, `.3mf`, `.svg`, `.pdf`, `.png`.
  - `hull` (alias for `build123d.make_hull`) is exposed in the build sandbox.
- **mesh** (`manifold3d`, `trimesh`, `numpy`, `scipy`, `shapely`, `skimage.measure.marching_cubes`): organic/SDF parts; exports `.stl`/`.3mf` only (`.step` returns `E_UNSUPPORTED`).
  - Helpers injected in sandbox: `MeshPart`, `from_brep(shape, tolerance=0.02)`, `clean_mesh`, `marching_cubes_to_manifold`.
  - Grid memory guard: default `150_000_000` voxels (`AGENT_CAD_MAX_GRID_VOXELS` override).
- **hybrid**: build exact features in `build123d`, call `from_brep(shape, tolerance=0.02)`, then union/subtract with `manifold3d`/`MeshPart`.

## Point-change mesh edits (STL/3MF)

For **imported or generated meshes**, prefer the `point_change` layer over one-off scripts.

```python
from agent_cad_library.point_change import apply_change

apply_change("part.stl", {
    "schema_version": 1,
    "op": "cut_slab",
    "params": {"keep_below_z": 8, "keep_above_z": 19, "shift_mm": 12},
    "selection": {"z_range": {"z_min": 8, "z_max": 19}, "transition_band_mm": 1.0},
}, "/tmp/out")
# writes /tmp/out/out.stl, out.3mf, report.json, preview.png
```

CLI: `uv run point-change apply part.stl request.json -o /tmp/out`

**Viewer:** build once (`cd viewer && npm ci && npm run build`), then `uv run point-change view part.stl`. Box-select or shift-click faces, pick an op, export JSON or Apply. An agent can apply exported JSON with the same `point-change apply` command above.

Ops: `cut_slab`, `local_offset`, `blend_smooth`, `add_ring`, `fillet_region`, `mirror`. Schema: `schemas/change_request.v1.json`.

## Flow

1. **list** — discover saved parts, `kernel`, and param keys.
2. **load** `name` + optional `params` JSON — instantiate from library defaults.
3. **build** — run sandboxed Python; always `show(shape, "name")` to register geometry.
4. **inspect** `object_name` + optional `section_z` (JSON number or list) — bbox, volume, bodies; mesh adds `watertight`, `non_manifold_edges`, `min_wall_mm`, and `sections`.
5. **export** `path` — extension picks format (`.step`/`.stp`, `.stl`/`.3mf`, `.svg`/`.pdf`/`.png`). Absolute paths and `--export-dir` are supported. `ladder_steps` JSON exports a fit-test scale ladder.
6. **save** — persist `models/<name>/` + git commit (uses a local fallback identity with a `git_warning` if `user.name`/`user.email` are unset).

## Error codes

| Code | Meaning |
|------|---------|
| `E_SYNTAX` | Python or params JSON syntax |
| `E_RUNTIME` | build/runtime exception (state rolled back) |
| `E_TIMEOUT` | execution timeout |
| `E_NOT_SOLID` | inspect: not a watertight/valid solid (includes 0.005 mm coincident-cone hint for B-rep) |
| `E_UNSUPPORTED` | unsupported format for kernel (e.g. `.step` on mesh part) |
| `E_UNKNOWN_PARAM` | load/save params not in `params.toml` |
| `E_NOT_FOUND` | unknown model name |

## MCP config

```json
{
  "mcpServers": {
    "agent-cad-library": {
      "command": "uv",
      "args": ["run", "agent-cad-library", "--library", "./models"],
      "cwd": "/path/to/agent-cad-library"
    }
  }
}
```
