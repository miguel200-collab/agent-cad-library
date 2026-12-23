"""CLI entry: agent-cad-library MCP server."""

from __future__ import annotations

import argparse
import os


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="agent-cad-library",
        description="MCP server: compact build123d CAD with models/ library.",
    )
    parser.add_argument(
        "--library",
        default=os.environ.get("AGENT_CAD_LIBRARY", "models"),
        help="Path to models/ library (default: ./models)",
    )
    parser.add_argument(
        "--repo-root",
        default=os.environ.get("AGENT_CAD_REPO", os.getcwd()),
        help="Git repo root for save() commits (default: cwd)",
    )
    parser.add_argument(
        "--export-dir",
        default=os.environ.get("AGENT_CAD_EXPORT_DIR", ""),
        help="Optional output directory allowed for relative/absolute exports",
    )
    parser.add_argument(
        "--exec-timeout",
        type=int,
        default=int(os.environ.get("AGENT_CAD_EXEC_TIMEOUT", "120")),
    )
    parser.add_argument(
        "--in-process",
        action="store_true",
        default=os.environ.get("AGENT_CAD_IN_PROCESS", "").lower() in ("1", "true", "yes"),
        help="Run OCC in-process (no worker subprocess; for restricted hosts)",
    )
    args = parser.parse_args()

    from agent_cad_library.server import configure, mcp

    configure(
        library_path=args.library,
        repo_root=args.repo_root,
        export_dir=args.export_dir or None,
        in_process=args.in_process,
        exec_timeout=args.exec_timeout,
    )
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()