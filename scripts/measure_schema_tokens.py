#!/usr/bin/env python3
"""Estimate MCP tool schema token count (tiktoken cl100k_base)."""

from __future__ import annotations

import json
import sys

import tiktoken

from agent_cad_library.server import mcp as cad_mcp


def main() -> None:
    enc = tiktoken.get_encoding("cl100k_base")
    tools = []
    for name, tool in cad_mcp._tool_manager._tools.items():
        tools.append(
            {
                "name": name,
                "description": tool.description or "",
                "inputSchema": tool.parameters,
            }
        )
    blob = json.dumps(tools, separators=(",", ":"))
    count = len(enc.encode(blob))
    print(count)
    print(blob[:500] + ("..." if len(blob) > 500 else ""), file=sys.stderr)


if __name__ == "__main__":
    main()