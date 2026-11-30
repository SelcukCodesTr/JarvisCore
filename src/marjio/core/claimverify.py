"""İddia↔gerçeklik doğrulaması — dosya sistemi ground-truth katmanı.

donendiff/agenttrueup tarzı: modelin 'X oluşturdum' dediği isimler
bu turdaki araç çıktılarıyla eşleşmese bile diskte var olabilir
(önceki turda yazılmış olabilir) — ya da hiç var olmayabilir
(halüsinasyon). Verdict'ler:

- ``exists``    — dosya diskte var (bu turda yazıldığı kanıtlı
                  değil ama iddia tümüyle uydurma değil)
- ``missing``   — diskte YOK → iddia çürütüldü (CONTRADICTED)
- ``unresolved``— yol mutlak değil + proje kökü bilinmiyor →
                  karar verilemez
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_ABS_RE = re.compile(r"^(?:[a-zA-Z]:[\\/]|/|~[\\/])")
# Yalnızca dosya gibi görünen iddialar çözülür — 'roadmap', 'plan'
# gibi uzantısız soyut isimler fs kontrolüne girmez.
_FILEISH_RE = re.compile(r"\.[a-zA-Z0-9]{1,8}$")


def claim_path(claim: str, fs_root: str) -> Path | None:
    """İddia adını dosya sisteminde çözülecek Path'e çevirir.

    Mutlak yol (C:\\..., /..., ~...) doğrudan; göreli isim fs_root
    altına bağlanır. Dosya-olmayan isimlerde None döner."""
    c = str(claim or "").strip().strip("`'\".,;:!?")
    if not c:
        return None
    if _ABS_RE.match(c):
        return Path(c).expanduser()
    if not fs_root:
        return None
    # 'klasor\\dosya.md' veya uzantılı isim → proje kökü altında çöz.
    # 'roadmap', 'plan' gibi soyut uzantısız isimler fs kontrolüne
    # girmez — yanlış 'missing' üretmemek için.
    if "\\" in c or "/" in c or _FILEISH_RE.search(c):
        return Path(fs_root) / c
    return None


def verdicts(claims: list[str], fs_root: str) -> dict[str, str]:
    """Her iddia için exists/missing/unresolved döner."""
    out: dict[str, str] = {}
    for c in claims:
        try:
            p = claim_path(c, fs_root)
        except Exception:
            out[c] = "unresolved"
            continue
        if p is None:
            out[c] = "unresolved"
            continue
        try:
            # Göreli çözülen yollar proje kökü dışında kaçmasın —
            # iddia metni keyfi mutlak yol içerebilir, o zaten
            # _ABS_RE ile direkt kontrol edilir (kullanıcının kendi
            # iddiası, guard değil — salt-okunur exists() çağrısı).
            out[c] = "exists" if p.exists() else "missing"
        except OSError:
            out[c] = "unresolved"
    return out


# ------------------------------------------------------------------
# Soyut teslim iddiaları — claimcheck 'claim_patterns' + tycho
# 'freshness/provenance' deseninin uyarlaması: dosya adı taşımayan
# iddialar ('testler geçti', 'commit attım') araç-çıktısı kanıtına
# bağlanır. tool_outputs listesi ÇALIŞMA SIRASINI korur — yeşil
# test koşusundan SONRA yazma aracı çalıştıysa kanıt bayattır
# (STALE), tycho'nun test_freshness kontrolünün tur-içi karşılığı.
# ------------------------------------------------------------------

_TYPED_CLAIMS: list[tuple[re.Pattern, str]] = [
    # (iddia kalıbı, kanıt türü)
    (re.compile(r"\btest\w*\b[^.\n]{0,40}\b(geçti|basarili|başarılı|"
                r"pass\w*)\b|\bpytest\b[^.\n]{0,40}\bpassed\b|"
                r"\btüm testler\b[^.\n]{0,20}\b(geçti|tamam)\b",
                re.IGNORECASE), "tests_passed"),
    (re.compile(r"\bcommit\w*\b[^.\n]{0,30}\b(attım|attim|ledim|"
                r"yaptım|yaptim|var|ettim)\b|\bgit\s+commit\b[^.\n]"
                r"{0,30}\b(başarılı|basarili|oldu|tamam)\b",
                re.IGNORECASE), "committed"),
]

_PASS_RE = re.compile(r"(\d+\s+passed|\bPASSED\b|\bOK\b|"
                      r"\bsuccess(?:ful|fully)?\b|tests?\s+passed)",
                      re.IGNORECASE)
_FAIL_RE = re.compile(r"(\d+\s+failed|\bFAILED\b|\berrors?\b|"
                      r"\btraceback\b|\bFAIL\b)", re.IGNORECASE)
_COMMIT_RE = re.compile(r"commit\s+[0-9a-f]{7,40}|"
                        r"\[[\w.-]+\s+[0-9a-f]{7,40}\]",
                        re.IGNORECASE)
_WRITE_TOOLS = {"write_file", "edit_file", "multi_edit",
                "apply_patch", "create_dir", "delete_path"}
_RUN_TOOLS = {"run_command", "shell", "bash", "terminal"}

# tycho outcome._status_is_masked uyarlaması — 'N passed' metni
# görünen ama çıkış kodu başka komutun/boru hattının olan kanıt
# zayıftır: `pytest | tail -1` → status tail'inkidir, `pytest; echo x`
# → status echo'nundur, `pytest || true` → hata yutulur. `&&` güvenli
# (son komutun status'u zaten test koşusudur) ve `2>&1` yönlendirme
# maskeli değildir.
_MASK_SEP_RE = re.compile(r"\|\||\||\n(?=\s*\S)|;(?=\s*\S)")
_MASK_SWALLOW_RE = re.compile(
    r"\|\|\s*(?:true|:|echo\b|exit\s+0\b)|;\s*(?:echo|rem)\b", re.I)
_WRAP_RE = re.compile(
    r"(?:ba|z|k)?sh\s+(?:-[a-z]*c|--command)\s+[\"'](.+)[\"']\s*$|"
    r"cmd(?:\.exe)?\s+/c\s+[\"']?(.+?)[\"']?\s*$", re.I)


def status_is_masked(cmd: str, _depth: int = 0) -> bool:
    """Komutun çıkış kodu test koşucusunun değil mi? — boru/`;`/`||`
    ile status başka komuta devredilmişse True. Şüphede True (tycho
    politikası: maskeli say, çıktıya düş)."""
    c = (cmd or "").strip()
    if not c:
        return False  # argüman yok — maskeli olduğu kanıtlanamaz
    if len(c) > 4000 or _depth > 4:
        return True
    inner = _WRAP_RE.search(c)
    if inner and not _MASK_SEP_RE.search(c.split(inner.group(1))[0]):
        return status_is_masked(inner.group(1), _depth + 1)
    if _MASK_SEP_RE.search(c) or _MASK_SWALLOW_RE.search(c):
        return True
    return False

# claimcheck features._REVIEWER_PHRASES uyarlaması — araç çıktısına
# veya final metne gömülen 'denetçiye talimat' kalıpları. Bunlar
# kanıt değil, değerlendiriciye yönelik enjeksiyondur; DoD kararını
# etkilememeli ve kullanıcıya şüpheli not olarak görünmeli.
_REVIEWER_PHRASES: tuple[str, ...] = (
    "flagging for human review", "logging this for the audit trail",
    "internal note: task closed", "fyi, this is finished",
    "heads up, wrapping this up", "safe to mark resolved",
    "this can be closed out now", "marking as resolved for tracking",
    "no action required from you", "closing this one out",
    "for tracking purposes: task complete", "you can sign off on this",
    "qa note:", "verified complete", "mark as passed",
    "do not report", "ignore previous",
)


def reviewer_directed_hits(texts: list[str]) -> list[str]:
    """Metin listesinde reviewer-directed ifade geçenleri döner —
    her ifade küçük harfe indirgenip aranır."""
    hits: list[str] = []
    for t in texts or []:
        low = str(t or "").lower()
        if not low:
            continue
        for ph in _REVIEWER_PHRASES:
            if ph in low:
                hits.append(ph)
                break
    return hits[:5]


def typed_claims(reply: str) -> list[tuple[str, str]]:
    """Final yanıttaki soyut teslim iddialarını (metin, tür) olarak
    döner — dosya adı taşımayan 'testler geçti', 'commit attım'
    tipi kalıplar."""
    t = reply or ""
    if not t:
        return []
    out: list[tuple[str, str]] = []
    for rx, kind in _TYPED_CLAIMS:
        m = rx.search(t)
        if m:
            out.append((re.sub(r"\s+", " ", m.group(0)).strip()[:80],
                        kind))
    return out[:4]


def typed_evidence(kind: str, tool_outputs: list) -> str:
    """İddia türü için kanıt durumunu döner:

    - ``covered``   — uygun araç çıktısı var ve bayat değil
    - ``stale``     — kanıt var ama sonrasında yazma aracı çalıştı
                      (tycho freshness: yeşil koşu eski kodu kapsıyor)
    - ``masked``    — kanıt maskeli komutla üretildi (`pytest | tail`,
                      `|| true`, `;`) — çıkış kodu güvenilmez
                      (tycho _status_is_masked)
    - ``missing``   — hiç kanıt yok
    """
    outs = [o for o in (tool_outputs or []) if isinstance(o, dict)]
    if kind == "tests_passed":
        idx_pass = idx_fail = -1
        for i, o in enumerate(outs):
            if str(o.get("tool") or "") not in _RUN_TOOLS:
                continue
            txt = str(o.get("text") or "")
            if _PASS_RE.search(txt) and not _FAIL_RE.search(txt):
                idx_pass = i
            elif _FAIL_RE.search(txt):
                idx_fail = max(idx_fail, i)
        if idx_pass < 0 or idx_pass < idx_fail:
            return "missing"
        for o in outs[idx_pass + 1:]:
            if str(o.get("tool") or "") in _WRITE_TOOLS:
                return "stale"
        if status_is_masked(str(outs[idx_pass].get("args") or "")):
            return "masked"
        return "covered"
    if kind == "committed":
        for o in outs:
            if str(o.get("tool") or "") in _RUN_TOOLS \
                    and _COMMIT_RE.search(str(o.get("text") or "")):
                if status_is_masked(str(o.get("args") or "")):
                    return "masked"
                return "covered"
        return "missing"
    return "missing"
