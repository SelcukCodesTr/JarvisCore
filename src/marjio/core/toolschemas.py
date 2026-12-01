"""Native function-calling şemaları — llama.cpp /v1/chat/completions
`tools` parametresi için OpenAI-format tanımlar.

Faz 1 (2026 ajan standardı): metin ```tool``` protokolünün yanında
ikinci kanal. run_agent `tool_schemas` verilince model_call'a şemalar
geçer; model `tool_calls` döndürürse parse_model_tool_calls yerine
native_to_tc() ile aynı düz tc dict'ine çevrilir — dispatch yolu
(değişmez) tek noktada kalır.

Kapsam: _TOOL_MAP çekirdek araçları + _dispatch_intent'in isimle
yönettiği yüksek-değerli pseudo-araçlar. Medya/custom/MCP araçları
şimdilik metin protokolünde kalır (TOOL_CONTRACT sistem prompt'ta
durduğu için fallback kanalı her zaman açık).
"""
from __future__ import annotations

import json
from typing import Any


def _fn(name: str, description: str,
        properties: dict[str, Any] | None = None,
        required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "function",
            "function": {"name": name, "description": description,
                         "parameters": {
                             "type": "object",
                             "properties": properties or {},
                             "required": required or []}}}


def _s(desc: str, **kw) -> dict[str, Any]:
    d = {"type": "string", "description": desc}
    d.update(kw)
    return d


def _i(desc: str, **kw) -> dict[str, Any]:
    d = {"type": "integer", "description": desc}
    d.update(kw)
    return d


def _b(desc: str) -> dict[str, Any]:
    return {"type": "boolean", "description": desc}


_APPROVED = _b("Kullanıcı onayı — genelde boş bırak, politika "
               "motoru zaten sorar")


