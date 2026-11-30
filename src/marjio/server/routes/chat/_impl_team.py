"""Ekip/swarm endpoint'leri + orchestrators — _impl.py'den ayrıldı.

Aynı desen: app store'ları `_srv` üzerinden tembel okunur; merkezî
fonksiyonlar (_persist_chat, _honest_error) `_impl`'den çağrı anında
alınır (döngüsel import yok). router, _impl.router'a include edilir.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from marjio.core import subagents
from marjio.server import app as _srv
from ._impl_helpers import _parse_subtasks, _req_mode_token,     _resolve_conv_id

router = APIRouter()


def _core_honest(e: Exception) -> dict:
    from . import _impl as _core  # noqa: PLC0415
    return _core._honest_error(e)


for _n in ('ChatIn', '_tools_mod', 'journal', 'settings', 'llm'):
    try:
        globals()[_n] = getattr(_srv, _n)
    except AttributeError:
        pass


class TeamIn(BaseModel):
    task: str
    project_id: str | None = None
    conversation_id: str | None = None
    roles: list[str] | None = None      # opsiyonel rol filtresi
    preset: str | None = None           # "debate" → taraf/taraf/hakem

TEAM_ROLES = [
    ("Mimar", "Görevi analiz et; dosya/dizin ve adım planını net çıkar. "
     "Bu turda yalnızca plan üret, uygulama yapma."),
    ("Uygulayıcı", "Mimarın planını uygula: dosya yaz/düzenle, araçları "
     "kullan, gerekiyorsa komut çalıştır. Sonucu kısa özetle."),
    ("Eleştirmen", "Uygulayıcının çıktısını eleştir: hata, eksik, risk ve "
     "iyileştirme önerilerini belirt; kritik düzeltmeleri uygula ve "
     "kullanıcıya net final özet ver."),
]

DEBATE_ROLES = [
    ("Taraf A", "Görevi kendi perspektifinden en güçlü şekilde savun ve "
     "uygula: somut argümanlar, adımlar, varsa araçlarla icra. "
     "Karşı görüşlere yer bırakma."),
    ("Taraf B", "Taraf A'nın çıktısını gör; onun yaklaşımını çürütmeye "
     "çalış: zayıf noktaları göster, alternatif çözüm öner ve gerekirse "
     "kendi çözümünü uygula. Saygılı ama sert eleştir."),
    ("Hakem", "Taraf A ve B'nin argümanlarını tarafsız değerlendir; "
     "en güçlü noktaları sentezle, kullanıcının karar vermesi "
     "gerekenleri net listele ve önerilen final yaklaşımı ver."),
]

def _run_swarm(task: str, project_id: str | None = None,
               conversation_id: str | None = None,
               on_event=None) -> dict:
    """Planlayıcı → alt görevler → izole alt-ajanlar → sentez.

    Donanım kısıtı (tek llama-server, sınırlı VRAM) nedeniyle alt
    ajanlar SIRAYLA çalışır. Her alt görev _chat_impl üzerinden tam
    bir ajan turu yapar — araçlar ve politika kapıları aynen geçerli.
    İç plan/sentez turları konuşma arşivine yazılmaz; yalnızca final
    sentez kullanıcıya döner (geçmiş temiz kalır).
    """
    task = (task or "").strip()
    if not task:
        raise HTTPException(400, "Görev gerekli")
    conv_id = conversation_id or _resolve_conv_id(
        ChatIn(message=task, project_id=project_id))

    def _emit(ev):
        if on_event:
            on_event(ev)

    def _run(msg: str, role: str = ""):
        if role:
            _emit({"type": "pass", "role": role})
        sub = ChatIn(message=msg, project_id=project_id,
                     conversation_id=conv_id, run_kind="team")
        return _srv._chat_impl(sub)

    # 1) Planlayıcı: görevi bağımsız alt görevlere böl
    _emit({"type": "pass", "role": "Planlayıcı"})
    plan_res = _run(
        "[GÖREV BÖLME — PLANLAYICI]\n"
        "Aşağıdaki kullanıcı görevini 2-4 bağımsız, somut alt göreve "
        "böl. Her satıra '1) ...', '2) ...' formatında yaz; numaralı "
        "liste dışında hiçbir şey yazma. Araç KULLANMA, sadece planı "
        "ver.\n\nGörev:\n" + task)
    subs = _parse_subtasks(plan_res.get("reply") or "")
    if len(subs) < 2:
        # Bölünemedi → tek ajan turuyla normal akışa düş
        res = _run("[ALT GÖREV — tek parça]\n" + task,
                   role="Uygulayıcı")
        return {"ok": True, "conversation_id": conv_id,
                "passes": [{"role": "Uygulayıcı",
                            "reply": (res.get("reply") or "")[:4000],
                            "tools": res.get("tools") or []}],
                "reply": res.get("reply") or "(boş yanıt)",
                "used": "swarm:tek",
                "note": "Görev planlayıcı tarafından bölünemedi; "
                        "tek ajanla çalıştırıldı."}

    # Plan onayı açıksa alt görevleri çalıştırmadan önce bekle —
    # /onay devam ettirir, /reddet iptal eder (~30 dk TTL).
    if settings.get("swarm", "plan_approval", False):
        global _PENDING_SWARM
        _PENDING_SWARM = {"task": task, "subs": subs,
                          "conv_id": conv_id, "project_id": project_id,
                          "ts": time.time()}
        return {"ok": True, "conversation_id": conv_id,
                "reply": _swarm_plan_card(subs),
                "used": "swarm:plan", "plan": subs}
    return _swarm_execute(task, subs, conv_id, project_id, on_event)


_PENDING_SWARM: dict | None = None
_SWARM_PLAN_TTL = 1800  # 30 dk


def _swarm_plan_card(subs: list[str]) -> str:
    lines = ["⏸ **Plan onayı bekleniyor** — alt görevler henüz "
             "çalışmadı:", ""]
    for i, s in enumerate(subs, 1):
        lines.append(f"{i}. {s}")
    lines += ["", "Devam için `/onay`, iptal için `/reddet` yaz "
              "(plan ~30 dk geçerli)."]
    return "\n".join(lines)


def _swarm_pending_take() -> dict | None:
    """Bekleyen planı al (tek seferlik). Süresi dolmuşsa None."""
    global _PENDING_SWARM
    p = _PENDING_SWARM
    _PENDING_SWARM = None
    if not p or time.time() - float(p.get("ts") or 0) > _SWARM_PLAN_TTL:
        return None
    return p


def _swarm_pending_peek() -> bool:
    """Tüketmeden bekleyen plan var mı? — doğal dil onay kapısı
    ('onayla/evet') için."""
    p = _PENDING_SWARM
    return bool(p and time.time() - float(p.get("ts") or 0)
                <= _SWARM_PLAN_TTL)


def _swarm_pending_drop() -> bool:
    """Bekleyen plan varsa iptal et; True dönerse plan vardı."""
    global _PENDING_SWARM
    had = _PENDING_SWARM is not None
    _PENDING_SWARM = None
    return had


def _swarm_revise(feedback: str) -> dict:
    """`/plan-duzelt` — bekleyen planı kullanıcının düzeltme
    notuyla revize ettirir; yeni plan yine onay bekler."""
    global _PENDING_SWARM
    p = _PENDING_SWARM
    if not p or time.time() - float(p.get("ts") or 0) > _SWARM_PLAN_TTL:
        _PENDING_SWARM = None
        return {"reply": "Bekleyen swarm planı yok (veya süresi "
                         "doldu). Önce `/bol <görev>` çalıştır.",
                "backend": "arac"}
    old = p["subs"]

    def _run(msg: str):
        sub = ChatIn(message=msg, project_id=p.get("project_id"),
                     conversation_id=p.get("conv_id"),
                     run_kind="team")
        return _srv._chat_impl(sub)

    plan_res = _run(
        "[PLAN REVİZYONU — PLANLAYICI]\n"
        "Aşağıdaki görev için üretilmiş alt görev planı var. "
        "Kullanıcının düzeltme isteğini uygula ve GÖREVİN TAMAMINI "
        "kapsayan yeni planı 2-4 bağımsız alt göreve böl. Her satıra "
        "'1) ...', '2) ...' formatında yaz; numaralı liste dışında "
        "hiçbir şey yazma. Araç KULLANMA.\n\n"
        f"Orijinal görev:\n{p['task']}\n\n"
        "Mevcut plan:\n" + "\n".join(
            f"{i}) {s}" for i, s in enumerate(old, 1)) +
        "\n\nKullanıcının düzeltmesi:\n" + feedback)
    subs = _parse_subtasks(plan_res.get("reply") or "")
    if len(subs) < 2:
        return {"reply": "Plan revize edilemedi — planlayıcı "
                         "yeterli alt görev üretemedi. Eski plan "
                         "hâlâ geçerli; `/onay` veya `/reddet`.",
                "backend": "arac"}
    _PENDING_SWARM = {**p, "subs": subs, "ts": time.time()}
    return {"ok": True, "conversation_id": p.get("conv_id"),
            "reply": "✏️ Plan revize edildi — yeni hâli:\n\n"
                     + _swarm_plan_card(subs)
                     + "\n\n_(eski plan: " + "; ".join(old)[:200] + ")_",
            "used": "swarm:revize", "plan": subs}


def _swarm_parallel_slots() -> int:
    """Paralel swarm için uygun slot sayısı; <=1 → sıralı çalış.

    İki koşul birden: karakter Mimar+ olmalı VE aktif llama-server
    /props'ta total_slots>1 bildirmeli. Tek slotlu sunucuda thread'ler
    zaten sunucu tarafında sıralanır — kazanç yok, sadece ek hata
    yüzeyi olur. Form <40'da paralel kapalı (form bedeli — düşük
    formda sistem sıralı/dikkatli moda düşer).
    """
    try:
        from marjio.core import character as _ch  # noqa: PLC0415
        _info = _ch.level_info()
        if int(_info.get("level_idx") or 0) < 3:
            return 1
        if int(_info.get("form") or 100) < _ch.FORM_SOFT_LIMIT:
            return 1
        import urllib.request
        with urllib.request.urlopen(f"{llm.base_url}/props",
                                    timeout=2) as r:
            props = json.loads(r.read().decode())
        n = int(props.get("total_slots")
                or props.get("n_parallel") or 1)
        return max(1, min(4, n))
    except Exception:  # noqa: BLE001 — ölçülemezse sıralıya düş
        return 1


def _swarm_execute_parallel(task: str, subs: list[str], conv_id: str,
                            project_id: str | None = None,
                            on_event=None, slots: int = 2) -> dict:
    """Mimar+ paralel swarm — bağımsız alt görevler aynı anda koşar.

    Sıralı varyantın aksine alt görevler birbirinin çıktısını
    GÖRMEZ (bağlam zinciri yok); planlayıcının bağımsız alt görevler
    üretmesi varsayımıyla çalışır, sentez birleştirir. Sunucu slot
    sayısından fazlası kuyruğa girer — workers = min(slots, görev).
    """
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

    def _emit(ev):
        if on_event:
            try:
                on_event(ev)
            except Exception:  # noqa: BLE001
                pass

    forced = str(settings.get("swarm", "forced_profile", "auto")
                 or "auto")
    if forced != "auto" and forced not in subagents.SUBAGENT_PROFILES:
        forced = "auto"

    def _one(i: int, sub_task: str) -> dict:
        prof_key = (forced if forced != "auto"
                    else subagents.pick_profile(sub_task))
        if prof_key:
            role = subagents.name_for(prof_key)
            role_prompt = (subagents.prompt_for(prof_key)
                           + subagents.stack_hint(sub_task))
        else:
            role = f"Alt görev {i + 1}/{len(subs)}"
            role_prompt = ""
        _emit({"type": "pass", "role": role})
        try:
            sub = ChatIn(message=(
                f"[ALT GÖREV {i + 1}/{len(subs)} — {role}]\n"
                f"{role_prompt}\n{sub_task}\n\n"
                "Bu alt görevi tamamla; gereken araçları kullan. Kısa ve "
                "net sonuç ver."),
                project_id=project_id, conversation_id=conv_id,
                run_kind="swarm")
            res = _srv._chat_impl(sub)
            out = (res.get("reply") or "(boş yanıt)")[:4000]
            tools_used = res.get("tools") or []
        except Exception as e:  # noqa: BLE001 — tek görev diğerlerini bozmasın
            out = f"Alt görev hatası: {e}"
            tools_used = []
        _emit({"type": "pass_done", "role": role, "tools": tools_used})
        return {"role": role, "task": sub_task[:300], "reply": out,
                "tools": tools_used}

    workers = max(1, min(slots, len(subs)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(lambda a: _one(*a),
                              enumerate(subs)))
    passes = results
    ctx = "".join(f"\n### {p['role']}: {p['task']}\n"
                  f"{p['reply'][:1200]}\n" for p in passes)

    # Sentez: tüm alt görev çıktılarını tek final yanıtta birleştir
    _emit({"type": "pass", "role": "Sentezci"})
    syn_res = _srv._chat_impl(ChatIn(
        message=("[SENTEZ — FİNAL YANIT]\n"
                 "Aşağıdaki alt görev sonuçlarını tek bir tutarlı "
                 "Türkçe final yanıtında birleştir: ne yapıldı, "
                 "sonuçlar, varsa riskler/eksikler. Araç çıktısı "
                 "dökme, ham liste basma — okunabilir özet ver.\n\n"
                 "Orijinal görev:\n" + task + "\n\n"
                 "Alt görev sonuçları:\n" + ctx[-6000:]),
        project_id=project_id, conversation_id=conv_id,
        run_kind="swarm"))
    final = syn_res.get("reply") or "(sentez boş döndü)"
    journal.append("agent",
                   f"Swarm görevi (paralel): {task[:80]}",
                   data={"subtasks": len(subs), "parallel": workers,
                         "conversation_id": conv_id})
    card = {"title": "🧩 Swarm Özeti", "badge": f"{len(subs)} alt görev",
            "rows": [{"k": p["role"],
                      "v": (p["task"][:90] +
                            (f" · araçlar: {', '.join(p['tools'][:5])}"
                             if p.get("tools") else ""))}
                     for p in passes]}
    card_json = json.dumps(card, ensure_ascii=False)
    return {"ok": True, "conversation_id": conv_id, "passes": passes,
            "reply": final + f"\n\n```uicard\n{card_json}\n```",
            "used": "swarm-par:" + "+".join(p["role"] for p in passes)}


def _swarm_execute(task: str, subs: list[str], conv_id: str,
                   project_id: str | None = None,
                   on_event=None) -> dict:
    """Onaylı planı icra eder — izole alt-ajanlar + sentez.
    _run_swarm'ın icra bölümü; on_event SSE için."""

    # Mimar+ paralel varyant: sunucu slot'u varsa bağımsız alt
    # görevler ThreadPoolExecutor ile aynı anda koşar.
    _slots = _swarm_parallel_slots()
    if _slots > 1 and len(subs) > 1:
        return _swarm_execute_parallel(task, subs, conv_id, project_id,
                                       on_event, slots=_slots)

    def _emit(ev):
        if on_event:
            on_event(ev)

    def _run(msg: str, role: str = ""):
        if role:
            _emit({"type": "pass", "role": role})
        sub = ChatIn(message=msg, project_id=project_id,
                     conversation_id=conv_id, run_kind="swarm")
        return _srv._chat_impl(sub)

    # Alt görev metnine göre rol profili seçilir (subagents.py) —
    # swarm.forced_profile ayarı doluysa tüm görevlere o rol zorlanır.
    forced = str(settings.get("swarm", "forced_profile", "auto")
                 or "auto")
    if forced != "auto" and forced not in subagents.SUBAGENT_PROFILES:
        forced = "auto"
    passes: list[dict] = []
    ctx = ""
    for i, sub_task in enumerate(subs, 1):
        prof_key = (forced if forced != "auto"
                    else subagents.pick_profile(sub_task))
        if prof_key:
            role = subagents.name_for(prof_key)
            role_prompt = (subagents.prompt_for(prof_key)
                           + subagents.stack_hint(sub_task))
        else:
            role = f"Alt görev {i}/{len(subs)}"
            role_prompt = ""
        _emit({"type": "pass", "role": role})
        prev = ("\n\nÖnceki alt görev sonuçları (bağlam — tekrar "
                "etme, üzerine inşa et):\n" + ctx[-3000:]) if ctx else ""
        res = _run(
            f"[ALT GÖREV {i}/{len(subs)} — {role}]\n"
            f"{role_prompt}\n{sub_task}\n{prev}\n\n"
            "Bu alt görevi tamamla; gereken araçları kullan. Kısa ve "
            "net sonuç ver.", role=role)
        out = (res.get("reply") or "(boş yanıt)")[:4000]
        tools_used = res.get("tools") or []
        passes.append({"role": role, "task": sub_task[:300],
                       "reply": out, "tools": tools_used})
        _emit({"type": "pass_done", "role": role,
               "tools": tools_used})
        ctx += f"\n### {role}: {sub_task}\n{out[:1200]}\n"

    # Sentez: tüm alt görev çıktılarını tek final yanıtta birleştir
    _emit({"type": "pass", "role": "Sentezci"})
    syn_res = _run(
        "[SENTEZ — FİNAL YANIT]\n"
        "Aşağıdaki alt görev sonuçlarını tek bir tutarlı Türkçe final "
        "yanıtında birleştir: ne yapıldı, sonuçlar, varsa riskler/"
        "eksikler. Araç çıktısı dökme, ham liste basma — okunabilir "
        "özet ver.\n\nOrijinal görev:\n" + task + "\n\n"
        "Alt görev sonuçları:\n" + ctx[-6000:])
    final = syn_res.get("reply") or "(sentez boş döndü)"
    journal.append("agent",
                   f"Swarm görevi: {task[:80]}",
                   data={"subtasks": len(subs),
                         "conversation_id": conv_id})
    card = {"title": "🧩 Swarm Özeti", "badge": f"{len(subs)} alt görev",
            "rows": [{"k": p["role"],
                      "v": (p["task"][:90] +
                            (f" · araçlar: {', '.join(p['tools'][:5])}"
                             if p.get("tools") else ""))}
                     for p in passes]}
    card_json = json.dumps(card, ensure_ascii=False)
    return {"ok": True, "conversation_id": conv_id, "passes": passes,
            "reply": final + f"\n\n```uicard\n{card_json}\n```",
            "used": "swarm:" + "+".join(p["role"] for p in passes)}

