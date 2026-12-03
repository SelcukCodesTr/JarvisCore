"""_chat_impl backend dalları — extllm/GGUF/Ollama/harici llama-server.

Faz C7: _impl.py'den ayrıldı. run_backends() sohbet turunun model
çağrısı bölümünü tek fonksiyonda toplar: dört backend'in run_agent
orkestrasyonu, native-tools `_llm_call` varyantları, plan-first,
otomatik eskalasyon, reflection ve ikinci-göz çağrısı üretimi.

Girdi ctx dict'iyle gelir (closure'lar _impl'de tanımlı kalır ve
çağrı anında çözülür); çıktı agent/reply/used/review_call + olası
early-return dict'i. App store'larına erişim ImplObjectProxy ile
geç bağlanır — test monkeypatch'leri (`_impl.*` / `srv.*`) görünür.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

from marjio.core.orc_agent import (_collapse_repeats,
                                   _is_action_request)
from marjio.core.tools import REQUEST_MODE as _REQ_MODE_CTX
from marjio.core.orc_parse import restore_full_contract
from marjio.core.toolschemas import openai_tools
from marjio.server._app_proxy import ImplObjectProxy as _ImplObjectProxy


def _stream_degenerate(buf: str) -> bool:
    """Akış sırasında dejenerasyon — metnin kuyruğu aynı paragraf
    bloğunun 3+ tekrarından oluşuyorsa True.

    Tam metin beklenmeden erken kesme için kullanılır; orc_agent'taki
    _collapse_repeats ise nihai yanıtı kırpar (akışta gönderilen
    deltalar geri alınamaz, ama kalan ~yüz saniye ve token'lar
    kurtarılır)."""
    if len(buf) < 1200:
        return False
    tail = buf[-3000:]
    blocks = [re.sub(r"\s+", " ", b).strip().lower()
              for b in re.split(r"\n\s*\n", tail) if b.strip()]
    # Kuyruk ortadan bölünmüş olabilir — ilk bloğu at
    if len(blocks) > 6:
        blocks = blocks[1:]
    for k in (1, 2, 3):
        if len(blocks) < 3 * k:
            continue
        u = blocks[-k:]
        if (u == blocks[-2 * k:-k] == blocks[-3 * k:-2 * k]
                and sum(len(x) for x in u) >= 120):
            return True
    return False

for _n in ('_activity', '_activity_done', '_dispatch_intent',
           '_escalation_target', '_load_args', '_model_fit_warning',
           '_native_unsupported', '_ollama_model_name',
           '_plan_first_needed', '_rule_reply', '_vision_args',
           'agentruns', 'compress_agent_messages',
           'engine', 'journal', 'llm', 'models', 'ollama',
           'run_agent', 'settings', 'workspaces'):
    globals()[_n] = _ImplObjectProxy(_n)


def _claim_fs_root(body) -> str:
    """claimverify için proje kökü — proje yoksa boş (DoD-5
    iddiası 'unresolved' kalır, uydurma 'missing' üretmez)."""
    try:
        pid = getattr(body, "project_id", "") or ""
        if not pid:
            return ""
        p = workspaces.get(pid)
        return str((p or {}).get("root_path") or "")
    except Exception:
        return ""


_CONT_PHRASES = {
    "devam", "devam et", "devam edin", "devam edelim", "devam et devam",
    "evet", "evet devam et", "evet devam", "olur", "olur devam et",
    "tamam", "tamam devam et", "onaylıyorum", "onayla", "onay ver",
    "sürdür", "devam sürüyor", "devam et devam et", "evet onaylıyorum",
    "tabii", "tabii devam et", "elbette", "elbette devam et",
}


def _is_continuation(text: str) -> bool:
    """Mesaj yalnızca 'devam et/evet/olur' tipi devam sinyali mi?

    Saha vakası: 'devam et' embed'de 'chat' sınıfına düşüyor →
    is_action_request False → otonom kurtarma hiç ateşlenmiyordu;
    model de toolsuz zayıf final üretince tur boşa gidiyordu."""
    t = re.sub(r"\s+", " ", (text or "").strip().lower()
               ).strip(" .!?,")
    return t in _CONT_PHRASES


def _continuation_task(body) -> str:
    """Devam mesajı için kurtarma görevi: konuşmadaki son gerçek
    (devam-olmayan) kullanıcı isteklerini bulur — son 3 tanesi
    bağlam olarak birleştirilir ('neden tespit etmedin?' gibi
    ara sorular asıl işi gölgelemesin diye hepsi verilir).
    Yoksa mesajın kendisi."""
    msg = str(getattr(body, "message", "") or "")
    try:
        from marjio.server import app as _srv  # noqa: PLC0415
        cid = getattr(body, "conversation_id", "") or ""
        if cid:
            hist = _srv.conversations.history(cid, limit=40) or []
            reqs: list[str] = []
            for h in reversed(hist):
                if h.get("role") != "user":
                    continue
                u = str(h.get("content") or "").strip()
                if u and not _is_continuation(u):
                    reqs.append(u[:400])
                    if len(reqs) >= 3:
                        break
            if reqs:
                reqs.reverse()
                return ("\n---\n".join(reqs)[:2000]
                        + "\n\n[Kullanıcı bu işin devam etmesini "
                          "istedi — kaldığı yerden sürdür, sorma "
                          "ve tamamla.]")
    except Exception:  # noqa: BLE001
        pass
    return msg


# Kısa düzeltme/yanıltma mesajları — bunlar yeni görev değil, önceki
# isteğin bağlam düzeltmesi. Kurtarmaya bunları görev diye vermek
# smolagents'i 'ne istediğinizi belirtin' meta-metnine sürüklüyor
# (saha: 'otomasyon görevi değil bu. mevcut projeyle ilgili.')
_CORRECTION_RE = re.compile(
    r"\b(değil|yanlış|kastım|demek istedim|ile ilgili|değil bu|"
    r"hayır|öyle değil|yanlış anladın|düzeltme)\b", re.I)

# smolagents çıktısı 'başarı' sayılmamalı desenler — ajan anlamadıysa
# açıklayıcı soru/netleştirme döküyor; tool_calls>0 olsa bile teslim
# değildir (meta-reasoning sızıntısı saha vakası).
_ANSWER_CLARIFY_RE = re.compile(
    r"(belirtin|netleştirin|açıkça belirt|ne istediğinizi|"
    r"yardımcı olmaya hazırım|hedefinizi netleştir)", re.I)


def _recent_user_requests(body, n: int = 3) -> list[str]:
    """Konuşmadaki son gerçek kullanıcı istekleri — devam/kontrol/
    köşeli-parantezli alıntılar elenir."""
    reqs: list[str] = []
    try:
        from marjio.server import app as _srv  # noqa: PLC0415
        cid = getattr(body, "conversation_id", "") or ""
        if not cid:
            return reqs
        hist = _srv.conversations.history(cid, limit=40) or []
        for h in reversed(hist):
            if h.get("role") != "user":
                continue
            u = str(h.get("content") or "").strip()
            if not u or _is_continuation(u) \
                    or u.lstrip().startswith("["):
                continue
            reqs.append(u[:400])
            if len(reqs) >= n:
                break
    except Exception:  # noqa: BLE001
        pass
    reqs.reverse()
    return reqs


def _rescue_task(body) -> str:
    """Kurtarma görevi için en doğru metin:

    - 'devam et' tipi → _continuation_task (son istekler birleşik)
    - kısa düzeltme/yanıltma ('değil bu', 'kastım'...) → son gerçek
      istek + düzeltme notu (aksi halde smolagents'e anlamsız görev
      gider — saha: meta-cevap üretip 'başarı' sayıldı)
    - diğer → mesajın kendisi"""
    msg = str(getattr(body, "message", "") or "")
    if _is_continuation(msg):
        return _continuation_task(body)
    if _CORRECTION_RE.search(msg) and len(msg) < 300:
        reqs = _recent_user_requests(body)
        if reqs:
            return ("\n---\n".join(reqs)[:1800]
                    + f"\n\n[Kullanıcı düzeltmesi/bağlam: {msg[:300]}]")
    return msg


def _autonomous_rescue(agent: dict, body) -> dict:
    """Birincil ajan döngüsü eylem isteğini teslim edemediğinde
    isteği smolagents motoruna devreder — 'yazdığım ne ise
    yapılsın' garantisinin son ağı.

    Tetikleyiciler (hepsi action-request + pending/ask_user yok
    koşuluyla):
    - tool_calls == 0 (model hiç araç çalıştırmadı)
    - dod.claim_unverified / claim_contradicted (teslim iddiası
      kanıtsız veya disk çürütmeli)
    - final reply boş/hata

    Başarılıysa agent['reply'] kurtarma çıktısıyla değiştirilir,
    agent['autonomous_rescue']=True işaretlenir. Herhangi bir
    hatada orijinal agent dokunulmadan döner."""
    try:
        if not bool(settings.get("chat", "autonomous_rescue", True)):
            return agent
    except Exception:
        pass
    if not isinstance(agent, dict) or not agent.get("final", True):
        return agent
    if "ask_user" in (agent.get("tools") or []):
        return agent
    if "Onay gerekiyor" in str(agent.get("reply") or ""):
        return agent
    _msg = str(getattr(body, "message", "") or "")
    _cont = _is_continuation(_msg)
    try:
        from marjio.core import stall_detect as _sd
        if not _cont and not _sd.is_action_request(_msg):
            return agent
    except Exception:
        if not _cont:
            return agent
    _dod = agent.get("dod") or {}
    _needs = (not agent.get("tool_calls")
              or _dod.get("claim_unverified")
              or _dod.get("claim_contradicted")
              or not str(agent.get("reply") or "").strip()
              or str(agent.get("reply") or "").startswith(
                  "Model hatası"))
    if not _needs:
        return agent
    # İlerleme koruması — ana ajan 20+ araç çalıştırmışsa smolagents
    # (15 adım, transkriptsiz) aynı işi baştan yapamaz; ya meta-cevap
    # üretir ya da yazma işlerini tekrarlar. Bu eşikte kurtarma yerine
    # orijinal sonuç korunur (devam 'devam et' ile resume edilir).
    if int(agent.get("tool_calls") or 0) >= 20:
        journal.append(
            "system",
            "Otonom kurtarma atlandı — ana ajan çok ilerledi",
            data={"tool_calls": agent.get("tool_calls"),
                  "reason": "advanced_progress"})
        return agent
    try:
        from marjio.core import autonomous as _aut
        _root = _claim_fs_root(body)
        _task = _rescue_task(body)
        journal.append("system", "Otonom kurtarma devreye girdi",
                       data={"task": _task[:200], "root": _root,
                             "reason": "zero_tool" if not
                             agent.get("tool_calls") else "unverified",
                             "continuation": _cont})
        _ans = _aut.run(_task, root=_root, max_steps=15)
        _tcs = int((_aut.last_stats or {}).get("tool_calls") or 0)
        _ans = str(_ans or "")
        _meta_dump = (_tcs > 0
                      and _ans.count("?") >= 2
                      and bool(_ANSWER_CLARIFY_RE.search(_ans)))
        if (_ans and not _meta_dump
                and not _ans.startswith("Model hatası")
                and _tcs > 0):
            agent["reply"] = ("_🤖 Otonom ajan (smolagents) görevi "
                              "tamamladı:_\n\n" + str(_ans))
            agent["tools"] = list(agent.get("tools") or []) \
                + ["autonomous"]
            agent["autonomous_rescue"] = True
            agent["tool_calls"] = max(int(agent.get("tool_calls")
                                          or 0), 1)
            journal.append("system", "Otonom kurtarma başarılı",
                           data={"answer": str(_ans)[:300],
                                 "tool_calls": _tcs})
        elif _meta_dump:
            # smolagents araç çağırdı ama çıktı netleştirme sorusu
            # dökümü — 'başarı' sayılmaz, orijinal yanıt korunur.
            journal.append("system",
                           "Otonom kurtarma meta-cevap üretti — "
                           "sonuç güvenilmez, orijinal yanıt "
                           "korunuyor",
                           data={"task": _task[:200],
                                 "answer": _ans[:200]})
        elif _ans and _tcs == 0:
            # smolagents de araç çağıramadı — 'başarı' gösterme,
            # akıl-yürütme metnini teslim sayma (saha vakası:
            # reasoning dökümü 'görev tamamladı' diye sunuldu).
            journal.append("system",
                           "Otonom kurtarma araç çağırmadı — "
                           "sonuç güvenilmez, orijinal yanıt "
                           "korunuyor",
                           data={"task": _task[:200]})
        else:
            journal.append("system", "Otonom kurtarma boş döndü",
                           data={"task": str(getattr(
                               body, "message", ""))[:200]})
    except Exception as _re:  # noqa: BLE001
        journal.append("system", "Otonom kurtarma başarısız",
                       data={"error": str(_re)[:200]})
    # Son çare — model bağımsız kural-niyet yürütücüsü: smolagents
    # de araç üretemediyse yaygın dosya/komut işlerini
    # rule_intent + _dispatch_intent ile deterministik yapar.
    # Onay gerektiren işler pending'e düşer (akış yine kullanıcıda).
    if not agent.get("autonomous_rescue"):
        try:
            _rule_fallback(body, agent)
        except Exception:  # noqa: BLE001
            pass
    return agent


def _rule_fallback(body, agent: dict) -> bool:
    """Kural-niyet deterministik yürütücü — son çare katmanı.

    smolagents'in iki denemesi de araçsız kaldığında çalışır.
    Aday metinler: orijinal mesaj + (devamsa) son kullanıcı
    istekleri tek tek. İlk eşleşen rule_intent _dispatch_intent
    ile yürütülür; çıkan cevap agent['reply']'a '⚙️' önekiyle
    yazılır. Başarılıysa True."""
    try:
        from marjio.core.orc_rules import rule_intent as _ri  # noqa: PLC0415
        from ._impl_intents import _dispatch_intent as _disp  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return False
    msg = str(getattr(body, "message", "") or "")
    candidates = [msg]
    if _is_continuation(msg):
        try:
            from marjio.server import app as _srv  # noqa: PLC0415
            cid = getattr(body, "conversation_id", "") or ""
            hist = _srv.conversations.history(cid, limit=40) or []
            reqs = []
            for h in reversed(hist):
                if h.get("role") != "user":
                    continue
                u = str(h.get("content") or "").strip()
                if u and not _is_continuation(u):
                    reqs.append(u)
                    if len(reqs) >= 3:
                        break
            candidates = list(reversed(reqs)) + [msg]
        except Exception:  # noqa: BLE001
            pass
    pid = getattr(body, "project_id", None)
    for cand in candidates:
        try:
            intent = _ri(cand)
        except Exception:  # noqa: BLE001
            continue
        if not intent or intent.get("tool") in (
                None, "prepare_project", "ask_user"):
            continue
        out = _disp(intent, pid, user_text=cand)
        rep = str((out or {}).get("reply") or "")
        if not rep:
            continue
        agent["reply"] = ("_⚙️ Kural yürütücüsü (model'siz) "
                          "işi sonuçlandırdı:_\n\n" + rep)
        agent["tools"] = list(agent.get("tools") or []) \
            + ["rule-engine"]
        agent["autonomous_rescue"] = "rule"
        journal.append("system", "Kural yürütücüsü devreye girdi",
                       data={"tool": intent.get("tool"),
                             "task": cand[:150],
                             "pending": "Onay" in rep})
        return True
    return False


def _native_probe(model_rec) -> bool | None:
    """Native-tools desteğini model başına tek seferlik probe'la.

    Sonuç ``data/native_probe.json``'da kalıcı — restart'ta yeniden
    sormaz. True = sunucu tools payload'unu kabul etti; False =
    kesin desteklenmiyor (_native_unsupported); None = probe
    yapılamadı (transport hatası — karar verme, lazy yol çalışsın).
    """
    key = str(getattr(model_rec, "id", None) or model_rec.name)
    try:
        cache_file = journal.path.parent / "native_probe.json"
    except Exception:  # noqa: BLE001
        cache_file = None
    cache: dict = {}
    if cache_file is not None:
        try:
            loaded = json.loads(
                cache_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cache = loaded
        except Exception:  # noqa: BLE001 — dosya yok/bozuksa sıfırdan
            pass
    hit = cache.get(key)
    if isinstance(hit, dict) and "ok" in hit:
        return bool(hit["ok"])
    try:
        r = llm.chat([{"role": "user", "content": "ping"}],
                     tools=openai_tools())
    except Exception:  # noqa: BLE001
        return None
    if r.get("ok"):
        ok = True
    elif _native_unsupported(str(r.get("error") or "")):
        ok = False
    else:
        return None   # model/transport hatası — destek hakkında sus
    if cache_file is not None:
        cache[key] = {"ok": ok, "ts": time.time()}
        try:
            cache_file.write_text(
                json.dumps(cache, ensure_ascii=False, indent=1),
                encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    try:
        journal.append("model", "Native-tools probu",
                       data={"model": key, "ok": ok})
    except Exception:  # noqa: BLE001
        pass
    return ok


def _vision_prepass(model_rec, messages: list) -> str:
    """Görseli vision modeline TEK seferlik analiz ettirir.

    Aktif model mmproj'suzken tüm turu VL'e devretmek agent
    döngüsünü de VL'e bırakıyordu — Qwen3VL-8B tool-call'da zayıf
    (dosya ezme, markup sızıntısı, tekrar dejenerasyonu). Burada VL
    yalnızca son kullanıcı mesajındaki image_url part'larını okuyup
    kısa bir analiz üretir; ajan döngüsü kod modelinde kalır.
    VL bu fonksiyondan sonra yüklü kalır — _run_gguf ensure_model
    çağrısıyla kod modeline geri döner.
    """
    try:
        _la = _load_args(model_rec.path,
                         ctx_override=getattr(model_rec, "ctx_size", 0)
                         or None)
        _activity("model", f"Görsel analiz modeli yükleniyor: "
                           f"{model_rec.name}")
        try:
            ens = llm.ensure_model(
                model_rec.path,
                n_gpu_layers=_la["n_gpu_layers"],
                ctx_size=_la["ctx_size"],
                extra_args=_la["extra_args"])
        finally:
            _activity_done("model")
        if not ens.get("ok"):
            journal.append("system", "Vision pre-pass: model yüklenemedi",
                           data={"model": model_rec.name,
                                 "error": str(ens.get("error"))[:200]})
            return ""
        # Son user mesajı image_url part'ları taşır — VL'e yalnızca
        # o mesajı ver (tarih gereksiz token yakar).
        last_user = next((m for m in reversed(messages)
                          if m.get("role") == "user"), None)
        if last_user is None:
            return ""
        _activity("llm", f"Görsel analiz: {model_rec.name}")
        try:
            r = llm.chat(
                [{"role": "system", "content":
                  "Sen bir görsel analiz asistanısın. Kullanıcının "
                  "görsel(ler)le ilgili sorusunu veya isteğini "
                  "görsele dayanarak kısa ve somut yanıtla: nesneleri, "
                  "metinleri, renkleri, düzeni ve kullanıcının "
                  "muhtemel amacını belirt. Eylem isteklerinde görselin "
                  "içeriğini/niteliklerini raporla; dosya yolu veya kod "
                  "uydurma."},
                 dict(last_user)],
                max_tokens=700, temperature=0.3)
        finally:
            _activity_done("llm")
        txt = (r.get("reply") or "").strip() if r.get("ok") else ""
        journal.append("system", "Vision pre-pass tamamlandı",
                       data={"model": model_rec.name,
                             "chars": len(txt)})
        return txt
    except Exception as e:  # noqa: BLE001 — pre-pass opsiyonel
        try:
            journal.append("system", "Vision pre-pass hatası",
                           data={"error": str(e)[:200]})
        except Exception:  # noqa: BLE001
            pass
        return ""


def _inject_vision_text(messages: list, caption: str,
                        model_name: str) -> None:
    """image_url part'larını söküp yerine metin analizini koyar —
    mmproj'suz kod modeli binary görsel verisini işleyemez."""
    note = (f"\n\n[Görsel analizi — {model_name} ile üretildi]: "
            f"{caption}")
    for m in reversed(messages):
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, list):
            texts = [p.get("text", "") for p in c
                     if isinstance(p, dict) and p.get("type") == "text"]
            m["content"] = "".join(texts) + note
        elif isinstance(c, str):
            m["content"] = c + note
        return


