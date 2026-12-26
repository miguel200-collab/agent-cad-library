"""On-disk variant store keyed by content hash with branching."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any


def _id_from_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


class VariantStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / "index.json"
        if not self.index_path.exists():
            self._write_index({"variants": {}, "roots": {}})

    def _read_index(self) -> dict[str, Any]:
        with open(self.index_path, encoding="utf-8") as fh:
            return json.load(fh)

    def _write_index(self, data: dict[str, Any]) -> None:
        with open(self.index_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)

    def record(
        self,
        *,
        parent_id: str | None,
        source_hash: str,
        change_request: dict[str, Any],
        report: dict[str, Any],
        outputs: dict[str, str],
    ) -> str:
        payload = json.dumps(
            {"parent": parent_id, "source": source_hash, "change": change_request, "report": report},
            sort_keys=True,
        ).encode("utf-8")
        vid = _id_from_bytes(payload)
        vdir = self.root / vid
        vdir.mkdir(exist_ok=True)
        (vdir / "change_request.json").write_text(json.dumps(change_request, indent=2), encoding="utf-8")
        (vdir / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        for key, src in outputs.items():
            dest = vdir / f"{key}{Path(src).suffix}"
            shutil.copy2(src, dest)

        idx = self._read_index()
        idx["variants"][vid] = {
            "parent_id": parent_id,
            "source_hash": source_hash,
            "outputs": {k: str(vdir / f"{k}{Path(p).suffix}") for k, p in outputs.items()},
        }
        if parent_id is None:
            idx["roots"][source_hash] = vid
        self._write_index(idx)
        return vid

    def list_variants(self) -> dict[str, Any]:
        return self._read_index()

    def get_variant(self, vid: str) -> dict[str, Any]:
        idx = self._read_index()
        if vid not in idx["variants"]:
            raise KeyError(vid)
        return idx["variants"][vid]

    def diff_variants(self, a: str, b: str) -> dict[str, Any]:
        ia = self.get_variant(a)
        ib = self.get_variant(b)
        return {
            "a": a,
            "b": b,
            "source_hash_a": ia["source_hash"],
            "source_hash_b": ib["source_hash"],
            "parent_a": ia.get("parent_id"),
            "parent_b": ib.get("parent_id"),
        }

    def replay(self, vid: str, *, tmp_out: Path, mesh_loader) -> bytes:
        """Rebuild variant STL bytes from root source + change chain."""
        chain: list[str] = []
        cur = vid
        idx = self._read_index()
        while True:
            chain.append(cur)
            parent = idx["variants"][cur]["parent_id"]
            if parent is None:
                root_hash = idx["variants"][cur]["source_hash"]
                break
            cur = parent
        chain.reverse()

        # parent None node still points at first edit from same source file on disk
        v0 = idx["variants"][chain[0]]
        root_hash = v0["source_hash"]

        from agent_cad_library.point_change.apply import apply_change

        mesh_path = mesh_loader(root_hash)
        parent_id = None
        last_stl: bytes | None = None
        for node in chain:
            cr = json.loads((self.root / node / "change_request.json").read_text(encoding="utf-8"))
            if parent_id:
                cr["parent_variant_id"] = parent_id
            else:
                cr.pop("parent_variant_id", None)
            out = tmp_out / node
            apply_change(mesh_path, cr, out, variant_store=None, align_bed=True)
            last_stl = (out / "out.stl").read_bytes()
            mesh_path = out / "out.stl"
            parent_id = node
        assert last_stl is not None
        return last_stl