def _run_team(body: TeamIn, on_event=None) -> dict:
    """Ekip orkestrasyonu — on_event verilirse pass/delta olayları
    yayınlanır (SSE için)."""
    task = (body.task or "").strip()
    if not task:
        raise HTTPException(400, "task gerekli")
    custom = []
    if (body.preset or "").lower() != "debate":
        for r in settings.get("ekip", "roles", []) or []:
            if isinstance(r, dict) and r.get("ad") and r.get("yonerge"):
                custom.append((str(r["ad"]), str(r["yonerge"])))
            elif isinstance(r, str) and "|" in r:
                ad, _, yd = r.partition("|")
                if ad.strip() and yd.strip():
                    custom.append((ad.strip(), yd.strip()))
    roles = list(DEBATE_ROLES if (body.preset or "").lower() == "debate"
                 else (custom or TEAM_ROLES))
    if body.roles:
        allowed = {n.lower(): (n, d) for n, d in roles}
        # Subagent profilleri de rol olarak kabul edilir — anahtar veya
        # görünen ad ile eşleşirse profil prompt'u yönerge olur.
        prof_by = {}
        for k, p in subagents.SUBAGENT_PROFILES.items():
            prof_by[k.lower()] = (p["name"], p["prompt"])
            prof_by[p["name"].lower()] = (p["name"], p["prompt"])
        picked = []
        for x in body.roles:
            key = x.strip().lower()
            if key in allowed:
                picked.append(allowed[key])
            elif key in prof_by:
                picked.append(prof_by[key])
        if picked:
            roles = picked[:4]
    conv_id = body.conversation_id or _resolve_conv_id(
        ChatIn(message=task, project_id=body.project_id))
    passes: list[dict] = []
    ctx = ""
    tok = _req_mode_token(ChatIn(message=task, project_id=body.project_id))
    try:
        for i, (name, directive) in enumerate(roles):
            if on_event:
                on_event({"type": "pass", "role": name,
                          "i": i + 1, "n": len(roles)})
            prev = (f"\n\nÖnceki rollerin çıktıları:\n{ctx[-4000:]}"
                    if ctx else "")
            msg = (f"[EKİP TURU {i + 1}/{len(roles)} — {name}]\n"
                   f"{directive}\n\nOrtak görev:\n{task}{prev}")
            sub = ChatIn(message=msg, project_id=body.project_id,
                         conversation_id=conv_id, run_kind="team")

            def _delta(ch, _n=name):
                if on_event:
                    on_event({"type": "delta", "role": _n, "text": ch})

            res = _srv._chat_impl(sub, on_delta=_delta)
            from . import _impl as _core
            _core._persist_chat(sub, res)
            reply = res.get("reply") or "(boş yanıt)"
            tools_used = res.get("tools") or []
            if tools_used and on_event:
                on_event({"type": "tools", "role": name,
                          "tools": tools_used})
            passes.append({"role": name, "reply": reply[:4000],
                           "used": res.get("used", ""),
                           "tools": tools_used})
            ctx += f"\n### {name}\n{reply[:1500]}\n"
        journal.append(
            "agent", f"Ekip görevi: {task[:80]}",
            data={"roles": [p["role"] for p in passes],
                  "conversation_id": conv_id})
    finally:
        if tok is not None:
            _tools_mod.REQUEST_MODE.reset(tok)
    tag = "⚖ Tartışma" if (body.preset or "").lower() == "debate" \
        else "✅ Ekip"
    summary = (f"{tag} tamamladı — {len(passes)} rol "
               f"({', '.join(p['role'] for p in passes)}). "
               "Tüm turlar sohbete işlendi; son rolün özeti:\n\n")
    card = {"title": f"{tag} Özeti", "badge": f"{len(passes)} rol",
            "rows": [{"k": p["role"],
                      "v": (p.get("used") or "") +
                           (f" · araçlar: {', '.join(p['tools'])}"
                            if p.get("tools") else "")}
                     for p in passes]}
    card_json = json.dumps(card, ensure_ascii=False)
    return {"ok": True, "conversation_id": conv_id, "passes": passes,
            "reply": summary + (passes[-1]["reply"] if passes else "")
            + f"\n\n```uicard\n{card_json}\n```",
            "used": "ekip:" + "+".join(p["role"] for p in passes)}

