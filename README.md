# agent-cad-library

Headless **MCP** CAD for coding agents: a reloadable **build123d** model library under `models/`, worker-process sandbox, and a **6-tool** surface (~470-token schemas).

## Quick start

```bash
uv sync --group dev
uv run agent-cad-library --library ./models
uv run pytest
```

See **SKILL.md** for the agent workflow and **HANDOFF.md** for integration details.

## Use it locally

You do **not** need GitHub Actions or your own Git remote to run the MCP server. A git repo (private is fine) is optional and only matters if you use `save()` to version custom models under `models/`.

### Install

From PyPI's source repo:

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

Example **Cursor / Claude Desktop**–style `mcpServers` fragment (use absolute paths on your machine):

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
      ]
    }
  }
}
```

From a clone without a global install, run via uv in the repo root instead:

```json
"command": "uv",
"args": ["run", "agent-cad-library", "--library", "./models", "--repo-root", "."]
```

Useful environment variables (same defaults as the CLI): `AGENT_CAD_LIBRARY`, `AGENT_CAD_REPO`, `AGENT_CAD_EXPORT_DIR`, `AGENT_CAD_EXEC_TIMEOUT`.

### Where exports are saved

There is **no fixed default output directory**. The MCP `export` tool writes to the `path` you pass (`.step`, `.stl`, `.3mf`, `.png`, etc.).

- **Relative paths** are allowed only under the server's allowed write roots: the process working directory, the system temp directory, and `/tmp`. If you set **`--export-dir`** or **`AGENT_CAD_EXPORT_DIR`**, that directory is added as an allowed root for relative exports.
- **Absolute paths** are written to the resolved location (B-rep exports pin the parent directory for the worker sandbox).

Point `--export-dir` / `AGENT_CAD_EXPORT_DIR` at a folder you control (for example `~/cad-out`) so agents can use simple filenames like `part.step`.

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