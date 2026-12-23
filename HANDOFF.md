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

## Base

Tool-only history was bootstrapped Dec 2026 from a private CAD monorepo snapshot (source commits were not copied into this git history).