@router.post("/api/team")
def team(body: TeamIn):
    """Çok-ajanlı sıralı işbirliği (swarm-lite): her rol aynı sohbet
    içinde sırayla bir tam ajan turu çalıştırır; çıktılar birikimli
    bağlam olur. Tek model, sıralı — RAM dostu."""
    return _run_team(body)

@router.post("/api/team/stream")
def team_stream(body: TeamIn):
    """Ekip görevini SSE ile akıtır: pass geçişleri + model deltaları.

    Satırlar: {"pass": {...}}, {"delta": "...", "role": "..."},
    {"done": true, "payload": {...}} — chat/stream ile aynı biçim."""
    q: queue.Queue = queue.Queue()

    def emit(obj):
        q.put(json.dumps(obj, ensure_ascii=False))

    emit({"start": True})

    def worker():
        try:
            res = _run_team(body, on_event=emit)
            emit({"done": True, "payload": res})
        except HTTPException as e:
            emit({"done": True, "payload": {
                "reply": f"Ekip hatası: {e.detail}", "ok": False}})
        except Exception as e:  # noqa: BLE001
            emit({"done": True, "payload": _core_honest(e)})

    threading.Thread(target=worker, daemon=True).start()

    def gen():
        # Keepalive — uzun ekip turunda sessiz kalmasın (chat stream
        # ile aynı desen).
        while True:
            try:
                payload = q.get(timeout=15)
            except queue.Empty:
                yield 'data: {"type":"ping"}\n\n'
                continue
            yield f"data: {payload}\n\n"
            try:
                if json.loads(payload).get("done"):
                    break
            except json.JSONDecodeError:
                continue

    return StreamingResponse(gen(), media_type="text/event-stream")

