# HANDOFF — agent-cad-library (tool-only)

## Status

Public-facing split of the headless CAD MCP server and a minimal model library. **Two example models** ship in `models/`:

| Model | Kernel | Notes |
|-------|--------|--------|
| `threaded-collar` | brep | Cylinder + external grooves; STEP/STL + dimensioned drawings |
| `nut_m10_finger` | mesh | Finger nut; mesh ladder + STL/3MF exports |

## Layout

- `src/agent_cad_library/` — MCP server, drawing helper, mesh kernel, model store
- `src/build123d_mcp/` — vendored worker + design tools (Apache-2.0)
- `models/<name>/` — `build.py`, `params.toml`, optional `VERSION.md` / `FITLOG.md`
- `tests/` — pytest (unit, mesh guards, MCP stdio e2e)

Models must not read `reference/`, `work/`, or `originals/` at runtime. The test suite enforces this with AST, sandbox, and runtime guards.

## Local checks

```bash
uv sync --group dev
uv run pytest tests/ -q
uv run ruff check .
```

## MCP entrypoint

```bash
uv run agent-cad-library --library ./models [--repo-root .] [--export-dir /tmp/cad-out]
```

Default mode spawns a **worker subprocess** for build123d execution; pass `--in-process` only for debugging.

## Point-change mesh engine

Step 1 of the mesh edit layer lives under `src/agent_cad_library/point_change/`. Change requests use `schemas/change_request.v1.json`. Apply with:

```bash
uv run point-change apply input.stl request.json -o /tmp/out
```

**Viewer (this repo):** local mesh picker and change-request exporter. Build static assets once, then:

```bash
cd viewer && npm ci && npm run build
uv run point-change view path/to/model.stl
```

The browser loads STL/3MF through the same canonical face ids as the engine. Export JSON validates against `schemas/change_request.v1.json`. Apply from the UI or:

```bash
uv run point-change apply model.stl change_request.json -o /tmp/out
```

Benchmarks: `uv run python scripts/run_viewer_benchmarks.py` (default **5** page runs per mesh size, median reported; each run takes **5** idle-GPU box-select samples **before** the orbit loop) plus `scripts/viewer_parse_microbench.py` (see `docs/viewer_benchmarks.md`). `docs/viewer_benchmarks_report.json` records `machine`, `runs_median_of`, and `selection_samples_per_run`. Mac GPU capture: `docs/mac_gpu_timing.md` (`?bench=1` / `runClientBenchmark`). Screenshots: `docs/viewer/`. Viewer sessions use opaque download tokens; temp apply/output dirs live under `/tmp/point-change-view-*` and are removed on server exit. `switch_variant` returns 404 JSON for unknown ids.

**Next PR (part cards):** cached **part card** JSON per mesh (named regions such as `left_arm` / `tape_pad`). The v1 selection object already allows optional `part` and `card_hash`; `SelectionSpec.ensure_resolved()` will expand those to `face_ids` at apply time without breaking box or face-id requests.

## Base

Tool-only history was bootstrapped Dec 2026 from a private CAD monorepo snapshot (source commits were not copied into this git history).