# Mac GPU timing recipe (Miguel)

Plain steps to capture real GPU browser timings for the point-change viewer.

**Where files go:** clone and benchmark meshes (`bench_meshes/`) live in the repo. The viewer also creates a temp session under `/tmp/point-change-view-*` (removed when the server exits). Browser benchmarks download JSON to **~/Downloads** (default). `uv` and `npm` use their normal caches outside the repo. Paste results back into `bench_meshes/results/` in the repo when asked.

## Prerequisites (macOS, one-time)

Install these before the repo steps below:

1. **Git** — open Terminal and run `xcode-select --install` if `git` is missing (Apple’s command-line tools installer).
2. **Node.js + npm** — either install from [https://nodejs.org/](https://nodejs.org/) (LTS installer), or with Homebrew: `brew install node`.
3. **uv** (Python env manager):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then restart Terminal (or `source` your shell profile) so `uv` is on your `PATH`.

## One-time repo setup

```bash
git clone https://github.com/miguel200-collab/agent-cad-library.git
cd agent-cad-library
git fetch origin cursor/point-change-viewer-7164
git checkout cursor/point-change-viewer-7164
cd viewer && npm ci && npm run build && cd ..
uv sync --group dev
```

## Generate benchmark meshes (procedural, repo-local)

```bash
uv run python scripts/generate_bench_meshes.py
```

This creates:

- `bench_meshes/sphere_2m.stl` (2,000,000 triangles)
- `bench_meshes/sphere_5_24m.stl` (5,242,880 triangles)

## Run the viewer and auto-benchmark

For each mesh, in **two separate terminal tabs**:

**2M mesh:**

```bash
uv run point-change view bench_meshes/sphere_2m.stl --port 8765
```

Open Safari or Chrome at:

```text
http://127.0.0.1:8765/?bench=1
```

Wait for the page to load; your browser downloads `mac_gpu_timing_2000000tris.json`. Move it into the repo:

```bash
mkdir -p bench_meshes/results
mv ~/Downloads/mac_gpu_timing_2000000tris.json bench_meshes/results/mac_2m.json
```

**5.24M mesh** (use another port so two viewers do not clash):

```bash
uv run point-change view bench_meshes/sphere_5_24m.stl --port 8766
```

Open:

```text
http://127.0.0.1:8766/?bench=1
```

Wait for the page to load; your browser downloads `mac_gpu_timing_5242880tris.json`. Move it into the repo:

```bash
mkdir -p bench_meshes/results
mv ~/Downloads/mac_gpu_timing_5242880tris.json bench_meshes/results/mac_5_24m.json
```

## What to paste back

Paste the contents of **both** files (or attach them in the PR comment):

- `bench_meshes/results/mac_2m.json`
- `bench_meshes/results/mac_5_24m.json`

Each JSON includes `browser`, `gpu`, `load` (fetch, parse, bvhMs, gpuUploadMs, firstFrameMs), `selection_programmatic` (scripted box-select, not a mouse drag) and `selection_bench` (each median of **5** samples; bench settles the GPU with a 1px `readPixels` fence, no extra rAF, and runs **before** the orbit loop), plus `bench_phase_log` and `orbit_frame_median_ms`.

## Re-run benchmark without reloading

With the viewer already open on a mesh, open the developer console and run:

```javascript
await window.runClientBenchmark()
```

A fresh JSON file downloads with the same fields.

## Optional: console-only (no download move)

The last report is also on `window.__clientBenchmarkReport` after `?bench=1` or `runClientBenchmark()`.