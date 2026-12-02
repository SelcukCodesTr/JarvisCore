"""Yerel proje hafızası: kararlar, tercihler, görev geçmişi.

Hafıza sohbet bağlamından ayrıdır; her kayıt kaynak, tarih, proje ve
güven düzeyiyle saklanır. Kullanıcı silebilir ve dışa aktarabilir
(docs/01 kalıcı hafıza bölümü).
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any


class MemoryStore:
    """JSON tabanlı, projeye göre bölümlenmiş yerel hafıza."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        if not self.path.exists():
            self.path.write_text("{}", encoding="utf-8")

    def _load(self) -> dict[str, Any]:
        # mtime+size anahtarlı cache — recall tur başına ~6 kez
        # çağrılıyordu ve her seferinde tüm JSON'u parse ediyordu.
        # _save tmp.replace ile atomik yazdığı için anahtar
        # değişimi otomatik geçersiz kılar; açık invalidasyon yok.
        try:
            st = self.path.stat()
            key = (st.st_mtime_ns, st.st_size)
        except OSError:
            return {}
        cached = getattr(self, "_cache", None)
        if cached is not None and cached[0] == key:
            return cached[1]
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
        self._cache = (key, data)
        return data

    def _save(self, data: dict[str, Any]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(self.path)

    # -- kayıt ---------------------------------------------------------------

    def remember(self, project_id: str, kind: str, content: str, *,
                 source: str = "user", confidence: float = 1.0,
                 tags: list[str] | None = None) -> dict[str, Any]:
        """kind: preference | decision | requirement | task_result | note"""
        entry = {
            "id": uuid.uuid4().hex[:12],
            "ts": time.time(),
            "project_id": project_id,
            "kind": kind,
            "content": content,
            "source": source,
            "confidence": confidence,
            "tags": tags or [],
        }
        with self._lock:
            data = self._load()
            data.setdefault("entries", []).append(entry)
            self._save(data)
        # Vektör indeksi — opsiyonel; hata ana akışı etkilemez
        try:
            from marjio.core import vectormem  # noqa: PLC0415
            vectormem.index(
                kind, content, project_id=project_id, ref=entry["id"],
                extra={"source": source})
        except Exception:  # noqa: BLE001
            pass
        return entry

    def recall(self, project_id: str | None = None, *,
               kind: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        data = self._load()
        entries = data.get("entries", [])
        out = []
        for e in reversed(entries):
            if project_id and e.get("project_id") != project_id:
                continue
            if kind and e.get("kind") != kind:
                continue
            out.append(e)
            if len(out) >= limit:
                break
        return out

    def forget_by_tag(self, tag: str) -> int:
        """``tags`` içinde ``tag`` taşıyan tüm kayıtları siler
        (vektör indekslerini de temizler). Silinen sayıyı döner —
        sohbet silme akışında conv:<cid> etiketli notlar için."""
        removed: list[dict] = []
        with self._lock:
            data = self._load()
            entries = data.get("entries", [])
            keep = [e for e in entries
                    if tag not in (e.get("tags") or [])]
            removed = [e for e in entries
                       if tag in (e.get("tags") or [])]
            if not removed:
                return 0
            data["entries"] = keep
            self._save(data)
        for e in removed:
            try:
                from marjio.core import vectormem  # noqa: PLC0415
                vectormem.forget_memory(e["id"])
            except Exception:  # noqa: BLE001
                pass
        return len(removed)

    def forget(self, entry_id: str) -> bool:
        with self._lock:
            data = self._load()
            entries = data.get("entries", [])
            new = [e for e in entries if e.get("id") != entry_id]
            if len(new) == len(entries):
                return False
            data["entries"] = new
            self._save(data)
        try:
            from marjio.core import vectormem  # noqa: PLC0415
            vectormem.forget_memory(entry_id)
        except Exception:  # noqa: BLE001
            pass
        return True

    def export(self) -> str:
        return json.dumps(self._load(), ensure_ascii=False, indent=2)
