"""Ghost before/after preview PNG."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import trimesh


def write_ghost_preview(
    before: trimesh.Trimesh,
    after: trimesh.Trimesh,
    path: str | Path,
    *,
    elevation: float = 25,
    azimuth: float = -60,
) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig = plt.figure(figsize=(8, 6), dpi=120)
    ax = fig.add_subplot(111, projection="3d")
    for tm, alpha, color in [(before, 0.25, "#4488cc"), (after, 0.9, "#cc8844")]:
        v = tm.vertices
        f = tm.faces
        ax.plot_trisurf(
            v[:, 0],
            v[:, 1],
            v[:, 2],
            triangles=f,
            color=color,
            alpha=alpha,
            linewidth=0,
            shade=True,
        )
    ax.view_init(elev=elevation, azim=azimuth)
    mn = np.minimum(before.bounds[0], after.bounds[0])
    mx = np.maximum(before.bounds[1], after.bounds[1])
    ax.set_xlim(mn[0], mx[0])
    ax.set_ylim(mn[1], mx[1])
    ax.set_zlim(mn[2], mx[2])
    ax.set_xlabel("X mm")
    ax.set_ylabel("Y mm")
    ax.set_zlabel("Z mm")
    ax.set_title("After (solid) vs before (ghost)")
    fig.tight_layout()
    fig.savefig(path, transparent=False)
    plt.close(fig)
    return str(path)