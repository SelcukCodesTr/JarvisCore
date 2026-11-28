"""orc_rules icin yol/dizin yardimcilari — orc_rules.py'den ayrildi (Faz C17).

Kural oncelik zincirine dokunmaz; saf regex+Path yardimcilari.
orchestrator.py bunlari orc_rules facade'i uzerinden yeniden disari aktarir.
"""
from __future__ import annotations

import re
from pathlib import Path

from .orc_claims import _fold

_PATH_RE = re.compile(r"(?:[A-Za-z]:[\\/][^\s\"']+|\\\\[^\s\"']+|[\w.\-]+[\\/][\w.\-\\/]+|[\w.\-]+\.(?:py|txt|md|json|js|ts|html|css|bat|yml|yaml|toml|ini|cfg|log|csv|xml))", re.IGNORECASE)
def normalize_path(p: str) -> str:
    """Kullanıcı yol yazımındaki tipik hataları düzeltir.

    "C\\Klasor" → "C:\\Klasor", "C:Klasor" → "C:\\Klasor".
    """
    s = (p or "").strip().strip("\"'")
    if len(s) >= 2 and s[0].isalpha() and s[1] == "\\":
        return s[0] + ":" + s[1:]
    if len(s) >= 3 and s[0].isalpha() and s[1] == ":" \
            and s[2] not in "\\/":
        return s[:2] + "\\" + s[2:]
    return s
def _find_path(text: str) -> str | None:
    m = _PATH_RE.search(text)
    return normalize_path(m.group(0).rstrip(".,;:!?")) if m else None
_DIR_STOP = {"klasor", "klasoru", "klasorun", "klasorunde", "klasorde",
             "dizin", "folder", "klasorler", "klasorleri", "bir", "iki",
             "ve", "ile", "icin", "yeni", "olan", "olarak", "tamam",
             "yolu", "yol", "su", "bu", "o", "da", "de", "mi", "mi",
             "musun", "misin", "lutfen", "bana", "simdi", "ste", "istiyorum",
             "olustur", "yarat", "ekle", "yap", "ac", "altina", "icinde",
             "icerisine", "icine", "ustune", "2", "3", "4", "5", "6"}
def _dir_names(low: str) -> list[str]:
    """'klasör oluştur' metninden klasör adlarını çıkarır."""
    names: list[str] = []
    # açık liste kalıpları: "ilki X diğeri Y", "X ve Y klasör(ler)"
    for m in re.finditer(r"ilki\s+([^\s,;]+?)\s+di[ğg]eri\s+([^\s,;]+)", low):
        names += [m.group(1), m.group(2)]
    for m in re.finditer(r"([^\s,;]+?)\s+ve\s+([^\s,;]+?)\s+klas", low):
        names += [m.group(1), m.group(2)]
    vm = re.search(r"(olustur\w*|yarat\w*|ekle\w*|mkdir|yap\b|hazirla\w*)", low)
    if vm:
        # fiilden ÖNCEKİ son "X klasör" bahsi → nesne ("game klasörü oluştur")
        window = low[max(0, vm.start() - 90):vm.start()]
        hits = [m.group(1) for m in re.finditer(
            r"([\wçğıöşü]+)\s+klas[öo]r\w*", window)]
        hits = [h for h in hits if h not in _DIR_STOP and not h.isdigit()]
        if hits:
            names.append(hits[-1])
        # fiilden SONRAKİ "X klasörü" ("oluştur: game klasörü")
        tail = low[vm.end():vm.end() + 60]
        for m in re.finditer(r"([\wçğıöşü]+)\s+klas[öo]r\w*", tail):
            w = m.group(1)
            if w not in _DIR_STOP and not w.isdigit():
                names.append(w)
    seen, out = set(), []
    for n in names:
        n = n.strip("\"'.").strip()
        if n and n not in seen and n not in _DIR_STOP and not n.isdigit():
            seen.add(n)
            out.append(n)
    return out
_FILE_EXT_RE = re.compile(
    r"\.(py|txt|md|json|js|ts|html|css|bat|yml|yaml|toml|ini|cfg|log|"
    r"csv|xml|exe|dll|png|jpe?g|gif|mp3|mp4|wav|pdf|zip|gguf|onnx)$",
    re.IGNORECASE)
def _dir_chain(low: str) -> str:
    """'A klasörünün içindeki B klasörüne C klasörü' zincirini yol yapar."""
    hits = [(m.group(1), m.group(2) or "")
            for m in re.finditer(
                r"([\wçğıöşü]+)\s+klas[öo]r\w*\s*"
                r"(iceris\w*|altin\w*|icine|icinde|altinda)?", low)]
    hits = [(n, c) for n, c in hits
            if n not in _DIR_STOP and not n.isdigit()]
    if len(hits) < 2:
        return ""
    chain = [hits[-1][0]]
    for n, c in reversed(hits[:-1]):
        if not c:
            return ""
        chain.insert(0, n)
    return "\\".join(chain)
def _dir_targets(msg: str, low: str) -> list[str]:
    """'klasör oluştur' isteklerinden hedef yol listesi çıkarır."""
    raw = []
    for m in _PATH_RE.finditer(msg):
        p = normalize_path(m.group(0).rstrip(".,;:!?"))
        # dosya gibi görünen yollar klasör hedefi olamaz ("not.txt oluştur")
        if p not in raw and not _FILE_EXT_RE.search(p):
            raw.append(p)
    names = _dir_names(low)

    def is_abs(p: str) -> bool:
        return bool(re.match(r"^([A-Za-z]:[\\/]|\\\\)", p))

    # taban yol: "X içerisine/altına/içinde" kalıbından önce gelen yol
    base = ""
    for m in _PATH_RE.finditer(msg):
        tail = _fold(msg[m.end():m.end() + 40])
        if re.search(r"(icerisine|icine|altina|icinde|altinda|ustune)", tail):
            base = normalize_path(m.group(0).rstrip(".,;:!?"))
            break

    abs_paths = [p for p in raw if is_abs(p) and p != base]
    rel_paths = [p for p in raw if not is_abs(p) and p != base]

    # iç-içe klasör zinciri: "C içindeki Marjio klasörünün içindeki
    # proje klasörüne game klasörü" → C:\JarvisCore\proje\game
    chain = _dir_chain(low)
    if chain:
        if abs_paths:
            return abs_paths
        drv = re.match(r"^([a-zçğıöşü])\s+iceris", low)
        prefix = drv.group(1).upper() + ":\\" if drv else ""
        return [prefix + chain]

    if abs_paths:
        # mutlak hedef yollar açıkça verilmiş — iç içe yolları mkdir -p çözer
        return abs_paths
    if base:
        out = [str(Path(base) / n) for n in names]
        out += [str(Path(base) / rp) for rp in rel_paths]
        return list(dict.fromkeys(out))
    if rel_paths:
        return rel_paths
    return names