class SwarmIn(BaseModel):
    task: str
    project_id: str | None = None
    conversation_id: str | None = None

@router.post("/api/swarm")
def swarm(body: SwarmIn):
    """Swarm-lite orkestrasyonu (slash'sız erişim): planlayıcı görevi
    böler, her alt görevi izole bağlamla sıralı ajan turu çalıştırır,
    sentezci birleştirir. `/bol` komutunun API karşılığı."""
    return _run_swarm(body.task, project_id=body.project_id,
                      conversation_id=body.conversation_id)

@router.post("/api/swarm/stream")
def swarm_stream(body: SwarmIn):
    """Swarm görevini SSE ile akıtır: pass geçişleri + final payload.

    Satırlar: {"pass": {...}}, {"done": true, "payload": {...}} —
    /api/team/stream ile aynı biçim."""
    q: queue.Queue = queue.Queue()

    def emit(obj):
        q.put(json.dumps(obj, ensure_ascii=False))

    emit({"start": True})

    def worker():
        try:
            res = _run_swarm(body.task, project_id=body.project_id,
                             conversation_id=body.conversation_id,
                             on_event=emit)
            emit({"done": True, "payload": res})
        except HTTPException as e:
            emit({"done": True, "payload": {
                "reply": f"Swarm hatası: {e.detail}", "ok": False}})
        except Exception as e:  # noqa: BLE001
            emit({"done": True, "payload": _core_honest(e)})

    threading.Thread(target=worker, daemon=True).start()

    def gen():
        while True:
            try:
                payload = q.get(timeout=15)
            except queue.Empty:
                yield 'data: {"type":"ping"}\n\n'
                continue
            yield f"data: {payload}\n\n"
            try:
                if json.loads(payload).get("done"):
                    break
            except json.JSONDecodeError:
                continue

    return StreamingResponse(gen(), media_type="text/event-stream")

