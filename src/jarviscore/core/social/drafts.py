"""İçerik taslak deposu — data/social/drafts.json.

İçerik Hattı'nın ürettiği taslaklar burada kalıcılaşır; UI'daki
Taslak Stüdyosu listeler, düzenler, paylaşır veya vazgeçir.
Token yok — yalnızca içerik meta'sı.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_MAX_RECORDS = 200


class DraftStore:
    def __init__(self, directory: str | Path | None = None) -> None:
        if directory is None:
            directory = (Path(__file__).resolve().parents[3]
                         / "data" / "social")
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self._file = self.dir / "drafts.json"
        self._lock = threading.Lock()

    def _read(self) -> list[dict[str, Any]]:
        try:
            raw = json.loads(self._file.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return [r for r in raw if isinstance(r, dict)]
        except (OSError, ValueError):
            pass
        return []

    def _write(self, rows: list[dict[str, Any]]) -> None:
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self._file)

    # -- API -----------------------------------------------------------------

    def add(self, pack: dict[str, Any]) -> dict[str, Any]:
        """produce() çıktısını kayda çevirir; id'li kaydı döner."""
        rec = {
            "id": uuid.uuid4().hex[:10],
            "ts": time.time(),
            "topic": str(pack.get("topic") or "")[:300],
            "platforms": sorted((pack.get("drafts") or {}).keys()),
            "drafts": pack.get("drafts") or {},
            "image": pack.get("image"),
            "research_count": len(pack.get("research") or []),
            "status": "taslak",
            "results": {},
        }
        with self._lock:
            rows = self._read()
            rows.append(rec)
            # Eski kapanmış kayıtları buda — taslaklar asla düşmez
            open_rows = [r for r in rows if r.get("status") == "taslak"]
            closed = [r for r in rows if r.get("status") != "taslak"]
            rows = open_rows + closed[-(_MAX_RECORDS - len(open_rows)):]
            self._write(rows)
        return rec

    def list(self, status: str | None = None,
             limit: int = 50) -> list[dict[str, Any]]:
        rows = self._read()
        if status:
            rows = [r for r in rows if r.get("status") == status]
        rows.sort(key=lambda r: r.get("ts", 0), reverse=True)
        return rows[:limit]

    def get(self, did: str) -> dict[str, Any] | None:
        for r in self._read():
            if r.get("id") == did:
                return r
        return None

    def update(self, did: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            rows = self._read()
            for r in rows:
                if r.get("id") == did:
                    r.update({k: v for k, v in fields.items()
                              if v is not None})
                    self._write(rows)
                    return r
        return None

    def set_status(self, did: str, status: str,
                   results: dict[str, Any] | None = None) -> None:
        fields: dict[str, Any] = {"status": status}
        if results is not None:
            fields["results"] = results
            fields["posted_at"] = time.time()
        self.update(did, **fields)

    def edit_draft(self, did: str, platform: str,
                   fields: dict[str, Any]) -> bool:
        """Tek platform taslağının metin alanlarını günceller."""
        with self._lock:
            rows = self._read()
            for r in rows:
                if r.get("id") != did:
                    continue
                d = (r.get("drafts") or {}).get(platform)
                if d is None:
                    return False
                for k in ("text", "title", "tags", "kind"):
                    if k in fields and fields[k] is not None:
                        d[k] = fields[k]
                self._write(rows)
                return True
        return False

    def remove(self, did: str) -> bool:
        with self._lock:
            rows = self._read()
            n = len(rows)
            rows = [r for r in rows if r.get("id") != did]
            if len(rows) == n:
                return False
            self._write(rows)
            return True
