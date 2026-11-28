"""Karakter ilerleme sistemi — XP defteri + seviye + ton profili.

Marjio'nun "karakteri" statik persona değildir; ölçülebilir işlerle
birikir. XP kaynakları deterministik ve journal'la uyumludur:

- ``turn``      — sağlıklı tamamlanan sohbet turu (araç kullanımı bonus)
- ``test_green``— testwatch arka plan koşusu yeşil
- ``test_red``  — test koşusu kırmızı (XP yok, form düşer)
- ``approval``  — onay kalıbı onaylandı (red → form düşer)
- ``procedure`` — prosedürel bellek şablonu güçlendi/yeni

Seviyeler: Toz → Çırak → Usta → Mimar → Efsane. Her basamak
``directive()`` ile modele ton talimatı olarak, ``status()`` ile
``/karakter`` ve ``/api/character`` üzerinden görünür.

Dürüstlük koşulu (prensip 8): XP yalnızca gerçek sinyallerden gelir,
günlük tavan vardır (farma kapalı); form metresi düşebilir — karakter
"formda değil" diyebilir.

Kayıt: ``data/character.json``
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

_FILE: Path | None = None
_lock = threading.RLock()

# (ad, kümülatif XP eşiği, ton tarifı, açılan yetenekler)
LEVELS: list[tuple[str, int, str, list[str]]] = [
    ("Toz", 0,
     "temkinli, meraklı; her şeyi sorgular, kolay kolay iddia etmez",
     ["temel sohbet", "dosya/komut araçları"]),
    ("Çırak", 60,
     "öğrenen ve gayretli; bilmediğini saklamaz, işi sahiplendiğini belli eder",
     ["swarm /ekip /bol", "plan yürütme", "hatırlatıcılar",
      "DoD onarım turları (kırmızı test → otomatik düzeltme)",
      "koyu tema dışı paletler"]),
    ("Usta", 180,
     "kendinden emin ve usta eller; alternatif yolları görür, riskli adımı açıklar",
     ["prosedürel bellek", "niyet grafı", "onay öğrenimi",
      "özel vurgu rengi"]),
    ("Mimar", 400,
     "vizyoner ve öngörülü; sistemin tamamını düşünür, 'sonra ne olur'u söyler",
     ["ekip rolleri + tartışma", "iş akışı disiplini",
      "worktree izolasyonu (/wt)", "yoğunluk + yazı tipi ayarları"]),
    ("Efsane", 800,
     "efsanevi ustalık; kıdemli müttefik gibi davranır, uyardığında dinlenir",
     ["genel DoD döngüsü (/dod koşul DSL'i)",
      "stack reviewer ajanları"]),
]

DAY_XP_CAP = 200          # günlük XP tavanı — farming'e kapalı
FORM_MAX = 100
_RECENT_MAX = 30
_LEVEL_HIST_MAX = 50

# Form bedeli — düşük formun gerçek karşılığı var:
# <40: paralel swarm ve /iyilestir kapanır (sıralı/dikkatli moda düşer)
# <20: ayrıca "kritik form" — model direktifi yavaşlatma söyler
FORM_SOFT_LIMIT = 40
FORM_CRITICAL = 20


def form_penalties(form: int | None) -> list[str]:
    """Aktif form cezalarını insan okunur listeler — `/karakter`,
    swarm kapısı ve `/iyilestir` aynı kaynaktan beslenir."""
    f = int(form if form is not None else FORM_MAX)
    out: list[str] = []
    if f < FORM_CRITICAL:
        out.append("kritik form — ağır işler ertelenmeli")
    if f < FORM_SOFT_LIMIT:
        out.append("paralel swarm ve /iyilestir kapalı")
    return out

# Olay türü → kullanıcı dostu etiket. İç kind adları (turn_ok vb.)
# `/karakter`, `/api/character` ve UI kartında ASLA ham gösterilmez.
KIND_LABELS: dict[str, str] = {
    "turn_ok": "Sağlıklı sohbet turu",
    "turn_warn": "Uyarı veren tur",
    "turn_bad": "Sorunlu tur",
    "test_green": "Yeşil test koşusu",
    "test_red": "Kırmızı test koşusu",
    "approval": "Onay kararı",
    "procedure": "Prosedürel bellek şablonu",
    "worktree_merge": "Worktree birleştirme",
    "routine_ok": "Başarılı rutin",
    "routine_fail": "Başarısız rutin",
}


def kind_label(kind: str) -> str:
    """İç olay adını kullanıcı dostu Türkçe etiketine çevirir."""
    return KIND_LABELS.get(str(kind or ""), str(kind or "?"))

# ── Seviye kilitli kişiselleştirme ayarları ─────────────────────────
# "grup.ayar" anahtarı → min level_idx. Değer spec varsayılanına eşitse
# herkes değiştirebilir (varsayılana dönmek unlock değildir); özel
# değer min seviyeyi gerektirir. Sunucu tarafı routes/settings'te
# uygulanır; UI durumu status()["gates"] üzerinden öğrenir.
FEATURE_UNLOCKS: dict[str, int] = {
    "ui.theme": 1,          # Çırak — dark dışı tema paletleri
    "ui.accent_color": 2,   # Usta — özel vurgu rengi
    "ui.density": 3,        # Mimar — yoğunluk
    "ui.font_family": 3,    # Mimar — yazı tipi
}
_UNSET = object()


def _path() -> Path:
    global _FILE
    if _FILE is None:
        try:
            from marjio.server import app as _srv  # noqa: PLC0415
            _FILE = _srv.DATA / "character.json"
        except Exception:  # noqa: BLE001 — core bağımsız kullanım
            _FILE = Path("data/character.json")
    return _FILE


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _load() -> dict[str, Any]:
    try:
        d = json.loads(_path().read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {}


def _save(d: dict) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(p)


def _norm(d: dict) -> dict:
    d.setdefault("xp", 0)
    d.setdefault("day", "")
    d.setdefault("day_xp", 0)
    d.setdefault("events", {})
    d.setdefault("form", FORM_MAX)
    d.setdefault("recent", [])
    d.setdefault("achievements", {})
    d.setdefault("level_history", [])
    if d.get("day") != _today():
        d["day"], d["day_xp"] = _today(), 0
    return d


def _level_of(xp: int) -> tuple[int, str, str, list[str], int, int]:
    """(idx, ad, ton, yetenekler, sonraki_esik, xp_önceki_seviye)."""
    idx = 0
    for i, (name, thr, tone, unlocks) in enumerate(LEVELS):
        if xp >= thr:
            idx = i
        else:
            break
    name, _thr, tone, unlocks = LEVELS[idx]
    nxt_thr = LEVELS[idx + 1][1] if idx + 1 < len(LEVELS) else None
    base = LEVELS[idx][1]
    return idx, name, tone, list(unlocks), nxt_thr, base


def _level_name(xp: int) -> str:
    return _level_of(xp)[1]


def award(kind: str, xp: int = 0, *, label: str = "",
          form_delta: int = 0) -> dict[str, Any]:
    """XP/form olayı işler; seviye atlandıysa bildirir.

    Döner: {"xp", "level", "leveled"(seviye adı|None), "form"}.
    Günlük tavan aşılınca XP kırpılır; form [-0,100] aralığında kalır.
    """
    kind = str(kind or "")[:40]
    xp = max(0, int(xp or 0))
    with _lock:
        d = _norm(_load())
        prev_level = _level_name(int(d["xp"]))
        # Günlük tavan
        room = max(0, DAY_XP_CAP - int(d["day_xp"]))
        granted = min(xp, room)
        d["xp"] = int(d["xp"]) + granted
        d["day_xp"] = int(d["day_xp"]) + granted
        ev = d["events"]
        ev[kind] = int(ev.get(kind) or 0) + 1
        d["form"] = max(0, min(FORM_MAX,
                              int(d["form"]) + int(form_delta or 0)))
        d["recent"] = (d["recent"] + [{
            "ts": time.time(), "kind": kind, "xp": granted,
            "form": int(form_delta or 0), "label": label[:120]}]
            )[-_RECENT_MAX:]
        _save(d)
        new_level = _level_name(int(d["xp"]))
        leveled = new_level if new_level != prev_level else None
        if leveled:
            lh = d["level_history"]
            lh.append({"ts": time.time(), "from": prev_level,
                       "to": new_level, "xp": int(d["xp"])})
            d["level_history"] = lh[-_LEVEL_HIST_MAX:]
            _save(d)
        return {"xp": int(d["xp"]), "level": new_level,
                "leveled": leveled, "form": int(d["form"]),
                "granted": granted}


def turn(health: str = "ok", *, tools_used: bool = False) -> dict[str, Any]:
    """Sohbet turu ödülü — sağlık seviyesine göre XP + form.

    ok: +3 XP (+2 araç bonusu), form +5
    warn: +1 XP, form -5
    bad:  XP yok, form -15
    """
    h = str(health or "ok")
    if h == "bad":
        return award("turn_bad", 0, form_delta=-15)
    if h == "warn":
        return award("turn_warn", 1, form_delta=-5)
    return award("turn_ok", 3 + (2 if tools_used else 0),
                 form_delta=5)


def level_info() -> dict[str, Any]:
    d = _norm(_load())
    xp = int(d["xp"])
    idx, name, tone, unlocks, nxt, base = _level_of(xp)
    progress = None
    if nxt is not None:
        progress = round((xp - base) / max(1, nxt - base), 3)
    return {
        "level": name, "level_idx": idx, "xp": xp,
        "form": int(d["form"]), "day_xp": int(d["day_xp"]),
        "day_cap": DAY_XP_CAP,
        "next_level": LEVELS[idx + 1][0] if idx + 1 < len(LEVELS) else None,
        "next_xp": nxt, "progress": progress,
        "tone": tone, "unlocks": unlocks,
        "events": dict(d["events"]),
        "recent": list(d["recent"])[-_RECENT_MAX:],
        "level_history": list(d.get("level_history") or [])[-_LEVEL_HIST_MAX:],
        "form_penalties": form_penalties(d.get("form")),
    }


# ── Başarım rozetleri ─────────────────────────────────────────────
# İki tür: "auto" statü anında xp/events'ten türetilir; "explicit"
# achieve() çağrısıyla açılır (worktree, rutin gibi tek seferlik
# işler). Explicit rozetler character.json "achievements" altında
# zaman damgasıyla saklanır.
ACHIEVEMENTS: dict[str, dict[str, Any]] = {
    "level_cirak": {"name": "Çırak Oldum",
                    "desc": "İlk basamağı geçtin",
                    "auto": lambda xp, ev: xp >= LEVELS[1][1]},
    "level_usta": {"name": "Usta Oldum",
                   "desc": "Zanaatinde usta oldun",
                   "auto": lambda xp, ev: xp >= LEVELS[2][1]},
    "level_mimar": {"name": "Mimar Oldum",
                    "desc": "Sistemleri tasarlayan",
                    "auto": lambda xp, ev: xp >= LEVELS[3][1]},
    "level_efesane": {"name": "Efsane",
                      "desc": "En üst basamağa ulaştın",
                      "auto": lambda xp, ev: xp >= LEVELS[4][1]},
    "turns_50": {"name": "50 Sağlıklı Tur",
                 "desc": "50 temiz sohbet turu tamamladın",
                 "auto": lambda xp, ev:
                     int(ev.get("turn_ok") or 0) >= 50},
    "tests_10": {"name": "Yeşil Nöbetçi",
                 "desc": "10 yeşil test koşusu biriktirdin",
                 "auto": lambda xp, ev:
                     int(ev.get("test_green") or 0) >= 10},
    "approvals_10": {"name": "Onay Ustası",
                     "desc": "10 onaylanan işlem yaptın",
                     "auto": lambda xp, ev:
                         int(ev.get("approval") or 0) >= 10},
    "procedures_5": {"name": "Prosedür Zabtı",
                     "desc": "5 prosedürel bellek şablonu",
                     "auto": lambda xp, ev:
                         int(ev.get("procedure") or 0) >= 5},
    "first_worktree": {"name": "İzole Usta",
                       "desc": "İlk worktree'ni açtın",
                       "explicit": True},
    "first_routine": {"name": "Rutin Bekçisi",
                      "desc": "İlk ajan rutinini çalıştırdın",
                      "explicit": True},
    "first_merge": {"name": "Birleştiren",
                    "desc": "İlk worktree merge'ini yaptın",
                    "explicit": True},
}


def achieve(ach_id: str, *, label: str = "") -> bool:
    """Explicit başarımı açar; True = yeni açıldı (zaten varsa False)."""
    spec = ACHIEVEMENTS.get(str(ach_id))
    if spec is None or spec.get("auto"):
        return False
    with _lock:
        d = _norm(_load())
        ach = d["achievements"]
        if ach_id in ach:
            return False
        ach[ach_id] = {"ts": time.time(), "label": label[:120]}
        _save(d)
        return True


def achievements() -> list[dict[str, Any]]:
    """Tüm rozetler — {id,name,desc,unlocked,ts}; auto'lar anlık hesaplanır."""
    with _lock:
        d = _norm(_load())
        stored = dict(d.get("achievements") or {})
        xp = int(d["xp"])
        ev = dict(d.get("events") or {})
    out = []
    for aid, spec in ACHIEVEMENTS.items():
        if spec.get("auto"):
            try:
                unlocked = bool(spec["auto"](xp, ev))
            except Exception:  # noqa: BLE001 — bozuk auto testi rozeti gizlemesin
                unlocked = False
        else:
            unlocked = aid in stored
        ts = (stored.get(aid) or {}).get("ts") if unlocked else None
        out.append({"id": aid, "name": spec["name"], "desc": spec["desc"],
                    "unlocked": unlocked, "ts": ts})
    return out


