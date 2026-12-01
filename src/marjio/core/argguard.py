"""Tool-args grounding guardrail — uydurma credential/URL yakalama.

Saha bulgusu: model Formspree form action'ına context'te HİÇ geçmeyen
bir ID uydurdu (``formspree.io/f/xayz0nqz``). claimverify final metni
diskle karşılaştırır ama araç argümanlarına (write_file content'i,
run_command gövdesi) bakmaz — uydurma değer dosyaya yazılır, sonra
iddia "doğrulanmış" görünür.

Kural basit ve deterministik: araç argümanlarındaki **hassas
görünümlü değerler** (bilinen token prefix'leri, sır taşıyan URL
path/query segmentleri, key=/token=/secret= parametreleri) oturum
bağlamında (kullanıcı mesajları + önceki araç çıktıları + okunmuş
dosya içerikleri) **birebir geçmiyorsa** uyarı üretilir. Engel
değil, advisory — değer meşru olabilir (kullanıcı az önce verdi,
önceki oturumda yazıldı); model uyarıyı görüp doğrular veya kullanıcıya
sorar.

Bağlam kör noktası: bu oturumda HİÇ okunmamış bir dosyadaki mevcut
ID'yi koruyan edit'ler uyarı üretebilir — bu kabul edilebilir bir
false-positive (model dosyayı okuyup tekrar denerse uyarı kalkar).
"""

from __future__ import annotations

import re
from typing import Any

# Bilinen secret/token prefix'leri — sağlayıcı başına desen.
_KNOWN_TOKEN_RES = [
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}\b"),          # OpenAI-ish
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),               # GitHub
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),            # Slack
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),                   # Google API
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                         # AWS access key
    re.compile(r"\bya29\.[0-9A-Za-z_\-]{20,}\b"),               # Google OAuth
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----"),
    re.compile(r"\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|"
               r"client[_-]?secret|bearer)\s*[:=]\s*"
               r"[A-Za-z0-9_\-\.]{12,}", re.I),
]

# Sır taşıyan URL'ler: form backend'leri (/f/ID), key/token query'si,
# webhook uçları. Bare 'api.' KASITLI YOK — meşru API endpoint'leri
# (api.github.com vb.) context'siz de yazılabilir; yalnız opak-ID'li
# veya sır-parametreli URL'ler aday.
_SECRET_URL_RE = re.compile(
    r"https?://[^\s\"'<>\)\]]+", re.I)
_URL_SENSITIVE_RE = re.compile(
    r"(?:formspree\.io|formsubmit\.co|getform\.io|web3forms\.com|"
    r"formcarry\.com|/f/[A-Za-z0-9]{5,}|/submit/|/hook/|/webhook/|"
    r"[?&](?:key|token|secret|api_?key|access_?token|sig|signature)"
    r"=)", re.I)

# ?key=DEGER / &token=DEGER gibi query parametreleri — değer aday.
_QUERY_SECRET_RE = re.compile(
    r"[?&](?:key|token|secret|api_?key|apikey|access_?token|"
    r"password|passwd|sig|signature)=([^\s&\"'<>\)\]]{4,})", re.I)

# URL path'inde opak ID segmenti: /f/xayz0nqz, /submit/Ab3dEf —
# yalnız hassas servis kalıbıyla birlikte anlamlı; tek başına çok
# gürültülü (blog slug'ları, asset yolları).
_OPAQUE_PATH_RE = re.compile(
    r"/(?:f|submit|endpoint|hook|webhook|api)/([A-Za-z0-9_\-]{6,})",
    re.I)


def _candidates(text: str) -> list[str]:
    """Metindeki grounding-aday hassas değerleri çıkar."""
    out: list[str] = []
    for rx in _KNOWN_TOKEN_RES:
        out.extend(m.group(0) for m in rx.finditer(text))
    for m in _SECRET_URL_RE.finditer(text):
        url = m.group(0).rstrip(".,;!?)")
        if _URL_SENSITIVE_RE.search(url):
            out.append(url)
            for qm in _QUERY_SECRET_RE.finditer(url):
                out.append(qm.group(1))
            for pm in _OPAQUE_PATH_RE.finditer(url):
                out.append(pm.group(1))
    # query secret'ler hassas-URL kalıbı dışında da (ör. düz
    # "https://x.com/?api_key=...") yakalanır
    for qm in _QUERY_SECRET_RE.finditer(text):
        out.append(qm.group(1))
    # dedup, sırala — kararlı çıktı
    seen: set[str] = set()
    res = []
    for c in out:
        c = str(c).strip()
        if len(c) >= 4 and c not in seen:
            seen.add(c)
            res.append(c)
    return res


def ungrounded_values(text: str, context: str) -> list[str]:
    """``text``'teki hassas adaylardan ``context``'te BİREBİR
    geçmeyenler. Boş context → hiçbir şey grounded sayılmaz
    (tüm adaylar şüpheli döner; çağıran taraf context'in boş
    olmadığından emin olmalı)."""
    if not context:
        return []
    ctx = context
    return [c for c in _candidates(text) if c not in ctx]


def args_warning(tool_name: str, args: Any, context: str
                 ) -> str | None:
    """Tek bir araç çağrısı için grounding uyarısı metni veya None.

    Yalnız içerik taşıyan argümanlar taranır — path/url alanları
    tek başına credential değildir; asıl risk write/exec gövdeleri.
    """
    if isinstance(args, str):
        try:
            import json
            args = json.loads(args)
        except Exception:
            args = {"_raw": args}
    if not isinstance(args, dict):
        return None
    # Taranacak alanlar: dosya/içerik gövdeleri + komutlar.
    # path/url/name gibi adres alanları taranmaz (içlerinde URL
    # geçse bile değer zaten _SECRET_URL_RE ile bağlam kontrolünden
    # geçer — ama gürültüyü azaltmak için yalnız gövde alanlarına
    # bakılır).
    _BODY_KEYS = {"content", "new", "new_string", "text", "body",
                  "html", "command", "script", "code", "patch",
                  "diff", "query", "prompt", "message", "value"}
    parts: list[str] = []
    for k, v in args.items():
        if str(k).lower() in _BODY_KEYS and isinstance(v, str):
            parts.append(v)
        elif isinstance(v, dict):           # arguments sarmalı
            for k2, v2 in v.items():
                if str(k2).lower() in _BODY_KEYS \
                        and isinstance(v2, str):
                    parts.append(v2)
    if not parts:
        return None
    blob = "\n".join(parts)
    bad = ungrounded_values(blob, context)
    if not bad:
        return None
    shown = ", ".join(repr(b[:24] + ("…" if len(b) > 24 else ""))
                      for b in bad[:3])
    return ("⚠ Grounding uyarısı: " + str(tool_name) +
            " argümanında bu oturum bağlamında (okunan dosyalar, "
            "mesajlar, önceki araç çıktıları) hiç geçmeyen kimlik/"
            "anahtar değeri(ler) var: " + shown +
            ". Uydurma olabilir — gerçek değeri doğrula, emin "
            "değilsen kullanıcıya sor; yoksa bu değer dosyaya/"
            "komuta yazılacak.")
