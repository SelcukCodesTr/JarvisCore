"""Karantina hattı — üçüncü taraf / indirilen kodun güvenli kabulü.

Akış (JARVIS skill_service fikrinin JarvisCore uyarlaması):
  submit → statik tarama → pending → kullanıcı onayı → approved
Onaylanmadan kod çalıştırılmaz/entegrasyon yapılmaz. Her adım journal'a
yazılır; kararlar geri alınabilir (reject dosyayı siler).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any

from .journal import Journal

DATA = Path(__file__).resolve().parents[3] / "data"
QUAR_DIR = DATA / "quarantine"
META_FILE = QUAR_DIR / "_meta.json"

# Statik taramada yakalanan tehlikeli desenler — bulgu varsa pending
# kalır ve onay ekranında listelenir.
_BANNED_PATTERNS: list[tuple[str, str]] = [
    (r"\beval\s*\(|\bexec\s*\(", "dinamik kod çalıştırma"),
    (r"subprocess[^)]*shell\s*=\s*True", "shell=True alt süreci"),
    (r"os\.system\s*\(", "os.system çağrısı"),
    (r"__import__\s*\(|importlib", "dinamik import"),
    (r"base64\.b64decode|marshal\.loads|pickle\.loads", "obfuscation/ deser"),
    (r"powershell|cmd\.exe|/c\s+del|format\s+[a-z]:", "sistem komutu"),
    (r"(api[_-]?key|secret|password|token)\s*=\s*['\"][^'\"]{8,}",
     "gömülü sır/anahtar"),
    (r"socket\.|ftplib|smtplib|requests\.post", "ağ çıkışı şüphesi"),
]

_TEXT_EXT = {".py", ".js", ".ts", ".ps1", ".bat", ".cmd", ".sh", ".rb",
             ".php", ".java", ".cs", ".go", ".rs", ".txt", ".md", ".json"}
_MAX_BYTES = 512 * 1024  # tarama için üst sınır


def _meta_load() -> dict[str, Any]:
    if META_FILE.exists():
        try:
            return json.loads(META_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _meta_save(meta: dict[str, Any]) -> None:
    QUAR_DIR.mkdir(parents=True, exist_ok=True)
    META_FILE.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                         encoding="utf-8")


def _scan(path: Path) -> list[str]:
    """Dosyada banned-pattern taraması; bulgu listesi döndürür."""
    findings: list[str] = []
    if path.suffix.lower() not in _TEXT_EXT or path.stat().st_size > _MAX_BYTES:
        return findings
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return findings
    for pat, label in _BANNED_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            findings.append(label)
    return findings


class Quarantine:
    """Karantina kayıtlarının kaydı ve kararları."""

    def __init__(self, journal: Journal | None = None) -> None:
        self.journal = journal or Journal(DATA / "journal.jsonl")

    def submit(self, source: str | Path, *, name: str | None = None,
               origin: str = "") -> dict[str, Any]:
        """Dosyayı karantinaya alır; tarama sonucuyla pending kaydı açar."""
        src = Path(source)
        if not src.exists():
            return {"ok": False, "error": f"Dosya yok: {src}"}
        QUAR_DIR.mkdir(parents=True, exist_ok=True)
        qid = hashlib.sha1(
            f"{src}:{time.time()}".encode()).hexdigest()[:12]
        dest = QUAR_DIR / f"{qid}{src.suffix.lower()}"
        shutil.copy2(src, dest)
        findings = _scan(dest)
        # Otomasyon: temiz tarama (0 bulgu) otomatik onaylanır; bulgulu
        # kayıtlar insan onayı bekler — kırmızı çizgi korunur.
        auto = not findings
        rec = {
            "id": qid, "name": name or src.name, "origin": origin,
            "path": str(dest), "sha256": _sha256(dest),
            "bytes": dest.stat().st_size,
            "findings": findings,
            "verdict": "approved" if auto else "pending",
            "created_at": time.time(),
            "decided_at": time.time() if auto else None,
            "history": [{"ts": time.time(),
                         "event": "auto-approved" if auto else "submitted",
                         "findings": len(findings)}],
        }
        meta = _meta_load()
        meta[qid] = rec
        _meta_save(meta)
        self.journal.append(
            "security",
            f"Karantina {'otomatik onay' if auto else 'bekliyor'}: "
            f"{rec['name']} ({len(findings)} bulgu)",
            data={"id": qid, "origin": origin, "auto": auto})
        return {"ok": True, "record": rec}

    def list(self) -> list[dict[str, Any]]:
        meta = _meta_load()
        return sorted(meta.values(), key=lambda r: -r.get("created_at", 0))

    def get(self, qid: str) -> dict[str, Any] | None:
        return _meta_load().get(qid)

    def decide(self, qid: str, approve: bool) -> dict[str, Any]:
        """Onay → approved; red → dosya silinir, kayıt rejected."""
        meta = _meta_load()
        rec = meta.get(qid)
        if not rec:
            return {"ok": False, "error": "Kayıt yok"}
        ev = "approved" if approve else "rejected"
        rec.setdefault("history", []).append(
            {"ts": time.time(), "event": ev})
        if approve:
            rec["verdict"] = "approved"
            rec["decided_at"] = time.time()
            self.journal.append("security",
                                f"Karantina onaylandı: {rec['name']}",
                                data={"id": qid})
        else:
            rec["verdict"] = "rejected"
            rec["decided_at"] = time.time()
            try:
                Path(rec["path"]).unlink(missing_ok=True)
            except OSError:
                pass
            self.journal.append("security",
                                f"Karantina reddedildi: {rec['name']}",
                                data={"id": qid})
        meta[qid] = rec
        _meta_save(meta)
        return {"ok": True, "record": rec}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# Tekil örnek — server/app.py import eder.
quarantine = Quarantine()
