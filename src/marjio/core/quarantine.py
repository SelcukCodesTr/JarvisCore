"""Karantina hattı — üçüncü taraf / indirilen kodun güvenli kabulü.

Akış (MARJIO skill_service fikrinin Marjio uyarlaması):
  submit → statik tarama → pending → kullanıcı onayı → approved
Onaylanmadan kod çalıştırılmaz/entegrasyon yapılmaz. Her adım journal'a
yazılır; kararlar geri alınabilir (reject dosyayı siler).
"""

from __future__ import annotations

import ast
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

# B2 — regex tabanlı tarama kolayca atlatılıyordu. Python dosyalarında
# AST ile çağrı/import düğümlerini de denetle.
_PY_DANGEROUS_NAMES = {"eval", "exec", "compile", "__import__"}
_PY_DANGEROUS_MODULES = {
    "subprocess", "socket", "urllib", "requests", "http", "ftplib",
    "smtplib", "pickle", "marshal", "importlib", "base64", "ctypes",
    "multiprocessing", "webbrowser",
}
_PY_DANGEROUS_METHODS = {
    "system", "popen", "run", "Popen", "call", "check_output",
    "check_call", "spawn", "spawnl", "urlopen", "loads", "load",
    "urlretrieve", "Request", "create_connection",
}


def _ast_root(node: ast.AST) -> str:
    """`a.b.c` zincirinin kök ismi (örn. subprocess.run → subprocess)."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else ""


def _ast_findings(tree: ast.AST) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Name) and fn.id in _PY_DANGEROUS_NAMES:
                found.append(f"dinamik kod çağrısı: {fn.id}()")
            elif isinstance(fn, ast.Attribute):
                root = _ast_root(fn.value)
                if (root in _PY_DANGEROUS_MODULES
                        and fn.attr in _PY_DANGEROUS_METHODS):
                    found.append(f"tehlikeli çağrı: {root}.{fn.attr}()")
        elif isinstance(node, ast.Import):
            for mod in (a.name for a in node.names):
                root = mod.split(".")[0]
                if root in _PY_DANGEROUS_MODULES:
                    found.append(f"tehlikeli modül importu: {root}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in _PY_DANGEROUS_MODULES:
                found.append(f"tehlikeli modül importu: {root}")
    return list(dict.fromkeys(found))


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
    """Statik tarama: regex + (Python için) AST; bulgu listesi döndürür.

    Tarama yapılamayan dosyalar (ikili/çok büyük/okunamayan) artık
    'temiz' sayılmaz — insan onayı zorunludur.
    """
    findings: list[str] = []
    suffix = path.suffix.lower()
    try:
        size = path.stat().st_size
    except OSError:
        return ["dosya okunamadı — insan onayı gerekli"]
    if suffix not in _TEXT_EXT or size > _MAX_BYTES:
        return ["ikili/büyük dosya — statik tarama yapılamadı, "
                "insan onayı gerekli"]
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ["dosya okunamadı — insan onayı gerekli"]
    for pat, label in _BANNED_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            findings.append(label)
    if suffix == ".py":
        try:
            findings.extend(_ast_findings(ast.parse(text)))
        except SyntaxError as e:
            findings.append(f"Python sözdizimi hatası (satır {e.lineno}) — "
                            "statik tarama doğrulanamadı")
    return list(dict.fromkeys(findings))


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
            data={"id": qid, "origin": origin, "auto": auto,
                  "domain": "karantina"})
        return {"ok": True, "record": rec}

    def list(self) -> list[dict[str, Any]]:
        meta = _meta_load()
        return sorted(meta.values(), key=lambda r: -r.get("created_at", 0))

    def get(self, qid: str) -> dict[str, Any] | None:
        return _meta_load().get(qid)

    _TEXT_SUFFIXES = {
        ".py", ".js", ".ts", ".jsx", ".tsx", ".md", ".txt", ".json",
        ".html", ".htm", ".css", ".yml", ".yaml", ".xml", ".csv",
        ".ini", ".cfg", ".conf", ".sh", ".bash", ".ps1", ".bat",
        ".cmd", ".log", ".sql", ".toml", ".env", ".gitignore",
    }
    _PREVIEW_BYTES = 8 * 1024

    def content(self, qid: str) -> dict[str, Any]:
        """Onay öncesi dosya önizlemesi — metin dosyalarında ilk 8 KB,
        ikili dosyalarda yalnızca meta döner (içerik asla ham
        gönderilmez)."""
        rec = self.get(qid)
        if not rec:
            return {"ok": False, "error": "Kayıt yok"}
        out = {"ok": True, "id": qid, "name": rec.get("name"),
               "bytes": rec.get("bytes"), "findings": rec.get("findings"),
               "verdict": rec.get("verdict")}
        path = Path(rec.get("path") or "")
        if path.suffix.lower() not in self._TEXT_SUFFIXES \
                or not path.exists():
            out["binary"] = True
            return out
        try:
            raw = path.read_bytes()[: self._PREVIEW_BYTES]
            out["text"] = raw.decode("utf-8", errors="replace")
            out["truncated"] = path.stat().st_size > len(raw)
        except OSError as e:
            out["binary"] = True
            out["error"] = str(e)
        return out

    def delete(self, qid: str) -> dict[str, Any]:
        """Kayıt + karantina dosyasını siler (red kararı zaten dosyayı
        silmiş olabilir — missing_ok)."""
        meta = _meta_load()
        rec = meta.pop(qid, None)
        if rec is None:
            return {"ok": False, "error": "Kayıt yok"}
        try:
            Path(rec.get("path") or "").unlink(missing_ok=True)
        except OSError:
            pass
        _meta_save(meta)
        self.journal.append("security",
                            f"Karantina kaydı silindi: {rec.get('name')}",
                            data={"id": qid, "domain": "karantina"})
        return {"ok": True}

    def purge(self, *, pending: bool = False) -> dict[str, Any]:
        """Toplu temizlik — varsayılan yalnızca kararı verilmiş
        (approved/rejected) kayıtları siler; pending=True ile bekleyenler
        de dahil edilir."""
        meta = _meta_load()
        doomed = [qid for qid, r in meta.items()
                  if pending or r.get("verdict") != "pending"]
        for qid in doomed:
            rec = meta.pop(qid)
            try:
                Path(rec.get("path") or "").unlink(missing_ok=True)
            except OSError:
                pass
        _meta_save(meta)
        if doomed:
            self.journal.append(
                "security", f"Karantina temizlendi: {len(doomed)} kayıt",
                data={"ids": doomed[:20], "domain": "karantina"})
        return {"ok": True, "removed": len(doomed)}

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
                                data={"id": qid, "domain": "karantina"})
        else:
            rec["verdict"] = "rejected"
            rec["decided_at"] = time.time()
            try:
                Path(rec["path"]).unlink(missing_ok=True)
            except OSError:
                pass
            self.journal.append("security",
                                f"Karantina reddedildi: {rec['name']}",
                                data={"id": qid, "domain": "karantina"})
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
