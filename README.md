# agent-cad-library

Headless **MCP** CAD for coding agents: a reloadable **build123d** model library under `models/`, worker-process sandbox, and a **6-tool** surface (~470-token schemas).

## Quick start

```bash
uv sync --group dev
uv run agent-cad-library --library ./models
uv run pytest
```

See **SKILL.md** for the agent workflow and **HANDOFF.md** for integration details.

## Example models

| Model | Kernel | Notes |
|-------|--------|--------|
| `threaded-collar` | brep | Parametric collar with simplified external thread grooves (good for STEP + drawings) |
| `nut_m10_finger` | mesh | M10 finger nut built with the manifold mesh kernel |

Copy a folder under `models/`, edit `params.toml`, then use MCP `load` → `inspect` → `export`.

## Attribution

- **[build123d-mcp](https://github.com/pzfreo/build123d-mcp)** (Apache-2.0) — vendored at commit `76ff47e1a9d7c72fb8bec49263625870284a2730` in `src/build123d_mcp/`. LICENSE and [NOTICE](NOTICE) describe scope and modifications.
- **[text-to-cad](https://github.com/earthtojake/text-to-cad)** (MIT) — drawing layout ideas only (no copied source); see NOTICE.

## License

Apache-2.0 — see [LICENSE](LICENSE).