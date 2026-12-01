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


# "X modeli" kalıbında X olarak gelen yaygın Türkçe başlar — "veri
# modeli", "iş modeli", "proje planı" gibi sıradan bileşik isimler
# switch_model'i tetiklemesin. _fold'lu (ASCII) biçimler.
_NONMODEL_HEADS = frozenset("""
veri dil is isci proje plan sistem yapi kavram mantik fizik cizim
grafik karakter oyun rol gelir gider maliyet butce tasarim surec
akis durum evren dunya hikaye senaryo ekosistem mental isleyis
cozum yol harita marka urun musteri ekip kisisel resmi akademik
saglik egitim finans hukuk muhendislik isletme yonetisim
kendi bu su o her yeni ana ilk son diger baska boyle suki odunc
paket modul sablon tema stil duzen bilesen widget eklenti uygulama
servis api veri tabani erisim yetki guvenlik kalite
olcek performans kapasite verimlilik maliyet fayda zarar risk
strateji politika prosedur standart protokol sozlesme rapor
sunum teklif butce kaynak insan makine dogal yapay zeka
""".split())


def _switch_cand_ok(cand: str) -> bool:
    """switch_model adayının gerçekçi bir model adı olup olmadığını
    denetler. `_model_name_ok` yalnız uzunluk/kelime-sayısı bakar —
    "veri modeli oluştur" gibi istekler "veri"yi model adı sanıp
    FP üretiyordu.

    Kurallar:
    - Tüm token'lar _NONMODEL_HEADS'teyse ret ("veri", "iş planı").
    - Tek token serbest — kullanıcı alias'ı ("hızlı" gibi) model-
      imzasız olabilir; ama baş-listesindeyse yine elenir.
    - Çok tokenlı aday en az bir model-imzalı token taşımalı
      (rakam veya _MODELISH_TOKENS) — "qwen 3 coder" geçer,
      "gunluk tutma uygulamasi veri" elenir.
    """
    c = (cand or "").strip()
    if not _model_name_ok(c):
        return False
    toks = [t for t in c.split() if t]
    if not toks:
        return False
    lt = [t.lower() for t in toks]
    if all(t in _NONMODEL_HEADS for t in lt):
        return False
    if len(lt) == 1:
        return True
    return any(any(ch.isdigit() for ch in t) or t in _MODELISH_TOKENS
               for t in lt)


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


