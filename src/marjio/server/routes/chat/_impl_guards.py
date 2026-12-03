"""_chat_impl erken-aşama hatları — komut/niyet guard'ları (Faz C8).

Sohket turunun model çağrısından ÖNCEKİ deterministik bölümünü tek
fonksiyonda toplar. Her aşama sırayla çalışır; biri erken yanıt
üretirse `{"early": <response dict>}` döner ve _chat_impl onu
doğrudan return eder. Aşamalar:

  1. mod parse (_mode_enum — geçersiz mod 400)
  2. project_ctx (kısa etiket)
  3. `/derin <msg>` — derin profilli modele yönlendirme
  4. `/ajan <rol> <görev>` — rol talimatı enjeksiyonu
  5. `_tool_reply` — slash-komut dispatch (model çağrılmaz)
  6. doğal dil tercih kaydı ("hatırla: ...")
  7. `_run_plan` — çok adımlı istek → orkestra planı
  8. `rule_intent` — belirgin eylemler (prepare_project dahil)
  9. `_temporal_recall` — "dün ne yaptın" journal cevabı
 10. onay-yığını koruması (2+ bekleyen işlem)

Dönen dict: early, body (model_copy ile değişebilir), req_mode,
prep_note, intent, project_ctx. Appstore isimleri ImplObjectProxy
ile çağrı anında çözülür — test monkeypatch'leri görünür kalır.
"""
from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException

from marjio.server._app_proxy import (
    ImplObjectProxy as _ImplObjectProxy,
    ImplPendingToolsProxy as _ImplPendingToolsProxy,
)

for _n in ('_create_project', '_dispatch_intent', '_mode_enum',
           '_resolve_conv_id', '_run_plan', '_temporal_recall',
           '_tool_reply', 'engine', 'journal', 'models', 'persona',
           'rule_intent', 'subagents', 'workspaces'):
    globals()[_n] = _ImplObjectProxy(_n)
_pending_tools = _ImplPendingToolsProxy()