# Native şema diyeti — 37 aracın şeması ~5-7k token; istekle ilgisiz
# 'ağır' kategoriler elenince her turun prefill'i düşer. Metin
# protokolü fallback'i (TOOL_CONTRACT) tüm araçları bildiği için
# eleme yalnız native keşfi kısar — dispatch yine her aracı çalıştırır.
_AGENT_SCHEMA_GATE = {
    "gmail": r"mail|e-?posta|eposta|gmail|inbox|posta",
    "browser_observe": r"taray[ıi]c[ıi]|browser|chrome",
    "browser_act": r"taray[ıi]c[ıi]|browser|chrome",
    "forge_tool": r"forge|karantina|quarantine",
    "quarantine_file": r"forge|karantina|quarantine",
    "schedule_reminder": r"hat[ıi]rlat|remind|alarm|takvim|randevu",
}


def _agent_tool_schemas(message: str) -> list:
    """İstekle ilgisiz ağır araçların native şemalarını eler."""
    try:
        schemas = openai_tools()
    except Exception:  # noqa: BLE001
        return []
    low = (message or "").lower()
    return [s for s in schemas
            if not (rx := _AGENT_SCHEMA_GATE.get(
                str((s.get("function") or {}).get("name") or "")))
            or re.search(rx, low)]


