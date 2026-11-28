"""Model adi + sistem-kurulum kurallari — orc_rules.py'den ayrildi (Faz C17).

`_model_name_ok`/`_system_install_rule` model secimi ve paket
kurulum niyetlerini yakalar. Saf fonksiyonlar.
"""
from __future__ import annotations

import re

def _model_name_ok(cand: str) -> bool:
    """switch_model adayının gerçek bir model adına benzeyip
    benzemediğini denetler — uzun doğal cümleler intent'i
    yanlışlıkla tetiklemesin ('hızlı sistem...' → model arama)."""
    c = (cand or "").strip()
    if not (2 <= len(c) <= 40):
        return False
    if len(c.split()) > 5:
        return False
    return True


# Çıplak model-adı kuralında kabul edilen token'lar — rakam içerenler
# (30b, 4.6) ayrıca geçer; geri kalanı bu kümede olmalı.
_MODELISH_TOKENS = frozenset("""
qwen llama gemma glm deepseek mistral phi coder code vl vision ornith
gpt claude falcon yi mini pro flash turbo next base instruct chat
kod yazilim model ai llm moe nb xl large small tiny huge air
""".split())
# Sistem aracı kurulum aliasları — "node.js kur" gibi istekler model
# turu (sorma/teşhis döngüsü) yerine doğrudan winget hattına bağlanır.
_SYS_INSTALL_ALIASES = {
    "node.js": "node.js", "nodejs": "nodejs", "node": "node",
    "npm": "npm", "npx": "npx", "python": "python", "python3": "python",
    "git": "git", "ffmpeg": "ffmpeg", "docker": "docker",
    "go": "go", "golang": "golang", "rust": "rust", "rustup": "rustup",
    "java": "java", "jdk": "jdk", "uv": "uv", "cmake": "cmake",
}
_SYS_INSTALL_ALIAS_RE = re.compile(
    r"\b(" + "|".join(sorted((re.escape(a) for a in _SYS_INSTALL_ALIASES),
                            key=len, reverse=True)) + r")\b")


def _system_install_rule(low: str) -> dict | None:
    """'X kur/yükle/install' → system_install niyeti (deterministik).

    Model turuna bırakılırsa kurulum istekleri 'sorma/teşhis' döngüsüne
    girer (Node.js vakası); burada winget kurulum hattına doğrudan
    bağlanır. Alias yoksa None → model/ajan halleder.
    """
    # "install"/"kur" fiili URL/yol içinde geçebilir ("/api/x/install") —
    # öncesi / veya \ olan eşleşmeleri ele.
    verbs = list(re.finditer(
        r"(?<![/\\])\b(kur\w*|yukle\w*|install\w*|ekle\w*)\b", low))
    if not verbs:
        return None
    # "node nedir", "git kullanımı" gibi bilgi soruları elenir —
    # kurulum fiili şart.
    m = _SYS_INSTALL_ALIAS_RE.search(low)
    if not m:
        return None
    # Fiil ile alias birbirine yakın olmalı. Aksi halde
    # ".../skillpacks/install ... python X.py çalıştır" gibi mesajlarda
    # alakasız fiil+alias çakışması winget kurulumunu tetikliyordu.
    a0, a1 = m.span()
    for v in verbs:
        v0, v1 = v.span()
        gap = max(v0 - a1, a0 - v1, 0)
        if gap <= 48:
            return {"tool": "system_install",
                    "name": _SYS_INSTALL_ALIASES[m.group(1)]}
    return None


