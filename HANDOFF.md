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

Booleans, offsets, and smoothing call manifold3d. OpenCascade fillet is not used on imported STL, because those meshes have no analytic edges. Original triangles outside the selection and band are restored after the kernel call. An op cache keyed by mesh hash, op, params, and selection skips unchanged steps when a variant history is replayed. Short change requests such as `{"op":"thicken","region":{"z_range":[10,20],"band":1},"by":0.4}` expand to schema v1. Schema version stays 1.

On an 81,920-face fillet, a cold profile spent 12.059 s of 13.207 s in seam restore. The manifold clip took 0.361 s. Restore stays because the unchanged proof needs the original outside triangles after manifold rewrites the solid. Numbers are in `docs/benchmarks.md`.

**Next PR (viewer):** web UI plus cached **part card** JSON per mesh (over-segmentation into region ids, named parts such as `left_arm` / `tape_pad`, symmetry planes, adjacency). The v1 selection object already allows optional `part` and `card_hash`; a future resolver will expand those to `face_ids` at apply time without breaking requests that use boxes or face ids directly (`SelectionSpec.ensure_resolved()` is the hook; part cards are not built yet).

## Base

Tool-only history was bootstrapped Dec 2026 from a private CAD monorepo snapshot (source commits were not copied into this git history).