def run_backends(ctx: dict[str, Any]) -> dict[str, Any]:
    """Backend seçimi + ajan döngüsü.

    ctx anahtarları: body, messages, active, on_delta, _llm_meta,
    _llm_label, _should_stop, _rounds, collected_sources,
    used_tools, agent_artifacts, _ar, _ar_finish, img_paths,
    project_ctx, ost, st.

    Dönen dict: agent, reply, used, review_call, active, t_load_ms,
    vision_note — ya da {"early": <final response dict>} (backend
    erken dönüş yaptıysa; _chat_impl bunu doğrudan return eder).
    """
    body = ctx["body"]
    messages = ctx["messages"]
    active = ctx["active"]
    on_delta = ctx["on_delta"]
    _llm_meta = ctx["_llm_meta"]
    _llm_label = ctx["_llm_label"]
    _should_stop = ctx["_should_stop"]
    _rounds = ctx["_rounds"]
    collected_sources = ctx["collected_sources"]
    used_tools = ctx["used_tools"]
    touched_files = ctx.get("touched_files")
    agent_artifacts = ctx["agent_artifacts"]
    _ar = ctx["_ar"]
    _ar_finish = ctx["_ar_finish"]
    img_paths = ctx["img_paths"]
    project_ctx = ctx["project_ctx"]
    ost = ctx["ost"]
    st = ctx["st"]

    on_event = ctx.get("on_event")

    def _agent_event(ev):
        agentruns.record_event((_ar or {}).get("id"), ev)
        if on_event is not None:
            try:
                if ev.get("type") == "llm":
                    # Canlı bağlam göstergesi — _est_tokens ile aynı
                    # kaba tahmin (~3 karakter/token); altın
                    # değil, yön gösterimi.
                    ev = {**ev,
                          "ctx_est": sum(
                              len(str(m.get("content", "")))
                              for m in messages) // 3}
                on_event(ev)
            except Exception:  # noqa: BLE001 — SSE köprüsü asla ajanı düşürmez
                pass
        if ev["type"] == "llm":
            _activity("llm", f"Model düşünüyor: {_llm_label['name']} "
                             f"(tur {ev['round']}/{ev['max_rounds']})")
        elif ev["type"] == "retry":
            _activity("llm", f"Model hatası — {ev['attempt']}. deneme, "
                             f"{ev['delay']}sn sonra "
                             f"({str(ev.get('error'))[:60]})")
        elif ev["type"] == "continuation":
            _activity("llm", f"Yanıt kesildi — devam turu "
                             f"{ev['n']}/{ev['max']}")
        elif ev["type"] == "segment_continue":
            _activity("llm", f"Tur bütçesi doldu — görev otomatik "
                             f"devam ediyor (segment "
                             f"{ev['n']}/{ev['max']})")
        elif ev["type"] == "microcompact":
            _activity("llm", f"Bağlam temizlendi — "
                             f"{ev.get('cleared')} eski araç sonucu "
                             "sıkıştırıldı (içerik journal'da)")
        elif ev["type"] == "plan":
            _activity("llm", f"Plan hazır: {len(ev.get('steps') or [])} "
                             "adım — uygulanıyor")
        elif ev["type"] == "degenerate":
            _activity("llm", "Model tekrara düştü — yanıt kırpıldı")


    def _overflow_retry(agent: dict, retry_fn) -> dict:
        """Context taşmasında ajan mesajlarını sıkıştırıp bir kez dener.

        OpenCode'un recoverOverflow deseninin karşılığı: model
        'context too long' dönerse geçmişi yerinde sıkıştırır
        (compress_agent_messages) ve ajan döngüsünü yeniden koşturur.
        """
        if not agent.get("context_overflow"):
            return agent
        # STATE.md run hafızası — compact özetine taşınır
        # (Faz 1e re-injection: hedef/dosyalar/riskler kaybolmaz).
        _state_md = ""
        try:
            _sd = _run_state_dir()
            if _sd:
                from pathlib import Path as _P  # noqa: PLC0415
                _sf = _P(_sd) / "STATE.md"
                if _sf.exists():
                    _state_md = _sf.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        if not compress_agent_messages(messages, state_md=_state_md):
            return agent
        try:
            journal.append("system",
                           "Bağlam taşması: ajan mesajları sıkıştırılıp "
                           "yeniden başlatıldı")
        except Exception:
            pass
        _activity("llm", "Bağlam taşması — geçmiş sıkıştırılıyor, "
                         "ajan yeniden deneniyor")
        try:
            return retry_fn()
        finally:
            _activity_done("llm")

    def _run_state_dir() -> str:
        """Bu run'ın STATE.md dizini — data/runstate/<run_id>.
        run_agent her tur öncesi deterministik durum yazar
        (compact/resume hafızası)."""
        try:
            if _ar and _ar.get("id"):
                from marjio.core import agentruns as _arm  # noqa
                return str(_arm.DATA / "runstate"
                           / str(_ar["id"]))
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _dispatch_text(tc: dict) -> str:
        t = tc.get("tool", "araç")
        used_tools.append(t)
        if touched_files is not None and t in (
                "write_file", "edit_file", "multi_edit", "apply_patch") \
                and tc.get("path"):
            touched_files.add(str(tc["path"]))
        _activity("tool", f"Araç çalışıyor: {t}")
        # Checkpoint (v2.4.0 Faz 2): dosya-değiştiren araç çalışmadan
        # önce orijinal içerik snapshot'lanır; run_command'da git-dirty
        # kaydı tutulur. run_key = agentrun id → yoksa konuşma id.
        _ck_key = str((_ar or {}).get("id")
                      or getattr(body, "conversation_id", "") or "")
        _ck_root = _claim_fs_root(body)
        _ck_pre = t == "run_command"
        try:
            if _ck_key and _ck_root:
                if t in ("write_file", "edit_file", "multi_edit",
                         "apply_patch", "create_file") \
                        and tc.get("path"):
                    from marjio.core import checkpoints as _ck  # noqa
                    _ck.snapshot(_ck_key, tc["path"], t, _ck_root)
                elif _ck_pre:
                    from marjio.core import checkpoints as _ck  # noqa
                    _ck.shell_pre(_ck_key,
                                  str(tc.get("command")
                                      or tc.get("cmd") or ""),
                                  _ck_root)
        except Exception:  # noqa: BLE001 — checkpoint asla düşürmez
            pass
        try:
            res = _dispatch_intent(tc, body.project_id,
                                   user_text=body.message,
                                   on_preview=_agent_event)
            for s in res.get("sources") or []:
                if s.get("url") and all(
                        x.get("url") != s["url"] for x in collected_sources):
                    collected_sources.append(s)
            for a in res.get("artifacts") or []:
                key = (a.get("type"), a.get("job_id") or a.get("path"))
                if key not in {(x.get("type"),
                                x.get("job_id") or x.get("path"))
                               for x in agent_artifacts}:
                    agent_artifacts.append(a)
            out = res["reply"]
            # Araç çıktısını vektör indeksine al — "geçen sefer pytest'te
            # ne hata vardı" gibi sorgular araç sonuçlarını da bulur.
            # Anlamsız kısa çıktılar atlanır; arka plan, akışı bloklamaz.
            try:
                if len(str(out)) > 60:
                    from marjio.core import vectormem as _vm3  # noqa: PLC0415
                    import hashlib as _hl3  # noqa: PLC0415
                    _vm3.index_async(
                        "tool", f"{t}: {str(out)[:600]}",
                        project_id=body.project_id or "",
                        ref="tool:" + _hl3.md5(
                            (t + "|" + str(out)[:200]).encode(
                                "utf-8", "ignore")).hexdigest()[:12])
            except Exception:  # noqa: BLE001
                pass
            if _ck_pre and _ck_key and _ck_root:
                try:
                    from marjio.core import checkpoints as _ck  # noqa
                    _ck.shell_post(_ck_key, _ck_root)
                except Exception:  # noqa: BLE001
                    pass
            return out
        finally:
            _activity_done("tool")

    # 1) Etkin gguf modeli → llama.cpp (gerekirse ihtiyaç halinde yükle)
    t_load_ms = 0
    vision_note = ""
    # Harici litellm modeli ayarlıysa sohbet çağrılarını o üstlenir —
    # yerel model envanterden bağımsız çalışır (API ücreti sağlayıcıda).
    ext_model = str(settings.get("models", "external_chat_model", "")
                    or "").strip()
    ext_base = str(settings.get("models", "external_api_base", "")
                   or "").strip() or None
    # v2.4.0 Faz 5 — chat.work_model: yalnız eylem/kod turlarını
    # harici modele yönlendirir; sohbet yerel modelde kalır.
    # external_chat_model doluysa o her şeyi üstlenir (öncelik onda).
    work_model = str(settings.get("chat", "work_model", "")
                     or "").strip()
    _use_ext = ext_model
    if not _use_ext and work_model:
        _low = (body.message or "").lower()
        _work_hit = bool(re.search(
            r"\b(kod|code|python|javascript|typescript|hata|debug|bug|"
            r"sql|regex|fonksiyon|class|api|script|program|yazilim|"
            r"yazılım|refactor|mimari|architecture|optimize|"
            r"performans|test|dosya|klasör|düzelt|olustur|oluştur|"
            r"geliştir|yap|gorev|görev|proje|incele|araştır|"
            r"arastir|listele|göster|goster)\b", _low)) \
            or _is_action_request(body.message or "")
        if _work_hit:
            _use_ext = work_model
    agent = None
    reply = ""
    used = ""
    _review_call = None
    # Global run bütçesi — settings.chat.agent_max_calls /
    # agent_max_seconds (0 = kapalı). Tüm backend dalları aynı
    # tavanı paylaşır.
    _agent_budget = {
        "max_model_calls": int(settings.get(
            "chat", "agent_max_calls", 100) or 0),
        "max_seconds": float(settings.get(
            "chat", "agent_max_seconds", 1800) or 0),
    }

    def _judge_call(msgs):
        """DoD-jüri çağrısı — akışsız (reflection emsali). İkinci-model
        tercihi: chat.dod_judge_model ayarlıysa harici modelle yargılar
        (self-grading bias kırılır); işçi harici modelse yerel llama
        zaten farklı yargıç olur. Her basamak başarısızsa sonrakine
        düşer; hiçbiri yoksa '' (nudge üretilmez)."""
        jm = str(settings.get("chat", "dod_judge_model", "")
                 or "").strip()
        if jm:
            try:
                from marjio.core import extllm as _x  # noqa: PLC0415
                out = _x.complete(
                    jm, msgs,
                    api_base=str(settings.get(
                        "models", "external_api_base", "")
                        or "").strip() or None,
                    max_tokens=512, temperature=0.1, timeout=90)
                if out:
                    return out
            except Exception:  # noqa: BLE001 — yedek yola düş
                pass
        if _use_ext:
            # İşçi harici model → yerel llama farklı bir yargıçtır.
            try:
                r = llm.chat(msgs, max_tokens=384)
                return r.get("reply", "") if r.get("ok") else ""
            except Exception:  # noqa: BLE001
                return ""
        try:
            r = llm.chat(msgs, max_tokens=384)
            return r.get("reply", "") if r.get("ok") else ""
        except Exception:  # noqa: BLE001
            return ""

    if _use_ext:
        from marjio.core import extllm as _extllm  # noqa: PLC0415

        def _ext_call(msgs):
            _activity("llm", f"Harici model: {_use_ext}")
            try:
                txt = _extllm.complete(
                    _use_ext, msgs, api_base=ext_base,
                    max_tokens=4096, temperature=0.3)
                return {"text": txt or "(boş yanıt)"}
            except Exception as e:  # noqa: BLE001
                return {"error": str(e)[:200],
                        "text": f"Model hatası: {e}"}
            finally:
                _activity_done("llm")

        agent = _overflow_retry(
            run_agent(messages, _ext_call, _dispatch_text,
                      max_rounds=_rounds, on_event=_agent_event,
                      final_tools={"ask_user"}, should_stop=_should_stop,
                      judge_call=(_judge_call
                                  if settings.get("chat", "dod_judge",
                                                   True) else None),
                      fs_root=_claim_fs_root(body),
                      state_dir=_run_state_dir(), **_agent_budget),
            lambda: run_agent(messages, _ext_call, _dispatch_text,
                              max_rounds=_rounds, on_event=_agent_event,
                              final_tools={"ask_user"}, should_stop=_should_stop,
                              judge_call=(_judge_call
                                          if settings.get(
                                              "chat", "dod_judge",
                                              True) else None),
                              fs_root=_claim_fs_root(body),
                              state_dir=_run_state_dir(),
                              **_agent_budget))
        agent = _autonomous_rescue(agent, body)
        reply, used = agent["reply"], f"extllm:{_use_ext}"
        if agent.get("tool_calls"):
            used += f"+{agent['tool_calls']}arac"
        _review_call = lambda msgs: _extllm.complete(
            _use_ext, msgs, api_base=ext_base, max_tokens=1024,
            temperature=0.2) or ""
    # 2) Etkin gguf modeli → llama.cpp (gerekirse ihtiyaç halinde yükle)
    elif active is not None and active.backend == "gguf":
        extra = _vision_args(active.path)
        if img_paths and not extra:
            # Görsel eklendi ama aktif model mmproj'suz. Tüm turu
            # VL'e devretmek agent döngüsünü de VL'e bırakıyordu —
            # VL-8B tool-call'da zayıf (dosya ezme + markup sızıntısı
            # faciası). Bunun yerine VL'e tek seferlik pre-pass
            # yaptırılır; ajan döngüsü kod modelinde kalır.
            alt = next((r for r in models.all(enabled_only=True)
                        if r.backend == "gguf" and r.id != active.id
                        and _vision_args(r.path)), None)
            if alt is not None:
                _vtxt = _vision_prepass(alt, messages)
                if _vtxt:
                    vision_note = (
                        f"_Not: görsel '{alt.name}' ile analiz edildi; "
                        f"ajan '{active.name}' ile çalıştı._\n\n")
                    _inject_vision_text(messages, _vtxt, alt.name)
                else:
                    _inject_vision_text(
                        messages,
                        "(görsel analiz edilemedi — vision modeli "
                        "yüklenemedi veya yanıt üretemedi)", alt.name)
                    vision_note = (
                        f"_Not: '{alt.name}' görsel analizi üretilemedi; "
                        f"ajan '{active.name}' ile devam etti._\n\n")
            else:
                _ar_finish(False)
                return {"early": {"reply": f"'{active.name}' görsel desteklemiyor "
                                 "(mmproj dosyası yok) ve envanterde "
                                 "vision destekli başka model yok. "
                                 "Qwen3-VL veya Gemma-3 indirin/seçin.",
                        "backend": "llama.cpp",
                        "llm": False, "mode": (_REQ_MODE_CTX.get() or engine.mode).value}}
        fit_warn = _model_fit_warning(active)
        if fit_warn:
            _ar_finish(False)
            return {"early": {"reply": f"Model yüklenemedi: {fit_warn}",
                    "llm": False, "mode": (_REQ_MODE_CTX.get() or engine.mode).value,
                    "backend": "llama.cpp-hata"}}
        _llm_label["name"] = active.name

        # Native function calling: şemalar gönderilir; sunucu
        # desteklemiyorsa (payload hatası) oturum boyunca metin
        # protokolüne düşülür — TOOL_CONTRACT zaten sistemde.
        # Bayrak MODEL başına: eskalasyonda fallback'in native-tool
        # desteği birincilden bağımsız probe edilir (chat template
        # farkı olabilir); tek bayrak eskalasyonda yanlış devreyi
        # kapatıyordu.
        _native_default = bool(
            settings.get("models", "native_tools", True))
        _native_flags: dict[str, bool] = {}

        def _native_key() -> str:
            return str(getattr(active, "id", None) or active.name)

        def _llm_call(msgs, tools=None, max_tokens: int | None = None):
            _mt = max_tokens or 4096
            _activity("llm", f"Model düşünüyor: {active.name}")
            _t_call = time.perf_counter()
            _call_ok = False
            # Derin analiz modu — think-destekli modelde native
            # reasoning flag'i gönder (prompt taklidi değil; modelin
            # gerçekten anladığı kwarg). Desteklemeyen modelde {}.
            _tex = None
            try:
                from marjio.core import thinking as _th  # noqa
                # Sunucu probe'u — eski llama.cpp alanı yok sayar.
                _sup = _th.supported(llm.base_url, active)
                _deep = bool(settings.get(
                    "chat", "deep_analysis", False))
                if _sup is not False:
                    if _deep:
                        _tex = _th.payload_extras(
                            active,
                            effort=str(settings.get(
                                "chat", "thinking_effort", "")
                                or "") or None) or None
                    else:
                        # Template thinking'i varsayılan-açık
                        # modellerde (Qwen3.8) normal turlarda xhigh
                        # düşünme ~4dk sürer — kapat.
                        _tex = _th.disable_extras(active) or None
                if _sup is False and _deep:
                    journal.append(
                        "system", "Thinking probu",
                        data={"model": _native_key(),
                              "supported": False,
                              "note": "llama.cpp "
                              "chat_template_kwargs "
                              "desteklemiyor — derin "
                              "analiz prompt'la çalışır"})
            except Exception:  # noqa: BLE001
                _tex = None
            try:
                use_tools = (tools if _native_flags.get(
                    _native_key(), _native_default) else None)
                if on_delta is not None:
                    parts = []
                    buf = ""
                    finish = ""
                    tcs_raw: list = []
                    usage_raw: dict | None = None
                    _degen = False
                    _next_chk = 3000
                    for ch in llm.chat_stream(msgs, tools=use_tools,
                                              max_tokens=_mt,
                                              extra_payload=_tex):
                        if ch.startswith("\x00THINK\x00"):
                            _llm_meta["reasoning"] += ch[8:]
                            continue
                        if ch.startswith("\x00FINISH\x00"):
                            finish = ch[9:]
                            continue
                        if ch.startswith("\x00USAGE\x00"):
                            try:
                                usage_raw = json.loads(ch[8:])
                            except Exception:
                                usage_raw = None
                            continue
                        if ch.startswith("\x00TOOLS\x00"):
                            try:
                                tcs_raw = json.loads(ch[8:])
                            except Exception:
                                tcs_raw = []
                            continue
                        parts.append(ch)
                        buf += ch
                        on_delta(ch)
                        # Dejenerasyon bekçisi — kuyruk 3+ özdeş
                        # paragraf bloğundan oluşuyorsa akışı erken
                        # kes (model token limitine dek tekrar
                        # üretebilir; ~100sn boşa giderdi).
                        if len(buf) >= _next_chk:
                            _next_chk += 1500
                            if _stream_degenerate(buf):
                                _degen = True
                                break
                    _call_ok = True
                    text = "".join(parts)
                    if _degen:
                        text, _ = _collapse_repeats(text)
                        text += ("\n\n_⚠ Model tekrara düştü — "
                                 "akış erken durduruldu._")
                        finish = finish or "stop"
                    return {"text": text,
                            "finish_reason": finish or None,
                            "tool_calls": tcs_raw,
                            "usage": usage_raw or {}}
                r = llm.chat(msgs, tools=use_tools,
                             max_tokens=_mt, extra_payload=_tex)
                _llm_meta["reasoning"] = r.get("reasoning", "")
                _call_ok = bool(r["ok"])
                if r["ok"]:
                    return {"text": r["reply"],
                            "finish_reason": r.get("finish_reason"),
                            "tool_calls": r.get("tool_calls") or [],
                            "usage": r.get("usage") or {}}
                err = str(r.get("error") or "bilinmeyen hata")
                if use_tools and _native_unsupported(err):
                    _native_flags[_native_key()] = False
                    # run_agent sistem promptunu kısa native
                    # sözleşmeye çevirmişti — metin protokolüne
                    # düşüldüğünde tam sözleşmeyi geri yükle.
                    restore_full_contract(msgs)
                    journal.append(
                        "model",
                        "Native tools desteklenmiyor — metin "
                        "protokolüne düşüldü",
                        data={"model": _native_key()})
                    return _llm_call(msgs)   # tools'suz tek seferlik
                return {"error": err,
                        "text": f"Model hatası: {err}"}
            finally:
                _activity_done("llm")
                try:
                    from marjio.core.routing import routing as _rt
                    _rt.set_health(getattr(active, "id", None)
                                   or active.name, _call_ok,
                                   (time.perf_counter() - _t_call) * 1000)
                except Exception:
                    pass

        _plan_done = [False]

        def _run_gguf(model_rec):
            """Bir GGUF modelini yükle + ajan döngüsünü çalıştır."""
            nonlocal active
            active = model_rec
            _llm_label["name"] = model_rec.name
            _activity("model", f"Model yükleniyor: {model_rec.name} "
                               "(birkaç dakika sürebilir)")
            t_ens = time.perf_counter()
            _la = _load_args(model_rec.path,
                             ctx_override=getattr(model_rec, "ctx_size", 0)
                             or None)
            try:
                ens = llm.ensure_model(
                    model_rec.path,
                    n_gpu_layers=_la["n_gpu_layers"],
                    ctx_size=_la["ctx_size"],
                    extra_args=_la["extra_args"])
            finally:
                _activity_done("model")
            load_ms = int((time.perf_counter() - t_ens) * 1000)
            if not ens.get("ok"):
                return {"reply": f"Model yüklenemedi: {ens.get('error')}",
                        "final": False, "tool_calls": 0,
                        "load_ms": load_ms, "load_failed": True}
            journal.append("model",
                           f"Model yüklendi (on-demand): {model_rec.name}",
                           data={"model_id": model_rec.id, "ensure": ens})
            # Native-tools probu — disk-cache'li tek seferlik
            # ping; destek yoksa ilk ajan turu boşa gitmez
            # (metin protokolüyle direkt başlar). Probe None dönerse
            # lazy yol devreye girer.
            _pkey = _native_key()
            if _native_default and _pkey not in _native_flags:
                _probed = _native_probe(model_rec)
                # None (belirsiz) → varsayılanı yaz: bu oturumda
                # tekrar probe edilmez, lazy yol zaten devrede.
                _native_flags[_pkey] = (
                    _probed if _probed is not None else _native_default)
            # Faz 2 — plan-first: çok adımlı iş isteklerinde ajana
            # başlamadan önce tek bir plan turu atılır; çıkan plan
            # bağlama not olarak eklenir (adım-adım + doğrulama
            # talimatıyla). Plan üretilemezse normal akış sürer.
            # _plan_done: eskalasyon/overflow retry'da tekrar plan
            # atılmaz.
            if (not _plan_done[0]
                    and settings.get("chat", "plan_first", True)
                    and _plan_first_needed(body.message)):
                _plan_done[0] = True
                try:
                    pres = _llm_call([
                        {"role": "system", "content":
                         "Sen bir planlayıcısın. Kullanıcının isteğini "
                         "3-6 somut, sıralı adıma böl. Her satıra '1) ...' "
                         "formatında yaz; numaralı liste dışında hiçbir "
                         "şey yazma. Araç kullanma, sadece planı ver."},
                        {"role": "user", "content": body.message}],
                        max_tokens=768)
                    ptext = (pres.get("text") or "").strip()
                    steps = [l.strip() for l in ptext.splitlines()
                             if re.match(r"^\s*\d+\s*[.)]", l)]
                    if (len(steps) >= 2
                            and not ptext.startswith("Model hatası")):
                        messages.append({"role": "user", "content":
                            "[SİSTEM-PLAN] İstek için önceden "
                            "çıkarılmış plan — adımları sırayla uygula; "
                            "her adımın sonucunu araç çıktısıyla "
                            "DOĞRULA, doğrulamadan 'yaptım' deme:\n"
                            + "\n".join(steps)})
                        if _agent_event:
                            _agent_event({"type": "plan",
                                          "steps": steps})
                        journal.append(
                            "system", f"Plan-first: {len(steps)} adım",
                            data={"preview": ptext[:300]})
                except Exception:
                    pass   # plan üretilemezse normal akış
            with llm.hold():   # ajan döngüsü boyunca idle-unload kapalı
                ag = run_agent(messages, _llm_call, _dispatch_text,
                               max_rounds=_rounds, on_event=_agent_event,
                               final_tools={"ask_user"},
                               tool_schemas=(
                                   _agent_tool_schemas(body.message)
                                   if _native_flags.get(
                                       _pkey, _native_default)
                                   else None),
                               should_stop=_should_stop,
                               judge_call=(_judge_call
                                           if settings.get(
                                               "chat", "dod_judge",
                                               True) else None),
                               fs_root=_claim_fs_root(body),
                               ctx_tokens=int(_la.get("ctx_size") or 0),
                               state_dir=_run_state_dir(),
                               **_agent_budget)
            ag["load_ms"] = load_ms
            return ag

        t_agent0 = time.perf_counter()
        agent = _overflow_retry(
            _run_gguf(active), lambda: _run_gguf(active))
        t_load_ms = agent.get("load_ms", 0)
        # Faz 4 — öğrenen routing: transport sağlığı _llm_call'da
        # zaten yazılıyor; burada GÖREV sonucu da sağlık kaydına
        # girer — hangi model hangi işte tamamlayabildiği routing
        # skoruna yansır.
        try:
            from marjio.core.routing import routing as _rt_task
            _task_ok = bool(agent.get("final")) and not str(
                agent.get("reply", "")).startswith("Model hatası")
            _rt_task.set_health(
                getattr(active, "id", None) or active.name,
                _task_ok,
                int((time.perf_counter() - t_agent0) * 1000))
        except Exception:
            pass
        escalated = None

        # Otomatik eskalasyon: hızlı model tur limitini doldurduysa,
        # hata verdiyse veya boş kaldıysa derin profile bir kez düş.
        _esc_warranted = (
            settings.get("models", "auto_escalate", True)
            and not agent.get("load_failed")
            and not agent.get("context_overflow")
            and not agent.get("stopped")
            and (not agent.get("final", True)
                 or str(agent.get("reply", "")).startswith(
                     "Model hatası")
                 or len(str(agent.get("reply", "")).strip()) < 3))
        # İlerleme çok ilerlediyse ikinci tam run maliyeti ikiye
        # katlar — 25+ araçlık işte dürüst kısmi sonuç daha ucuz
        # ('devam et' resume doğal yol). stopped'da eskalasyon
        # kullanıcı iptalini ezerdi — artık hariç.
        _esc_heavy = int(agent.get("tool_calls") or 0) >= 25
        if _esc_warranted and _esc_heavy:
            journal.append(
                "model",
                "Oto-eskalasyon atlandı — ana ajan çok ilerledi",
                data={"tool_calls": agent.get("tool_calls"),
                      "segments": agent.get("segments"),
                      "limit_reached": bool(
                          agent.get("limit_reached"))})
        if _esc_warranted and not _esc_heavy:
            esc_to = _escalation_target(active)
            if esc_to is not None:
                journal.append(
                    "model",
                    f"Oto-eskalasyon: {active.name} → {esc_to.name}",
                    data={"reason": "hizli model basarisiz"})
                # Devamlılık notu — agent2 aynı messages'ı alır ama
                # agent1'in araç işi özetlenmezse fallback ya baştan
                # yapar ya da yazılan dosyayı 'yok' sanar. İlerleme
                # bağlama kullanıcı-sırasında not olarak eklenir.
                _prev_tools = ", ".join(
                    str(t) for t in (agent.get("tools") or [])[:10])
                _prev_reply = str(agent.get("reply") or "")[:400]
                messages.append({"role": "user", "content":
                    "[SİSTEM: Önceki model ("
                    f"{active.name}) bu istekte şu araçları çalıştırdı: "
                    f"{_prev_tools or '(araç yok)'}. Son yanıtı: "
                    f"{_prev_reply}. YAPILAN İŞİ BAŞTAN TEKRARLAMA — "
                    "kalan adımlarla devam et; iş gerçekten bittiyse "
                    "kısa özet ver."})
                agent2 = _overflow_retry(
                    _run_gguf(esc_to), lambda: _run_gguf(esc_to))
                t_load_ms += agent2.get("load_ms", 0)
                ok2 = (agent2.get("final", True)
                       and not str(agent2.get("reply", "")).startswith(
                           "Model hatası")
                       and len(str(agent2.get("reply", "")).strip()) >= 3)
                if ok2 or not agent.get("final", True):
                    agent, active, escalated = agent2, esc_to, esc_to.name
                    agent["reply"] = (f"_⤴ {esc_to.name} ile yeniden "
                                      f"denendi._\n\n"
                                      + agent["reply"])
        # Otonom kurtarma — eylem isteği teslim edilemediyse
        # (sıfır araç / kanıtsız iddia / boş final) smolagents
        # motoruna devredilir; tüm tetikleyiciler helper'da.
        agent = _autonomous_rescue(agent, body)
        # Faz 3 — reflection: çok araçlı başarılı iş bitince tek
        # seferlik öz-değerlendirme. Ayar üç durumlu: kullanıcı
        # chat.reflection'ı açıkça yazmadıysa Usta+ seviyede varsayılan
        # açık (stored() ayırt eder); yazdıysa kayıtlı değer geçerli.
        # llm.chat kullanılır — _llm_call stream yolunda metni
        # kullanıcıya sızdırırdı. Sonuç journal'a + agent meta'sına düşer.
        _chat_stored = settings.stored("chat") or {}
        if "reflection" in _chat_stored:
            _refl_on = bool(_chat_stored["reflection"])
        else:
            from marjio.core import character as _ch  # noqa: PLC0415
            _refl_on = int(_ch.level_info().get("level_idx") or 0) >= 2
        if (_refl_on
                and int(agent.get("tool_calls") or 0) >= 2
                and agent.get("final", True)
                and not str(agent.get("reply", "")).startswith(
                    "Model hatası")):
            try:
                rr = llm.chat([
                    {"role": "system", "content":
                     "Sen bir yansıtma (reflection) modülüsün. Az önce "
                     "tamamlanan işi 2-3 cümlede değerlendir: ne yapıldı, "
                     "doğrulandı mı, ne öğrenildi ya da eksik kaldı? "
                     "Sadece değerlendirme yaz, yeni iş yapma."},
                    {"role": "user", "content":
                     f"İstek: {body.message[:400]}\n"
                     f"Kullanılan araçlar: "
                     f"{', '.join(agent.get('tools') or [])}\n"
                     f"Sonuç özeti: "
                     f"{(agent.get('reply') or '')[:800]}"}],
                    max_tokens=768)
                refl = (rr.get("reply") or "").strip() if rr.get("ok") \
                    else ""
                if refl and not refl.startswith("Model hatası"):
                    agent["reflection"] = refl[:600]
                    journal.append(
                        "system", "Ajan yansıması",
                        data={"reflection": refl[:300],
                              "tools": agent.get("tools")})
            except Exception:
                pass
        # DoD telemetrisi — nudge/jüri kararları journal'a düşer;
        # tools/eval_stall.py ve ajan-run oran analizi buradan beslenir
        _dod = agent.get("dod") or {}
        if any(_dod.get(k) for k in
               ("ack_nudge", "count_nudge", "items_nudge",
                "judge_fired")):
            journal.append(
                "system", "DoD denetimi",
                data={k: v for k, v in _dod.items()
                      if v not in (False, None, 0, "")})
        # Teşhis: eylem isteğinde sıfır-araç + zayıf final — modelin
        # neden teslim etmediğini görünür kıl (finish_reason,
        # parse-edilemeyen blok, boşluk). Gelecekteki 'boş yanıt'
        # vakalarının kök nedenini ayırt eder.
        try:
            from marjio.core import stall_detect as _sd
            _weak = (not agent.get("tools")
                     and (not str(agent.get("reply") or "").strip()
                          or _sd.is_action_request(
                              str(body.message or ""))))
            if _weak:
                journal.append(
                    "system", "Sıfır-araç teşhisi",
                    data={"finish_reason": agent.get("finish_reason"),
                          "unparsed_blocks":
                              agent.get("unparsed_tool_blocks"),
                          "reply_len": len(str(agent.get("reply") or "")),
                          "native": _native_flags.get(
                              _native_key(), _native_default)})
        except Exception:
            pass
        reply, used = agent["reply"], f"llama.cpp:{active.name}"
        if agent.get("tool_calls"):
            used += f"+{agent['tool_calls']}arac"
        if escalated:
            used += f" ⤴esk:{escalated}"
        # Protokol görünürlüğü — native tools bu modelde kapalıysa
        # (sunucu reddetti) etiket metin protokolünü gösterir.
        if not _native_flags.get(_native_key(), _native_default):
            used += " [metin protokolü]"
        # ikinci göz için akışsız çağrı (stream'u tekrar tetikleme)
        _review_call = lambda msgs: (
            lambda r: r["reply"] if r.get("ok")
            else f"Model hatası: {r.get('error')}")(
                llm.chat(msgs, max_tokens=1024))
    # 3) Etkin ollama modeli (eski backend — geriye dönük uyumluluk)
    elif active is not None and active.backend == "ollama":
        if not ost["reachable"]:
            started = ollama.ensure_running()
            if not started.get("ok"):
                _ar_finish(False)
                return {"early": {"reply": f"Ollama başlatılamadı: {started.get('error')}",
                        "llm": False, "mode": (_REQ_MODE_CTX.get() or engine.mode).value}}
        model_name = body.model or _ollama_model_name(active)
        _llm_label["name"] = model_name

        def _ollama_call(msgs):
            r = ollama.chat(model_name, msgs)
            if "error" in r:
                return {"error": str(r["error"]),
                        "text": f"Model hatası: {r['error']}"}
            return {"text": r.get("message", {}).get(
                "content", "(boş yanıt)")}

        agent = _overflow_retry(
            run_agent(messages, _ollama_call, _dispatch_text,
                      max_rounds=_rounds, on_event=_agent_event,
                      final_tools={"ask_user"}, should_stop=_should_stop,
                      fs_root=_claim_fs_root(body),
                      state_dir=_run_state_dir(), **_agent_budget),
            lambda: run_agent(messages, _ollama_call, _dispatch_text,
                              max_rounds=_rounds, on_event=_agent_event,
                              final_tools={"ask_user"}, should_stop=_should_stop,
                              fs_root=_claim_fs_root(body),
                              state_dir=_run_state_dir(),
                              **_agent_budget))
        agent = _autonomous_rescue(agent, body)
        reply, used = agent["reply"], f"ollama:{model_name}"
        if agent.get("tool_calls"):
            used += f"+{agent['tool_calls']}arac"
        _review_call = lambda msgs: ollama.chat(
            model_name, msgs).get("message", {}).get("content", "")
    # 4) Zaten çalışan harici llama-server varsa onu kullan
    elif st["reachable"]:
        _native_on2 = [bool(settings.get("models", "native_tools", True))]

        def _llm_call(msgs, tools=None):
            r = llm.chat(msgs,
                         tools=tools if _native_on2[0] else None)
            if r["ok"]:
                return {"text": r["reply"],
                        "finish_reason": r.get("finish_reason"),
                        "tool_calls": r.get("tool_calls") or [],
                        "usage": r.get("usage") or {}}
            err = str(r.get("error") or "bilinmeyen hata")
            if tools and _native_on2[0] and _native_unsupported(err):
                _native_on2[0] = False
                restore_full_contract(msgs)
                journal.append(
                    "model",
                    "Native tools desteklenmiyor — metin "
                    "protokolüne düşüldü")
                return _llm_call(msgs)
            return {"error": err,
                    "text": f"Model hatası: {err}"}
        with llm.hold():   # ajan döngüsü boyunca idle-unload kapalı
            agent = _overflow_retry(
                run_agent(messages, _llm_call, _dispatch_text,
                          max_rounds=_rounds, on_event=_agent_event,
                          final_tools={"ask_user"},
                          tool_schemas=(
                              _agent_tool_schemas(body.message)
                              if _native_on2[0] else None),
                          should_stop=_should_stop,
                          fs_root=_claim_fs_root(body),
                          ctx_tokens=int(settings.get(
                              "models", "ctx_size", 8192) or 0),
                          state_dir=_run_state_dir(), **_agent_budget),
                lambda: run_agent(messages, _llm_call, _dispatch_text,
                                  max_rounds=_rounds, on_event=_agent_event,
                                  final_tools={"ask_user"},
                                  tool_schemas=(
                                      _agent_tool_schemas(body.message)
                                      if _native_on2[0] else None),
                                  should_stop=_should_stop,
                                  fs_root=_claim_fs_root(body),
                                  ctx_tokens=int(settings.get(
                                      "models", "ctx_size", 8192) or 0),
                                  state_dir=_run_state_dir(),
                                  **_agent_budget))
        agent = _autonomous_rescue(agent, body)
        reply, used = agent["reply"], "llama.cpp"
        if agent.get("tool_calls"):
            used += f"+{agent['tool_calls']}arac"
        _review_call = lambda msgs: (
            lambda r: r["reply"] if r.get("ok")
            else f"Model hatası: {r.get('error')}")(
                llm.chat(msgs, max_tokens=1024))
    else:
        reply = _rule_reply(body.message, project_ctx)
        used = "kural"
        _review_call = None

    return {"agent": agent, "reply": reply, "used": used,
            "review_call": _review_call, "active": active,
            "t_load_ms": t_load_ms, "vision_note": vision_note}