NATIVE_TOOLS: list[dict[str, Any]] = [
    _fn("read_file", "Dosya içeriğini oku",
        {"path": _s("Dosya yolu (mutlak veya proje görece)"),
         "refresh": _b("true → önbelleği atlayıp tam içeriği yeniden oku "
                       "(içerik değişmediyse stub dönebilir)")},
        ["path"]),
    _fn("list_dir", "Klasör içeriğini listele",
        {"path": _s("Klasör yolu", default=".")}),
    _fn("write_file", "Dosya yaz/üzerine yaz (onay gerektirebilir)",
        {"path": _s("Hedef dosya yolu"),
         "content": _s("Dosya içeriği")},
        ["path", "content"]),
    _fn("edit_file", "Dosyada eski metni yenisiyle değiştir",
        {"path": _s("Dosya yolu"),
         "old": _s("Değiştirilecek mevcut metin (birebir)"),
         "new": _s("Yeni metin"),
         "replace_all": _b("Tüm eşleşmeleri değiştir")},
        ["path", "old", "new"]),
    _fn("multi_edit", "Tek dosyada birden çok değişiklik uygula",
        {"path": _s("Dosya yolu"),
         "edits": {"type": "array",
                   "description": "[{old,new,replace_all}] değişiklik "
                                  "listesi",
                   "items": {"type": "object"}}},
        ["path", "edits"]),
    _fn("run_command", "Kabuk komutu çalıştır (onay gerektirebilir). "
                       "Zaman aşımında arka plan işine döner, job_id "
                       "döner — sonucu job_status ile sorgula.",
        {"command": _s("Çalıştırılacak komut"),
         "cwd": _s("Çalışma klasörü (opsiyonel)"),
         "timeout": _i("Saniye cinsinden zaman aşımı", default=60),
         "refresh": _b("true → aynı komutun önbellek kaydını atlayıp "
                       "yeniden çalıştır")},
        ["command"]),
    _fn("python_exec", "Kısa Python kodu çalıştır",
        {"code": _s("Python kodu")}, ["code"]),
    _fn("search_files", "Dosya adı/pattern ile ara",
        {"path": _s("Aranacak kök", default="."),
         "pattern": _s("Dosya adı deseni", default="*")}),
    _fn("grep_code", "Dosya içeriklerinde regex ara",
        {"path": _s("Kök klasör", default="."),
         "pattern": _s("Regex deseni"),
         "file_glob": _s("Dosya filtresi", default="*")},
        ["path", "pattern"]),
    _fn("fetch_url", "Web sayfası/metin kaynağı oku (http/https)",
        {"url": _s("Adres"),
         "timeout": _i("Saniye", default=30)},
        ["url"]),
    _fn("browser_observe", "JS'li sayfayı headless render edip metin "
                           "ve element döndür",
        {"url": _s("Adres"),
         "timeout": _i("Saniye", default=60),
         "shot": _b("true → PNG ekran görüntüsü "
                    "data/browser_shots/'a kaydedilir")},
        ["url"]),
    _fn("browser_act", "Headless tarayıcıda TEK eylem — önce "
                       "browser_observe ile elementleri gör. "
                       "click/type/submit her zaman onay ister",
        {"url": _s("Sayfa adresi"),
         "action": _s("click|type|submit|scroll"),
         "selector": _s("CSS seçici (click/type/submit)"),
         "text": _s("Görünen metin — selector yoksa click/submit'de "
                    "kullanılır"),
         "value": _s("Yazılacak metin (type)"),
         "direction": _s("scroll yönü: down|up|left|right"),
         "amount": _i("scroll pikseli", default=600),
         "session": _s("Oturum adı — cookie'ler bu adla saklanır; "
                       "login gibi çok-adımlı akışlarda aynı adı "
                       "tekrar kullan"),
         "shot": _b("true → PNG ekran görüntüsü "
                    "data/browser_shots/'a kaydedilir"),
         "timeout": _i("Saniye", default=60)},
        ["url", "action"]),
    _fn("web_search", "DuckDuckGo ile web araması yap",
        {"query": _s("Arama metni")}, ["query"]),
    _fn("gmail", "Bağlı Google hesabı üzerinden Gmail: mail listesi/"
                "arama/okuma/gönderme",
        {"action": _s("list|read|search|send"),
         "to": _s("Alıcı adresi (send)"),
         "subject": _s("Konu (send)"),
         "body": _s("İçerik (send)"),
         "message_id": _s("Okunacak mesaj id (read)"),
         "query": _s("Gmail arama sözdizimi — is:unread, from:, "
                     "subject:, newer_than:7d (list/search)")},
        ["action"]),
    _fn("git", "Git deposunda salt-okunur komut (status|diff|log|show|"
               "branch)",
        {"path": _s("Repo yolu", default="."),
         "sub": _s("Alt komut", default="status"),
         "extra": _s("Ek argümanlar")}),
    _fn("apply_patch", "Unified diff ile birden çok dosyada değişiklik",
        {"patch": _s("Unified diff metni")}, ["patch"]),
    _fn("create_dir", "Klasör oluştur (iç içe destekler)",
        {"path": _s("Oluşturulacak klasör yolu")}, ["path"]),
    _fn("delete_path", "Dosya/klasörü kalıcı sil — YÜKSEK RİSKLİ, "
                       "yalnız kullanıcı açıkça sildiyse",
        {"path": _s("Silinecek yol")}, ["path"]),
    _fn("memory_search", "Geçmiş sohbet/proje hafızasında ara "
                         "('daha önce', 'geçen sefer' sorularında)",
        {"query": _s("Arama metni"),
         "semantic": _b("Anlamsal benzerlik modu")},
        ["query"]),
    _fn("forget_memory", "Hafızadan kayıt sil ('unut', 'kaldır' "
                         "dendiğinde)",
        {"query": _s("Silinecek kayıt metni veya id")},
        ["query"]),
    _fn("knowledge_ingest", "Bilgi bankasına belge ekle — dosya yolu "
                           "(txt/md/code/pdf/docx veya klasör), URL "
                           "veya serbest metin; sonra knowledge_search "
                           "ile bulunur",
        {"source": _s("Dosya/klasör yolu, http(s) URL veya metin"),
         "title": _s("Belge başlığı (opsiyonel)")},
        ["source"]),
    _fn("knowledge_search", "Yalnızca bilgi bankası belgelerinde "
                           "anlamsal ara ('kaydettiğim belgede ne "
                           "vardı' sorularında)",
        {"query": _s("Arama metni"),
         "k": _i("Sonuç sayısı", default=8)},
        ["query"]),
    _fn("job_status", "Arka plan işlerinin durumu "
                      "(job_id yoksa son 20 iş)",
        {"job_id": _s("İş kimliği (opsiyonel)")}),
    _fn("quarantine_file", "Şüpheli/üçüncü taraf dosyayı güvenlik "
                           "taramasına gönder",
        {"path": _s("Taranacak dosya")}, ["path"]),
    _fn("forge_tool", "Yeni özel araç üret (kayıt karantinaya "
                      "düşer, onay gerekir)",
        {"arguments": {"type": "object",
                       "description": "{name, code, description} "
                                      "araç tanımı",
                       "properties": {
                           "name": _s("Araç adı"),
                           "code": _s("Python kodu"),
                           "description": _s("Ne işe yarar")}}},
        ["arguments"]),
    _fn("artifact_create", "Sohbette kalıcı ESER oluştur — uzun "
                           "belge/rapor/taslak/dashboard konuşma "
                           "yanında yaşar, sonra düzenlenebilir. "
                           "'bunu belge/eser olarak kaydet' isteklerinde",
        {"title": _s("Eser başlığı"),
         "kind": _s("markdown|html|code|text (varsayılan markdown)"),
         "content": _s("Eserin tam içeriği")},
        ["title", "content"]),
    _fn("artifact_update", "Var olan eseri güncelle — content "
                           "yazılırsa yeni sürüm açılır",
        {"artifact_id": _s("Eser kimliği (artifact_list'ten)"),
         "content": _s("Yeni içerik (opsiyonel)"),
         "title": _s("Yeni başlık (opsiyonel)")},
        ["artifact_id"]),
    _fn("artifact_list", "Kayıtlı eserleri listele (id+başlık+tür)",
        {"conversation_id": _s("Bu sohbete ait olanlar (opsiyonel)")}),
    _fn("artifact_get", "Eserin içeriğini getir (düzenleme/okuma için)",
        {"artifact_id": _s("Eser kimliği")}, ["artifact_id"]),
    # --- _dispatch_intent'in isimle yönettiği pseudo-araçlar ---
    _fn("ask_user", "Belirsizliği tek netleştirici soruyla kullanıcıya "
                    "sor — turu sonlandırır, cevap sonraki mesajda gelir",
        {"question": _s("Kullanıcıya sorulacak netleştirici soru")},
        ["question"]),
    _fn("schedule_reminder", "Zamanlanmış hatırlatma/otomasyon kur "
                             "(onay ister)",
        {"text": _s("Hatırlatma metni"),
         "type": _s("daily|weekly|yearly|once|special|briefing|"
                    "agent|gorev"),
         "time": _s("HH:MM"),
         "days": {"type": "array", "items": {"type": "integer"},
                  "description": "Hafta günleri 0=Pzt..6=Paz"},
         "date": _s("YYYY-MM-DD (type=once)"),
         "special": _s("Özel gün adı"),
         "action": _s("video|agent"),
         "prompt": _s("Aksiyon detayı")}),
    _fn("datetime_info", "Şu anki tarih/saat bilgisini ver"),
    _fn("system_status", "Sistem/GPU/bellek durumu raporu"),
    _fn("jobs_status", "Kuyruktaki/süren arka plan işlerini listele"),
    _fn("project_status", "Aktif projenin görev/durum özeti"),
    _fn("create_project", "Yeni proje oluştur",
        {"name": _s("Proje adı"),
         "root_path": _s("Kök klasör"),
         "description": _s("Açıklama")},
        ["name", "root_path"]),
    _fn("add_task", "Aktif projeye görev ekle",
        {"title": _s("Görev başlığı")}, ["title"]),
]