def run_guards(body) -> dict[str, Any]:
    """Erken-aşama hatları çalıştırır.

    `early` None değilse _chat_impl o dict'i doğrudan return eder.
    Aksi halde güncellenmiş body/req_mode/prep_note/intent/
    project_ctx ile devam edilir."""
    req_mode = None
    if body.mode:
        try:
            req_mode = _mode_enum(body.mode)
        except ValueError:
            raise HTTPException(400, f"Geçersiz mod: {body.mode}")
    # Erken-dönüş yanıtları da istek modunu yansıtmalı — aksi halde
    # "selam"+mode=yasak gibi kural yolu global modu raporluyordu.
    _eff_mode = req_mode.value if req_mode else engine.mode.value

    project_ctx = ""
    if body.project_id:
        p = workspaces.get(body.project_id)
        if p:
            project_ctx = f" [proje: {p['name']}]"

    # `/derin <mesaj>` — bu isteği derin profile sahip GGUF modeline zorla
    dm = re.match(r"(?i)^/derin\s+(.+)$", body.message.strip(), re.DOTALL)
    if dm:
        deep = next((m for m in models.all(enabled_only=True)
                     if m.backend == "gguf" and m.profile == "derin"),
                    None)
        if deep is None:
            return {"early": {"reply": "Envanterde 'derin' profilli GGUF model yok "
                             "(örn. Ornith-122B).",
                    "llm": False, "mode": _eff_mode,
                    "backend": "orchestrator"},
                    "body": body, "req_mode": req_mode,
                    "prep_note": "", "intent": None,
                    "project_ctx": project_ctx}
        journal.append("model", f"/derin → {deep.name}",
                       data={"message": dm.group(1)[:120]})
        body = body.model_copy(update={
            "message": dm.group(1).strip(), "model": deep.id})

    # /ajan <rol> <görev> — tek subagent profiliyle ajan turu.
    # Mesajı rol talimatıyla sarar; normal model/araç akışı devam eder
    # (swarm'ın tek-ajan karşılığı).
    _aj = body.message.strip()
    if _aj.lower().startswith("/ajan"):
        _ap = _aj.split(None, 2)
        _role_names = ", ".join(
            f"`{k}` ({subagents.name_for(k)})"
            for k in subagents.SUBAGENT_PROFILES)
        if len(_ap) < 3:
            return {"early": {"reply": "Kullanım: `/ajan <rol> <görev>`\n"
                    f"Roller: {_role_names}",
                    "backend": "arac", "llm": False,
                    "mode": _eff_mode},
                    "body": body, "req_mode": req_mode,
                    "prep_note": "", "intent": None,
                    "project_ctx": project_ctx}
        _rq = _ap[1].lower()
        _prof = next((k for k in subagents.SUBAGENT_PROFILES
                      if k == _rq or
                      subagents.SUBAGENT_PROFILES[k]["name"].lower()
                      == _rq), None)
        if _prof is None:
            return {"early": {"reply": f"Bilinmeyen rol: `{_ap[1]}`\n"
                    f"Roller: {_role_names}",
                    "backend": "arac", "llm": False,
                    "mode": _eff_mode},
                    "body": body, "req_mode": req_mode,
                    "prep_note": "", "intent": None,
                    "project_ctx": project_ctx}
        body = body.model_copy(update={"message":
            f"[AJAN — {subagents.name_for(_prof)}]\n"
            f"{subagents.prompt_for(_prof)}"
            f"{subagents.stack_hint(_ap[2])}\n\n"
            f"Görev:\n{_ap[2]}\n\nBu rolü üstlen; görevi tamamla ve "
            "kısa net sonuç ver."})

    # Slash-komutları araç katmanına gider (model çağrılmaz)
    tool_out = _tool_reply(
        body.message, body.project_id,
        conv_resolver=lambda: _resolve_conv_id(body))
    if tool_out is not None:
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id, "backend": "arac"})
        return {"early": {**tool_out, "llm": False,
                          "mode": _eff_mode},
                "body": body, "req_mode": req_mode,
                "prep_note": "", "intent": None,
                "project_ctx": project_ctx}

    # Doğal dil tercih kaydı — "bunu hatırla: X", "unutma: Y",
    # "kuralın olsun: Z" → persona'ya kalıcı 'tercih' olarak yazılır
    # (model çağrılmaz; iki nokta şartı belirsizliği keser).
    _pref_m = re.match(
        r"^\s*(?:bunu\s+)?(?:hat[ıi]rla|unutma|bunu\s+bil|"
        r"kural[ıi]n\s+olsun)\s*[:：]\s*(.+)$",
        body.message.strip(), flags=re.IGNORECASE)
    if _pref_m and len(_pref_m.group(1).strip()) >= 5:
        _ptxt = _pref_m.group(1).strip()[:300]
        persona.learn("user", "tercih", _ptxt)
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id,
                             "backend": "tercih"})
        return {"early": {"reply": "Not aldım — kalıcı tercih olarak "
                         f"kaydettim: {_ptxt[:140]}",
                "backend": "arac", "llm": False,
                "mode": _eff_mode},
                "body": body, "req_mode": req_mode,
                "prep_note": "", "intent": None,
                "project_ctx": project_ctx}

    # Çok adımlı istek → orkestra şefi: planla + adım adım çalıştır.
    # (Tek niyetlilerde None döner, akış devam eder.)
    plan_out = (None if body.no_plan
                else _run_plan(body.message, body.project_id))
    if plan_out is not None:
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id,
                             "backend": "orkestra-plani"})
        return {"early": {**plan_out, "llm": False,
                          "mode": _eff_mode},
                "body": body, "req_mode": req_mode,
                "prep_note": "", "intent": None,
                "project_ctx": project_ctx}

    # Kural niyet eşleştirici — belirgin eylemleri model beklemeden yakalar
    intent = rule_intent(body.message)
    prep_note = ""
    if intent is not None and intent.get("tool") == "prepare_project":
        # "hazırla/oluştur" isteği: önce projeyi kur, sonra modele brief'i
        # verip devam ettir (açıklama yerine icra bekleniyor).
        path = intent.get("path") or ""
        if not path:
            intent = None
        else:
            name = path.replace("/", "\\").rstrip("\\").split("\\")[-1] or "Proje"
            try:
                proj = _create_project(name.title(), path,
                                       intent.get("brief", ""))
                prep_note = (f"[Sistem: '{name}' projesi '{path}' altında "
                             f"oluşturuldu (id={proj['id']}). Kullanıcının "
                             f"brief'i: {intent.get('brief','')[:400]}. "
                             f"Şimdi brief'i araç çağrılarıyla UYGULA — "
                             f"dosyaları write_file ile yaz, bitince özetle.]")
                body = body.model_copy(update={"project_id": proj["id"]})
                journal.append("chat", body.message[:200],
                               data={"project_id": proj["id"],
                                     "backend": "orkestrator-hazirla"})
            except HTTPException as e:
                return {"early": {"reply": f"Proje oluşturulamadı: {e.detail}",
                        "llm": False, "mode": _eff_mode,
                        "backend": "orchestrator"},
                        "body": body, "req_mode": req_mode,
                        "prep_note": "", "intent": intent,
                        "project_ctx": project_ctx}
    if intent is not None and intent.get("tool") != "prepare_project":
        out = _dispatch_intent(intent, body.project_id,
                               user_text=body.message)
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id,
                             "backend": "orkestrator-kural",
                             "intent": intent.get("tool"),
                             "via": intent.get("_via") or "regex"})
        return {"early": {**out, "llm": False,
                          "mode": _eff_mode},
                "body": body, "req_mode": req_mode,
                "prep_note": prep_note, "intent": intent,
                "project_ctx": project_ctx}

    # Zamansal hatırlama — "dün ne yaptın?" gibi sorular model
    # çağırmadan journal'dan cevaplanır (hızlı + deterministik).
    recall = _temporal_recall(body.message)
    if recall is not None:
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id,
                             "backend": "orkestrator-hatirla"})
        return {"early": {**recall, "llm": False,
                          "mode": _eff_mode},
                "body": body, "req_mode": req_mode,
                "prep_note": prep_note, "intent": intent,
                "project_ctx": project_ctx}

    # I6 — onay yığını koruması: 2+ bekleyen işlem varken modeli çağırma.
    # Deterministik kısa yönlendirme döner; modelin tek harfli/belirsiz
    # mesajlara ("c") uydurma araç çağrısı üretmesi böylece engellenir.
    # Slash komutları (/onay, /reddet, /hatirlat) yukarıda işlendiği için
    # onay kuyruğunu yönetmek hâlâ mümkün. _pending_tools yalnızca OKUNUR
    # (rebind yapılmaz — test monkeypatch'leri ve exec namespace korunur).
    if len(_pending_tools) >= 2:
        _n_pending = len(_pending_tools)
        journal.append("chat", body.message[:200],
                       data={"project_id": body.project_id,
                             "backend": "approval-pileup-guard",
                             "pending_count": _n_pending})
        return {"early": {"reply": (f"⏳ {_n_pending} işlem onayınızı bekliyor. "
                          "Önce `/onay` yazın (veya **Onayla**ya basın); "
                          "devamını onay sonrası konuşuruz. Vazgeçmek için "
                          "`/reddet`."),
                "llm": False, "mode": _eff_mode,
                "backend": "approval-pileup-guard",
                "pending_count": _n_pending},
                "body": body, "req_mode": req_mode,
                "prep_note": prep_note, "intent": intent,
                "project_ctx": project_ctx}

    return {"early": None, "body": body, "req_mode": req_mode,
            "prep_note": prep_note, "intent": intent,
            "project_ctx": project_ctx}
