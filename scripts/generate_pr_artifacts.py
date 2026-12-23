#!/usr/bin/env python3
"""Generate example drawing PNG and ladder STL for local evidence (optional)."""

from __future__ import annotations

import json
from pathlib import Path

from agent_cad_library.server import configure, export, load

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "artifacts" / "pr"
LIB = ROOT / "models"


def main() -> None:
    ART.mkdir(parents=True, exist_ok=True)
    configure(in_process=True, library_path=LIB, repo_root=ROOT)
    load("threaded-collar", params=json.dumps({"outer_diameter": 16.2}))
    export(
        str(ART / "threaded-collar.stl"),
        object_name="threaded-collar",
    )
    load("nut_m10_finger", params=json.dumps({}))
    export(
        str(ART / "nut_m10_finger.stl"),
        object_name="nut_m10_finger",
        ladder_steps=json.dumps(
            [
                {"label": "+0.1%", "percent": 0.1},
                {"label": "+0.2%", "percent": 0.2},
            ]
        ),
    )
    for p in sorted(ART.glob("*")):
        print(p.name, p.stat().st_size)


if __name__ == "__main__":
    main()