def openai_tools() -> list[dict[str, Any]]:
    """llama.cpp payload'ına konacak tools dizisi (deepcopy)."""
    return json.loads(json.dumps(NATIVE_TOOLS))


def _parse_arguments(raw: Any) -> dict[str, Any]:
    """tool_calls.arguments (JSON string veya dict) → dict."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            v = json.loads(raw)
            return v if isinstance(v, dict) else {}
        except json.JSONDecodeError:
            # Kesik JSON toleransı — sondaki } onarımı
            for cand in (raw.rstrip().rstrip(","),
                         raw.rstrip().rstrip(",") + "}"):
                try:
                    v = json.loads(cand)
                    if isinstance(v, dict):
                        return v
                except json.JSONDecodeError:
                    continue
    return {}


def norm_native_call(call: dict[str, Any]) -> dict[str, Any]:
    """Native tool_call → {"id","name","arguments"} (OpenAI ham biçimi
    veya önceden normalize edilmiş — ikisini de kabul eder)."""
    if not isinstance(call, dict):
        return {"id": "", "name": "", "arguments": ""}
    fn = call.get("function")
    if isinstance(fn, dict):
        return {"id": str(call.get("id") or ""),
                "name": str(fn.get("name") or ""),
                "arguments": fn.get("arguments") or ""}
    return {"id": str(call.get("id") or ""),
            "name": str(call.get("name") or ""),
            "arguments": call.get("arguments") or ""}


def native_to_tc(call: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize edilmiş native tool_call → düz tc dict.

    Dönüş: {"tool": <ad>, **args} — _dispatch_intent'in beklediği
    düz formatla birebir aynı. 'arguments' anahtarı taşıyan çağrılar
    (forge_tool, mcp:*) dokunulmadan geçer.
    """
    nc = norm_native_call(call)
    name = nc["name"].strip()
    if not name:
        return None
    tc = {"tool": name}
    tc.update(_parse_arguments(nc["arguments"]))
    tc["tool"] = name          # args içindeki 'tool' anahtarı ezmesin
    return tc
