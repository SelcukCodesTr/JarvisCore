"""İddia doğrulama ve devam notları (Faz C3)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


_FOLD = str.maketrans("çğıöşüâîû", "cgiosuaiu")


def _fold(text: str) -> str:
    """Türkçe karakterleri ASCII'ye indirger ("oluştur"→"olustur").

    Anahtar kelime eşleşmesi her iki yazımda da çalışsın diye hem
    ileti hem kalıplar bu normalize biçimde karşılaştırılır.
    """
    return text.lower().translate(_FOLD)


_EFFECT_TOOL_HINTS = (
    "write", "create", "delete", "remove", "edit", "patch", "apply",
    "python_exec", "run_command", "git", "forge", "custom", "quarantine",
    "schedule", "switch_", "add_task", "download", "move", "copy",
    "save", "install", "send", "rename", "mkdir", "update", "upload",
    "generate", "synth", "transcri", "video", "set_", "tts",
)


_CLAIM_RE = re.compile(
    r"\b\w*(olustur|yaz|kaydet|sil|guncelle|tasi|kopyala|indir|ekle|"
    r"degistir|uret|hazirla|duzenle|yukle|kur|tamamla|bitir|yap|et)"
    r"(dum|dim|din|dun|tim|tin|tum|mis)\b",
    re.IGNORECASE)


_CREATE_CLAIM_RE = re.compile(
    r"\b\w*(olustur|yaz|kaydet|uret|hazirla|indir|kopyala|ekle)"
    r"(dum|dim|din|dun|tim|tin|tum|mis)\b", re.IGNORECASE)


_PENDING_CLAIM_RE = re.compile(
    r"\b(kuruldu|kuruldugunu|eklendi|guncellendi|degistirildi|"
    r"iptal\s+edildi|silindi|ayarlandi|olusturuldu|tamamlandi|"
    r"uygulandi|gerceklesti)\b", re.IGNORECASE)


_ABS_PATH_RE = re.compile(r"[A-Za-z]:[\\/][^\s`'\"<>()\[\]]+")


_BACKTICK_RE = re.compile(r"`([^`\n]{4,140})`")


_PATHISH_RE = re.compile(
    r"[\\/]|\.(py|txt|md|json|js|ts|html|css|bat|yml|yaml|toml|ini|"
    r"cfg|log|csv|xml|png|jpg|mp4|zip|db|sqlite)$", re.IGNORECASE)


_URL_RE = re.compile(r"https?://[^\s)\]>\"'<]+", re.IGNORECASE)

# Video/müzik platformları — bu linklerin ID'leri halüsinasyonla
# uydurulabilir (model watch?v= kodunu "tahmin eder"); turun araç
# çıktılarında karşılığı yoksa uyarı düşülür.
_MEDIA_HOST_RE = re.compile(
    r"(?:^|\.)(?:youtube\.com|youtu\.be|music\.youtube\.com|vimeo\.com|"
    r"dailymotion\.com|tiktok\.com|open\.spotify\.com|spotify\.link|"
    r"twitch\.tv|soundcloud\.com)$", re.IGNORECASE)


def _media_link_ids(url: str) -> list[str]:
    """Linkten doğrulama parçaları: tam URL + platforma özgü ID."""
    toks = [url]
    for pat in (r"[?&]v=([A-Za-z0-9_-]{6,})",          # youtube watch
                r"(?:youtu\.be|shorts|live)/([A-Za-z0-9_-]{6,})",
                r"open\.spotify\.com/\w+/([A-Za-z0-9]+)",
                r"tiktok\.com/@[^/]+/video/(\d+)",
                r"vimeo\.com/(?:video/)?(\d+)"):
        m = re.search(pat, url)
        if m:
            toks.append(m.group(1))
    return toks


def _media_link_warnings(reply: str,
                         tool_outputs: list[dict] | None,
                         user_message: str = "") -> list[str]:
    """Yanıttaki video/müzik linkleri araç çıktısında veya
    kullanıcının kendi mesajında geçmeli — aksi halde 'uydurma'
    uyarısı (YouTube'da 'video kullanılamıyor' şikayetinin kaynağı)."""
    hay = "\n".join([str(o.get("text", "")) for o in (tool_outputs or [])]
                    + [user_message or ""])
    bad: list[str] = []
    seen: set[str] = set()
    for m in _URL_RE.finditer(reply or ""):
        url = m.group(0).rstrip(".,;:!?)]}\"'")
        try:
            from urllib.parse import urlparse
            host = (urlparse(url).hostname or "").lower()
        except Exception:
            continue
        if not _MEDIA_HOST_RE.search(host):
            continue
        if url.lower() in seen:
            continue
        seen.add(url.lower())
        if not any(t and t in hay for t in _media_link_ids(url)):
            bad.append(url[:90])
    if not bad:
        return []
    return ["video/müzik bağlantısı(ı) bu turun araç çıktılarında "
            f"doğrulanamadı: {'; '.join(bad[:2])} — uydurma olabilir"]


def _candidate_paths(reply: str, base_dir: str | None) -> list[str]:
    """Yanıttan doğrulanabilir dosya yolu adayları çıkarır."""
    out: list[str] = []
    seen: set[str] = set()
    for m in _ABS_PATH_RE.finditer(reply):
        p = m.group(0).rstrip(".,;:!?)").strip()
        if "://" in p or len(p) < 5:
            continue
        out.append(p)
        seen.add(p.lower())
    for m in _BACKTICK_RE.finditer(reply):
        p = m.group(1).strip()
        # url, komut, kod parçası gibi şeyleri ele
        if (not _PATHISH_RE.search(p) or "://" in p or " " in p
                or p.startswith(("{", "[", "$"))):
            continue
        full = p if re.match(r"^([A-Za-z]:[\\/]|\\\\)", p) \
            else str(Path(base_dir or ".") / p)
        key = full.lower()
        if key not in seen:
            seen.add(key)
            out.append(full)
    return out[:4]


def _effected(tools: list[str]) -> bool:
    return any(any(h in t for h in _EFFECT_TOOL_HINTS) for t in tools)


_NUM_CLAIM_RE = re.compile(
    r"(\d[\d.,]*)\s*(satir|dosya|test|karakter|kelime|kayit|adim|tane)"
    r"\b", re.IGNORECASE)


def _num_variants(s: str) -> set[str]:
    """'1.234' → {'1.234','1234'} gibi biçim toleranslı sayı kümesi."""
    s = s.strip().rstrip(".,;")
    out = {s}
    stripped = re.sub(r"[.,\s]", "", s)
    if stripped != s:
        out.add(stripped)
    return {v for v in out if v}


def _numeric_claim_warnings(reply: str,
                            tool_outputs: list[dict] | None) -> list[str]:
    """'N satır/dosya/test…' iddialarını araç çıktı metinleriyle karşılar.

    Araç çıktısı yoksa sayı doğrulanamaz → yine de not düşülür
    (belirsizlik disiplini). Çıktı varken sayı hiç geçmiyorsa
    'doğrulanamadı' uyarısı üretilir; 'yanlış' denmez, sadece
    kanıt bulunamadığı söylenir.
    """
    folded = _fold(reply)
    claims = _NUM_CLAIM_RE.findall(folded)
    if not claims:
        return []
    # Aynı sayının birden çok birimle tekrarını tekilleştir
    seen: set[tuple[str, str]] = set()
    uniq: list[tuple[str, str]] = []
    for num, unit in claims:
        key = (re.sub(r"[.,\s]", "", num), unit)
        if key not in seen:
            seen.add(key)
            uniq.append((num, unit))
    hay = " ".join(str(o.get("text", "")) for o in (tool_outputs or []))
    hay_fold = _fold(hay)
    bad: list[str] = []
    for num, unit in uniq[:4]:
        ok = False
        for v in _num_variants(num):
            if re.search(r"(?<!\d)" + re.escape(v) + r"(?!\d)",
                         hay_fold):
                ok = True
                break
        if not ok:
            bad.append(f"{num} {unit}")
    if not bad:
        return []
    return ["sayısal iddia(lar) bu turun araç çıktılarında "
            f"doğrulanamadı: {', '.join(bad[:3])}"]


def verify_claims(reply: str, tools: list[str] | None,
                  base_dir: str | None = None,
                  tool_outputs: list[dict] | None = None,
                  pending_tools: list[dict] | None = None,
                  recent_effect: bool = False,
                  user_message: str = "") -> list[str]:
    """Yanıttaki işlem iddialarını gerçek araç çağrılarıyla karşılaştırır.

    Dönen uyarılar kullanıcıya gösterilebilir kısa Türkçe notlardır.
    ``pending_tools`` verilirse (I1) onay bekleyen araçlar "tamamlandı"
    sayılmaz — bu turda kurulan/eklenen bir şey yoktur, yalnızca öneri
    gönderilmiştir.
    """
    if not reply:
        return []
    tools_l = [str(t).lower() for t in (tools or [])]
    warns: list[str] = []
    folded = _fold(reply)
    # Son turda (bu konuşmada) değiştirici araç çalıştıysa iddia büyük
    # ihtimalle o işe atıf yapar — yanlış pozitif uyarıyı atla.
    if (_CLAIM_RE.search(folded) and not _effected(tools_l)
            and not recent_effect):
        warns.append("tamamlanmış işlem iddiası var ancak bu turda "
                     "hiçbir değiştirici araç çalışmadı")
    if pending_tools:
        m = _PENDING_CLAIM_RE.search(folded)
        if m:
            warns.append(
                f"bekleyen onay varken '{m.group(0)}' iddiası yanlış — "
                "araç yalnızca önerildi, onay gelene kadar işlem yapılmadı")
    # İddia edilen yol diskte yoksa ayrıca not düş
    if _CREATE_CLAIM_RE.search(folded):
        # Araç kaydı yedek kanıtı: proje bağlamı olmayan turlarda
        # base_dir yanlış köke (CWD) düşer ve 'diskte yok' uyarısı
        # yanlış-pozitif üretir — model dosyayı proje köküne yazmış
        # olabilir. Etkili araçların args/text kaydında aynı dosya
        # adı geçiyorsa iddia araç kanıtıyla doğrulanmış sayılır.
        _wrote = " ".join(
            str(o.get("args") or "") + " " + str(o.get("text") or "")
            for o in (tool_outputs or [])
            if isinstance(o, dict)
            and any(h in str(o.get("tool") or "").lower()
                    for h in _EFFECT_TOOL_HINTS)
        ).lower().replace("/", "\\")
        for p in _candidate_paths(reply, base_dir):
            try:
                if Path(p).exists():
                    continue
                _bname = Path(p).name.lower()
                if _bname and _bname in _wrote:
                    continue
                warns.append(f"iddia edilen dosya diskte yok: `{p}`")
                break
            except OSError:
                continue
    warns += _numeric_claim_warnings(reply, tool_outputs)
    warns += _media_link_warnings(reply, tool_outputs, user_message)
    return warns


_DEVAM_SET = {"devam et", "devam", "devam edin", "devam edelim",
              "continue", "kaldigin yerden devam et",
              "kaldığın yerden devam et", "evet", "evet devam et",
              "olur", "tamam", "tamam devam et", "onaylıyorum",
              "devam et devam et", "sürdür", "evet onaylıyorum",
              "tabii", "elbette", "devam sürüyor"}

# Asistan mesajı bunlarla bitiyorsa 'onay/soru bekliyor' sayılır —
# kullanıcı 'devam et' dediğinde tekrar sormaması için direktif
# notu üretilir (kısır döngü: sor→devam→sor→devam).
_ASK_TAIL = ("ister misin", "devam edeyim", "onaylıyor musun",
             "yapayım mı", "yapayım mi", "edeyim mi", "edeyim mi?",
             "onaylıyor", "onay verir misin", "devam edelim mi",
             "başlayayım mı", "başlayayım mi", "yapalım mı",
             "yapalım mi", "tamam mı", "tamam mi")


def devam_note(message: str, conv_messages: list[dict] | None) -> str:
    """'devam et' → checkpoint resume notu VEYA onay-sorusu kırıcı.

    İki durum:
    1. Checkpoint meta varsa → araç limiti yarım kalmış, resume notu.
    2. Yok ama son asistan mesajı soru/onay ile bitiyorsa →
       'TEKRAR SORMA, DOĞRUDAN YAP' direktifi (saha vakası:
       model her 'devam et'te dosyaları yeniden okuyup aynı soruyu
       soruyordu — kısır döngü)."""
    low = _fold(message).strip(" .!…")
    # "projeye devam et", "siteyi sürdür" gibi nesneli devam
    # istekleri de yakala — küme yalnız yalın halleri içeriyor.
    if (low not in _DEVAM_SET
            and not (low.endswith(" devam et")
                     or low.endswith(" devam")
                     or low.endswith(" sürdür"))):
        return ""
    last_a: dict | None = None
    for m in reversed(conv_messages or []):
        if m.get("role") == "assistant":
            last_a = m
            break
    if last_a is None:
        return ""
    meta = last_a.get("meta") or {}
    ck = meta.get("checkpoint")
    if ck:
        task = (ck.get("task") if isinstance(ck, dict)
                else str(ck)) or ""
        note = ("[Sistem: Önceki görev araç turu limitinde yarım "
                f"kaldı — '{str(task)[:160]}'. Kullanıcı 'devam et' "
                "dedi; baştan başlama, eksik kalan adımları "
                "tamamla.]")
        rid = meta.get("run_id")
        if rid:
            try:
                from . import agentruns as _arm  # noqa: PLC0415
                note += _arm.resume_note(_arm.runs.get(str(rid)))
            except Exception:  # noqa: BLE001 — ilerleme ikincil
                pass
        return note
    # Onay/soru bekleyen tur — kullanıcı onayladı, tekrar sorma.
    content = str(last_a.get("content") or "")
    tail = _fold(content[-400:])
    asks = ("?" in content[-200:]
            or any(k in tail for k in _ASK_TAIL))
    if asks:
        return ("[Sistem: Kullanıcı önceki soruna 'devam et' ile "
                "ONAY verdi. TEKRAR SORMA ve 'ister misin' deme — "
                "tespit ettiğin/planladığın işleri DOĞRUDAN uygula "
                "(write_file/edit_file/run_command). Sadece durum "
                "raporu verme; eksik kalan adımları bu turda "
                "tamamla.]")
    return ""

