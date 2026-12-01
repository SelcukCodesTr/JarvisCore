"""Edit coherence ledger — modelin dosya hakkındaki bilgisi taze mi?

Neox/Claude Code deseni: her dosya için son bilinen (mtime_ns, size)
tutulur. edit_file/multi_edit/apply_patch 'old' metni bulamayınca
modeli tahminle yamamaya değil, duruma göre kesin yönlendirmeye
zorlar:

- ``unread``  → dosya bu oturumda hiç okunmadı; 'old' büyük olasılıkla
  uydurma → "önce read_file"
- ``stale``   → dosya son okumadan sonra değişti → "yeniden oku"
- ``fresh``   → model güncel içeriği biliyor ama metin yok → en yakın
  satırı satır numarasıyla göster (kesin not_found triage'si)
- ``missing`` → dosya yok

Ledger ToolLayer örneğine bağlıdır (oturum ömrü) — süreç yeniden
başlarsa sıfırlanır; bu kasıtlı, "önceki oturumda okudum" bilgisi
güvenilir değil.
"""

from __future__ import annotations

import difflib
import os
import re
import time
from pathlib import Path
from typing import Any

# Salt-okuma kabuk komutları — run_command dedup'ında kullanılır
# (runautopsy._CMD_READ_RE ile aynı desen; tek kaynak burası).
_CMD_READ_RE = re.compile(
    r"(get-content|select-string|dir\b|ls\b|get-childitem|type\b|"
    r"cat\b|findstr|gc\b)", re.IGNORECASE)


def is_probably_readonly(command: str) -> bool:
    return bool(_CMD_READ_RE.search(str(command or "")))


class ReadLedger:
    """path → {"mtime_ns","size","served"} son bilinen durum.

    ``served``: bu içerik model'e tam olarak sunuldu mu? note_write
    sonrası False olur — ilk read_file tam içerik verir, sonraki
    aynı-içerik okumalar (ajan bağlamında) stub'a düşer.
    ``epoch``: her note_write'ta artar — komut-cache gibi
    "bizim yazmamızdan beri değişmedi" güvencesi isteyenler için.
    """

    def __init__(self) -> None:
        self._seen: dict[str, dict[str, Any]] = {}
        self._epoch = 0

    @property
    def epoch(self) -> int:
        return self._epoch

    @staticmethod
    def _key(path: Path | str) -> str:
        return os.path.normcase(str(path))

    def note_read(self, path: Path | str, *, served: bool = True) -> None:
        try:
            st = Path(path).stat()
            self._seen[self._key(path)] = {
                "mtime_ns": st.st_mtime_ns, "size": st.st_size,
                "served": served}
        except OSError:
            pass

    def note_write(self, path: Path | str) -> None:
        # Yazma sonrası içerik değişti — tam bir kez sunulmalı.
        self._epoch += 1
        self.note_read(path, served=False)

    def forget(self, path: Path | str) -> None:
        k = self._key(path)
        self._seen.pop(k, None)
        # Alt yolları da temizle (dizin silme/taşıma)
        pref = k + os.sep
        for kk in [x for x in self._seen if x.startswith(pref)]:
            self._seen.pop(kk, None)

    def status(self, path: Path | str) -> str:
        """unread | stale | fresh | missing"""
        try:
            st = Path(path).stat()
        except OSError:
            return "missing"
        ent = self._seen.get(self._key(path))
        if ent is None:
            return "unread"
        if ent.get("mtime_ns") == st.st_mtime_ns \
                and ent.get("size") == st.st_size:
            return "fresh"
        return "stale"

    def is_served(self, path: Path | str) -> bool:
        """Bu içerik (mtime+size) daha önce tam olarak sunuldu mu?"""
        ent = self._seen.get(self._key(path))
        if not ent or not ent.get("served"):
            return False
        try:
            st = Path(path).stat()
        except OSError:
            return False
        return (ent.get("mtime_ns") == st.st_mtime_ns
                and ent.get("size") == st.st_size)


def closest_line(text: str, old: str) -> dict[str, Any] | None:
    """``old``'un dosyadaki en yakın satırını bulur.

    İlk anlamlı satır referans alınır; satır-bazlı SequenceMatcher
    ile ≥0.55 benzerlikte eşleşme döner — model 'old'u uydururken
    gerçek içeriği görsün diye satır no + snippet verir.
    """
    lines = text.splitlines()
    probe = next((l.strip() for l in old.splitlines() if l.strip()), "")
    if not probe or not lines:
        return None
    best_i, best_r = -1, 0.0
    for i, line in enumerate(lines):
        r = difflib.SequenceMatcher(None, probe[:120],
                                    line.strip()[:120]).ratio()
        if r > best_r:
            best_i, best_r = i, r
    if best_i < 0 or best_r < 0.55:
        return None
    return {"line": best_i + 1,
            "text": lines[best_i].strip()[:160],
            "similarity": round(best_r, 2)}


def not_found_payload(path: Path | str, status_: str, text: str,
                      old: str, *, what: str = "eski metin"
                      ) -> dict[str, Any]:
    """'bulunamadı' hatasını coherence durumuyla zenginleştirir."""
    out: dict[str, Any] = {"coherence": status_}
    if status_ == "unread":
        out["error"] = (f"{what} dosyada bulunamadı — ve bu dosya bu "
                        "oturumda hiç okunmadı; metin büyük olasılıkla "
                        "uydurma.")
        out["hint"] = ("Önce read_file ile güncel içeriği alın, sonra "
                       "'old' metnini dosyadaki gerçek satırlardan "
                       "birebir kopyalayın.")
    elif status_ == "stale":
        out["error"] = (f"{what} dosyada bulunamadı — dosya son "
                        "okumanızdan sonra değişmiş.")
        out["hint"] = ("Yeniden read_file ile güncel içeriği alın; "
                       "önceki 'old' metni artık geçerli olmayabilir.")
    elif status_ == "missing":
        out["error"] = f"Dosya yok: {path}"
    else:
        out["error"] = f"{what} dosyada bulunamadı."
        near = closest_line(text, old)
        if near:
            out["hint"] = (f"En yakın satır ~{near['line']}: "
                           f"{near['text']!r} — 'old' metnini dosyadaki "
                           "gerçek içeriğe göre düzeltin "
                           f"(benzerlik {near['similarity']}).")
        else:
            out["hint"] = ("Dosyayı read_file ile yeniden okuyup "
                           "'old' metnini birebir kopyalayın.")
    return out
