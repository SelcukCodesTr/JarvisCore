"""Sohbet oturumları — çoklu konuşma listesi + otomatik başlık.

Her konuşma: {id, title, project_id, created_at, updated_at, messages[]}
Mesajlar {role, content, ts} biçiminde saklanır. Başlık ilk kullanıcı
mesajından kural tabanlı türetilir (modele gerek yok).
"""

from __future__ import annotations

import functools
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any


def _locked(fn):
    """Metodları store kilidi altında çalıştır — eşzamanlı isteklerde
    (hızlı mesaj + ajan run + swarm) okuma/yazma yarışı mesaj kaybını
    önler."""
    @functools.wraps(fn)
    def w(self, *a, **k):
        with self._lock:
            return fn(self, *a, **k)
    return w


class ConversationStore:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._items: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        try:
            self._items = json.loads(
                self.path.read_text(encoding="utf-8"))
        except Exception:
            self._items = []

    def _save(self) -> None:
        """Atomik yazım — tmp + os.replace. Yazım ortasında çökme
        conversations.json'u yarıda bırakıp TÜM sohbetleri kaybettirirdi
        (_load hatayı yutup boş liste döner)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps(self._items, ensure_ascii=False, indent=1),
            encoding="utf-8")
        os.replace(tmp, self.path)

    @staticmethod
    def _auto_title(text: str) -> str:
        """İlk mesajdan kısa başlık üret — ilk cümle, normalize edilmiş."""
        import re
        s = (text or "").strip()
        # markdown kod bloklarını ve başlık işaretlerini temizle
        s = re.sub(r"```.*?```", " ", s, flags=re.S)
        s = re.sub(r"[`*_#>]+", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
        if not s:
            return "Yeni sohbet"
        # ilk cümle (nokta/ünlem/soru veya satır sonu)
        first = re.split(r"(?<=[.!?])\s+|\n", s, maxsplit=1)[0].strip()
        title = (first or s).strip(" .,!?:;-")
        return (title[:72] + "…") if len(title) > 72 else (title or "Yeni sohbet")

    @_locked
    def list(self) -> list[dict[str, Any]]:
        """Özet liste (mesajlar hariç, güncel önce)."""
        out = []
        for c in self._items:
            item = {k: c[k] for k in
                    ("id", "title", "project_id", "created_at",
                     "updated_at") if k in c}
            item["message_count"] = len(c.get("messages", []))
            # Eski kayıtlarda başlık boş/kalıpsa ilk kullanıcı mesajından türet
            if item.get("title") in (None, "", "Yeni sohbet"):
                first_user = next(
                    (m for m in c.get("messages", [])
                     if m.get("role") == "user" and m.get("content")), None)
                if first_user:
                    item["title"] = self._auto_title(first_user["content"])
            # yarım kalan görev rozeti — EN SON asistan mesajında
            # checkpoint meta'sı varsa True (görev devam edince
            # rozet kendiliğinden düşer)
            _last_asst = next(
                (m for m in reversed(c.get("messages", []))
                 if m.get("role") == "assistant"), None)
            item["has_checkpoint"] = bool(
                _last_asst
                and (_last_asst.get("meta") or {}).get("checkpoint"))
            # liste önizlemesi — son user/assistant mesajından kısa alıntı
            _last_msg = next(
                (m for m in reversed(c.get("messages", []))
                 if m.get("role") in ("user", "assistant")
                 and m.get("content")), None)
            if _last_msg:
                item["last_msg"] = {
                    "role": _last_msg["role"],
                    "text": str(_last_msg["content"]).strip()[:80]}
            out.append(item)
        out.sort(key=lambda c: c.get("updated_at", 0), reverse=True)
        return out

    @_locked
    def get(self, cid: str) -> dict[str, Any] | None:
        for c in self._items:
            if c["id"] == cid:
                return c
        return None

    @_locked
    def create(self, title: str = "", project_id: str | None = None) -> dict:
        c = {"id": uuid.uuid4().hex[:12], "title": title or "Yeni sohbet",
             "project_id": project_id,
             "created_at": time.time(), "updated_at": time.time(),
             "messages": []}
        self._items.append(c)
        self._save()
        return c

    @_locked
    def append(self, cid: str, role: str, content: str,
               meta: dict | None = None) -> dict | None:
        c = self.get(cid)
        if not c:
            return None
        msg = {"role": role, "content": content, "ts": time.time()}
        if meta:
            msg["meta"] = meta
        c["messages"].append(msg)
        try:
            from .archive import archive
            archive.add(cid, role, content, project_id=c.get("project_id"),
                        ts=c["messages"][-1]["ts"])
        except Exception:
            pass  # arşiv hatası sohbeti bloklamaz
        c["updated_at"] = time.time()
        # İlk kullanıcı mesajı geldiyse başlığı ondan türet
        if role == "user" and c["title"] in ("", "Yeni sohbet"):
            c["title"] = self._auto_title(content)
        # Sınır: konuşama başına son 200 mesaj
        c["messages"] = c["messages"][-200:]
        self._save()
        return c

    @_locked
    def ensure_for_message(self, text: str,
                           project_id: str | None = None) -> dict:
        """conversation_id yoksa yeni konuşma aç ve ilk mesajı yaz."""
        c = self.create(project_id=project_id)
        self.append(c["id"], "user", text)
        return c

    @_locked
    def add_excluded_indexes(self, cid: str, indexes) -> list[int]:
        """Kullanıcı için dışarı atılan mesaj indeksleri (N1 drop)."""
        c = self.get(cid)
        if not c:
            return []
        have = {i for i in c.get("excluded_indexes", [])
                if isinstance(i, int) and 0 <= i < len(c["messages"])}
        for i in indexes or []:
            if isinstance(i, int) and 0 <= i < len(c["messages"]):
                have.add(i)
        c["excluded_indexes"] = sorted(have)
        self._save()
        return c["excluded_indexes"]

    @_locked
    def remove_excluded_indexes(self, cid: str, indexes) -> list[int]:
        """N1 — düşürülen mesajları bağlama geri ekler."""
        c = self.get(cid)
        if not c:
            return []
        have = {i for i in c.get("excluded_indexes", [])
                if isinstance(i, int)}
        have -= {int(i) for i in (indexes or []) if isinstance(i, int)}
        c["excluded_indexes"] = sorted(have)
        self._save()
        return c["excluded_indexes"]

    @_locked
    def update_message(self, cid: str, index: int,
                       content: str) -> bool:
        """Mesaj içeriğini yerinde günceller (kullanıcı düzeltmesi)."""
        c = self.get(cid)
        if not c or index < 0 or index >= len(c["messages"]):
            return False
        c["messages"][index]["content"] = content
        c["updated_at"] = time.time()
        self._save()
        return True

    @_locked
    def set_pin(self, cid: str, text: str, on: bool = True) -> list | None:
        """Mesaj metnini sabitler/kaldırır — metin-bazlı (eski UI ile
        aynı semantik); tarayıcılar arası senkron olur. En çok 50 pin,
        metin 4000 karaktere kırpılır."""
        c = self.get(cid)
        if not c:
            return None
        pins = c.setdefault("pins", [])
        key = str(text or "")[:4000]
        if not key:
            return pins
        if on and key not in pins:
            pins.append(key)
            del pins[:-50]
        elif not on and key in pins:
            pins.remove(key)
        c["updated_at"] = time.time()
        self._save()
        return pins

    @_locked
    def delete_message(self, cid: str, index: int) -> bool:
        """Tek mesajı siler — orta mesaj silinirse sonraki bağlam
        bütünlüğü kullanıcı sorumluluğundadır (UI uyarır)."""
        c = self.get(cid)
        if not c or index < 0 or index >= len(c["messages"]):
            return False
        del c["messages"][index]
        c["updated_at"] = time.time()
        self._save()
        return True

    @_locked
    def truncate(self, cid: str, upto: int) -> int | None:
        """`upto` indeksinden (dahil) sonrasını siler — 'yeniden üret'
        akışı. Silinen mesaj sayısını döner; konuşma boşsa 0.
        `upto` 0'dan küçükse tüm geçmişi korumak için 0'a kenetlenir
        (tam silme için `delete` kullanılır)."""
        c = self.get(cid)
        if not c:
            return None
        msgs = c["messages"]
        if not msgs:
            return 0
        upto = max(0, min(int(upto), len(msgs) - 1))
        removed = len(msgs) - (upto + 1)
        if removed > 0:
            del msgs[upto + 1:]
            c["updated_at"] = time.time()
            self._save()
        return removed

    @_locked
    def branch(self, cid: str, upto: int) -> dict | None:
        """`upto` indeksindeki mesajı da içeren yeni bir dallanmış
        sohbet oluşturur (multiverse: aynı geçmişten farklı yol)."""
        src = self.get(cid)
        if not src:
            return None
        upto = max(0, min(upto, len(src["messages"]) - 1))
        c = self.create(title=(src.get("title") or "Sohbet") + " ⑂",
                        project_id=src.get("project_id"))
        for m in src["messages"][:upto + 1]:
            if m.get("role") not in ("user", "assistant"):
                continue
            msg = {"role": m["role"], "content": m["content"],
                   "ts": m.get("ts", time.time())}
            if m.get("meta"):
                msg["meta"] = m["meta"]
            c["messages"].append(msg)
            try:
                from .archive import archive
                archive.add(c["id"], m["role"], m["content"],
                            project_id=c.get("project_id"),
                            ts=msg["ts"])
            except Exception:
                pass
        c["updated_at"] = time.time()
        self._save()
        return c

    @_locked
    def all_raw(self) -> list[dict[str, Any]]:
        """Dışa aktarma için tam kopya (mesajlar dahil)."""
        return json.loads(json.dumps(self._items, ensure_ascii=False))

    @_locked
    def import_items(self, items: list[dict[str, Any]]) -> int:
        """Dışa aktarılmış sohbetleri yeni id'lerle içe aktarır."""
        n = 0
        for it in items or []:
            if not isinstance(it, dict) or not it.get("messages"):
                continue
            c = self.create(title=(it.get("title") or "İçe aktarılan")[:80],
                            project_id=it.get("project_id"))
            for m in it["messages"][-200:]:
                if m.get("role") in ("user", "assistant") \
                        and m.get("content"):
                    self.append(c["id"], m["role"], str(m["content"])[:20000])
            n += 1
        return n

    @_locked
    def rename(self, cid: str, title: str) -> bool:
        c = self.get(cid)
        if not c:
            return False
        c["title"] = title.strip()[:80] or c["title"]
        self._save()
        return True

    @_locked
    def delete(self, cid: str) -> bool:
        n = len(self._items)
        self._items = [c for c in self._items if c["id"] != cid]
        if len(self._items) != n:
            self._save()
            return True
        return False

    @_locked
    def set_summary(self, cid: str, summary: str) -> None:
        """Bağlam sıkıştırma özetini konuşmaya kalıcı yazar."""
        c = self.get(cid)
        if c is not None:
            c["summary"] = summary
            self._save()

    @_locked
    def get_summary(self, cid: str) -> str:
        c = self.get(cid)
        return str((c or {}).get("summary") or "")

    @_locked
    def history(self, cid: str, limit: int = 10) -> list[dict[str, str]]:
        """Son turları model_messages biçimine çevir.

        N1: kullanıcının bağlamdan düşürdüğü mesaj indeksleri (`excluded_indexes`)
        burada elenir; indeksler konuşmadaki ham mesaj listesine göredir.
        """
        c = self.get(cid)
        if not c:
            return []
        excluded = {i for i in c.get("excluded_indexes", [])
                    if isinstance(i, int)}
        return [{"role": m["role"], "content": m["content"]}
                for i, m in enumerate(c["messages"])
                if i not in excluded and i >= len(c["messages"]) - limit * 2
                and m["role"] in ("user", "assistant")]