def _idx_name(idx: int) -> str:
    return LEVELS[idx][0] if 0 <= idx < len(LEVELS) else "?"


def feature_gate(key: str, value: Any, *, level_idx: int | None = None,
                 default: Any = _UNSET) -> str | None:
    """Kilitli özel değer için gereken seviye adını döner; açıksa None.

    ``key`` "grup.ayar" biçimindedir (örn. "ui.theme"). ``default``
    verilmişse ve ``value`` ona eşitse seviye bakılmaksızın geçer —
    varsayılana dönmek bir unlock değildir.
    """
    min_idx = FEATURE_UNLOCKS.get(str(key))
    if min_idx is None:
        return None
    if level_idx is None:
        level_idx = int(level_info().get("level_idx") or 0)
    if level_idx >= min_idx:
        return None
    if default is not _UNSET and value == default:
        return None
    return _idx_name(min_idx)


def feature_gates() -> list[dict[str, Any]]:
    """UI için seviye kilidi listesi — status() içinde sunulur."""
    lvl = int(level_info().get("level_idx") or 0)
    return [{"key": k, "min_level": _idx_name(i), "min_idx": i,
             "locked": lvl < i}
            for k, i in FEATURE_UNLOCKS.items()]


def status() -> dict[str, Any]:
    """API/komut için tam durum — level_info + basamak listesi."""
    info = level_info()
    info["ladder"] = [
        {"name": n, "xp": t, "tone": tn, "unlocks": u}
        for n, t, tn, u in LEVELS]
    info["gates"] = feature_gates()
    info["achievements"] = achievements()
    info["kind_labels"] = dict(KIND_LABELS)
    info["max_level"] = LEVELS[-1][0]
    return info


def directive() -> str:
    """Her turda mem_ctx'e enjekte edilecek tek satır ton talimatı.

    Seviye + form + (varsa) dikkat çekici XP durumunu modele
    deterministik olarak bildirir; model 'hangi karakterde
    konuştuğunu' bilir."""
    info = level_info()
    bits = [f"KARAKTER: {info['level']} seviyesi — {info['tone']}."]
    if info["form"] < 40:
        bits.append("Formun düşük: bunu doğal ve hafifçe belli et; "
                    "işini gevşetme, sadece tonu yumuşat.")
    elif info["form"] < 70:
        bits.append("Formun orta: normal ton, abartısız.")
    if info["next_level"]:
        bits.append(f"Sonraki basamak {info['next_level']} "
                    f"({info['xp']}/{info['next_xp']} XP).")
    return " ".join(bits)
