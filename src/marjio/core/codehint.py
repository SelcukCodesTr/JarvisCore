"""Kod keşif ipuçları — ajana deterministik 'ilgili dosyalar' önerisi.

run_agent başında, fs_root bir proje kökü ise kullanıcı isteğindeki
anlamlı token'ları proje dosya yolları + (sınırlı) içerik taramasıyla
eşleştirir ve en iyi adayları `[SİSTEM: ...]` notu olarak bağlama
ekler. Amaç: modelin run ortasında yanlış dosyaları okuyup
read-churn'a düşmesini önlemek — Devin'in code_search alt ajanının
deterministik karşılığı.

Maliyet kontrollü: en fazla ~4000 dosya yolu taranır; içerik taraması
yalnızca yol eşleşmesi zayıfsa ve kod-dokusu uzantılarında, dosya
başına ilk 8KB ile sınırlıdır. Yan etki yok — salt okuma.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

_SKIP_DIRS = {
    ".git", ".venv", "venv", "node_modules", "__pycache__",
    ".idea", ".pytest_cache", "dist", "build", ".next", "out",
    "target", ".gradle", "vendor", ".tox", "env",
}
_MAX_FILES = 4000
_MAX_HINTS = 8
_CONTENT_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".json",
    ".md", ".yml", ".yaml", ".toml", ".txt", ".sql", ".go", ".rs",
    ".java", ".cs", ".cpp", ".c", ".h", ".sh", ".ps1", ".bat",
}
_CONTENT_HEAD = 8192
_CONTENT_FILES = 250

_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.\-/]{2,}")
# Kullanıcı metninde kod-yolu/token kokan parçalar öncelikli
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
_STOP = {
    "ve", "ile", "için", "icin", "bir", "bu", "şu", "su", "ama",
    "veya", "the", "and", "for", "you", "your", "lütfen", "lutfen",
    "yap", "yapar", "misin", "mısın", "eder", "et", "olan", "olarak",
    "gibi", "daha", "çok", "cok", "ben", "benim", "her", "tüm", "tum",
    "nasıl", "nasil", "neden", "ne", "mi", "mı", "mu", "mü", "da",
    "de", "ki", "göre", "gore", "kadar", "sonra", "önce", "once",
    "dosya", "klasör", "klasor", "proje", "içindeki", "icindeki",
    "içeride", "iceride", "okuyup", "yaz", "düzelt", "duzelt",
    "göster", "goster", "listele", "bul", "ara", "kontrol", "et",
}


def _tokens(text: str) -> list[str]:
    """Anlamlı arama token'ları — stop-word'ler ve çok kısa parçalar
    elenir; dosya-adı gibi noktalamalı token'lar öne alınır."""
    toks: list[str] = []
    for m in _TOKEN_RE.finditer(text or ""):
        t = m.group(0).strip("._-/")
        if len(t) < 3:
            continue
        low = t.lower()
        if low in _STOP or low in {"http", "https", "www"}:
            continue
        toks.append(t)
    # tekille (büyük/küçük harf duyarsız)
    seen: set[str] = set()
    out: list[str] = []
    for t in toks:
        k = t.lower()
        if k not in seen:
            seen.add(k)
            out.append(t)
    return out[:12]


def _iter_files(root: Path):
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in _SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            if count >= _MAX_FILES:
                return
            count += 1
            yield Path(dirpath) / fn


def hints(user_text: str, root: str | Path,
          limit: int = _MAX_HINTS) -> list[str]:
    """İstek için en ilgili proje dosyalarının göreli yollarını döner.

    Skorlama: token dosya adına +4, yol parçalarına +2, içerik
    başlığına +1 (içerik yalnız yol eşleşmesi zayıfsa taranır).
    """
    try:
        root = Path(root).resolve()
    except Exception:
        return []
    if not root.is_dir():
        return []
    toks = _tokens(user_text)
    if not toks:
        return []
    low_toks = [t.lower() for t in toks]

    scored: dict[str, int] = {}
    paths: dict[str, str] = {}
    for f in _iter_files(root):
        try:
            rel = str(f.relative_to(root)).replace("\\", "/")
        except ValueError:
            continue
        parts = rel.lower().split("/")
        score = 0
        name = parts[-1]
        for t, lt in zip(toks, low_toks):
            if lt == name.rsplit(".", 1)[0].lower() or lt in name.lower():
                score += 4
            elif any(lt in p for p in parts[:-1]):
                score += 2
        if score:
            scored[rel] = score
            paths[rel] = rel

    # Yol eşleşmesi zayıfsa içerik başlığına bak (sınırlı)
    if len(scored) < 3:
        scanned = 0
        for f in _iter_files(root):
            if scanned >= _CONTENT_FILES:
                break
            if f.suffix.lower() not in _CONTENT_EXTS:
                continue
            try:
                rel = str(f.relative_to(root)).replace("\\", "/")
            except ValueError:
                continue
            if rel in scored:
                continue
            try:
                head = f.read_text(encoding="utf-8",
                                   errors="replace")[:_CONTENT_HEAD].lower()
            except OSError:
                continue
            scanned += 1
            hits = sum(1 for lt in low_toks if lt in head)
            if hits:
                scored[rel] = scored.get(rel, 0) + hits

    if not scored:
        return []
    top = sorted(scored.items(), key=lambda kv: (-kv[1], kv[0]))
    return [p for p, _ in top[:limit] if scored[p] > 0]


def note(user_text: str, root: str | Path) -> str:
    """Bağlama eklenecek tek satırlık ipucu metni; aday yoksa ''."""
    hs = hints(user_text, root)
    if not hs:
        return ""
    return ("[SİSTEM: Proje keşif ipucu — istekle ilişkili olabilecek "
            "dosyalar (kesin değil, doğrula): "
            + ", ".join(hs[:6]) + "]")
