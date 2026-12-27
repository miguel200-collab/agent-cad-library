# agent-cad-library

Headless **MCP** CAD for coding agents: a reloadable **build123d** model library under `models/`, worker-process sandbox, and a **6-tool** surface (~470-token schemas).

## Quick start

```bash
uv sync --group dev
uv run agent-cad-library --library ./models
uv run pytest
```

See **SKILL.md** for the agent workflow and **HANDOFF.md** for integration details.

### Point-change mesh edits

Local selection-based edits on STL/3MF with automatic checks, variant history, and Bambu-ready 3MF export.

A short request is one line, for example `{"op":"thicken","region":{"z_range":[10,20],"band":1},"by":0.4}`. It expands to schema v1. Region selectors are `box`, `z_range`, `plane`, and `face_ids`. The `part` and `card_hash` fields stay accepted and unresolved until part cards exist. Examples are in `examples/change_requests/`.

Booleans, offsets, fillets, clips, and default smoothing call manifold3d. OpenCascade is not used on imported STL, because those meshes have no analytic edges. After the kernel call, original triangles outside the selection and band are restored. An op cache skips a step when the mesh hash, op, params, and selection are unchanged.

```bash
uv run point-change apply model.stl change.json -o /tmp/out
cd viewer && npm ci && npm run build && cd ..
uv run point-change view model.stl
uv run pytest tests/ -q
uv run python scripts/run_point_change_benchmarks.py --quick
```

The viewer runs offline after `npm run build` (assets ship under `src/agent_cad_library/point_change/static/`).

Private acceptance meshes stay outside the repo; CI uses generated fixtures under `tests/fixtures/generated/`.

## Use it locally

You do **not** need GitHub Actions or your own Git remote to run the MCP server. A git repo (private is fine) is optional and only matters if you use `save()` to version custom models under `models/`.

### Install

Requires **Python 3.11–3.14** (`requires-python = ">=3.11,<3.15"` in `pyproject.toml`).

Install from GitHub:

```bash
pip install "git+https://github.com/miguel200-collab/agent-cad-library"
```

Or clone and install editable:

```bash
git clone https://github.com/miguel200-collab/agent-cad-library
cd agent-cad-library
pip install -e .
```

This repository uses **uv** for development (`uv sync --group dev` installs the same package and dev tools).

### Connect an MCP client

The console entry point is **`agent-cad-library`** (`[project.scripts]` in `pyproject.toml`). It speaks **stdio** MCP.

Example **Cursor / Claude Desktop**–style `mcpServers` entry (use absolute paths on your machine):

```json
{
  "mcpServers": {
    "agent-cad-library": {
      "command": "agent-cad-library",
      "args": [
        "--library",
        "/path/to/agent-cad-library/models",
        "--repo-root",
        "/path/to/your/project",
        "--export-dir",
        "/path/to/cad-exports"
      ],
      "cwd": "/path/to/your/project"
    }
  }
}
```

From a clone without a global install, use **uv** at the repo root:

```json
{
  "mcpServers": {
    "agent-cad-library": {
      "command": "uv",
      "args": [
        "run",
        "agent-cad-library",
        "--library",
        "./models",
        "--repo-root",
        "."
      ],
      "cwd": "/path/to/agent-cad-library"
    }
  }
}
```

Useful environment variables (same defaults as the CLI): `AGENT_CAD_LIBRARY`, `AGENT_CAD_REPO`, `AGENT_CAD_EXPORT_DIR`, `AGENT_CAD_EXEC_TIMEOUT`.

### Where exports are saved

There is **no fixed default output directory**. The MCP `export` tool writes to the `path` you pass (`.step`, `.stl`, `.3mf`, `.png`, etc.).

- **Relative paths** (for example `part.step`) are resolved against the **server process working directory** (`os.getcwd()`), then checked against allowed write roots (`build123d_mcp.tools._paths`). Put exports where you want them by setting **`cwd`** in the MCP client config for the server, or by starting the server from your parts folder.
- **`--export-dir`** / **`AGENT_CAD_EXPORT_DIR`** does **not** change where relative paths land. It adds an allowed write root so **absolute** paths under that directory are permitted (B-rep exports temporarily pin the parent directory in the worker sandbox). To write into your export folder, pass an absolute path such as `/path/to/cad-exports/part.step`.
- Allowed write roots also include the system temp directory and `/tmp`.

### Run tests locally

```bash
uv sync --group dev
uv run ruff check .
uv run pytest tests/ -q
```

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