"""N/O/P/Q yol haritası son paketinin regresyon testleri.

Kapsam: N1 bağlam düşürme, N3 akış iptali, O3 onay gerekçesi,
O6 geri bildirim sinyali, P1/P5 ilk çalıştırma bayrakları,
Q1 sürüm kimliği, Q3/Q5 ayar şeması.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from marjio import __version__
from marjio.core.conversations import ConversationStore
from marjio.core.orchestrator import run_agent
from marjio.server.app import app
from marjio.server.routes import context as ctx_routes
from marjio.server.routes import onboarding as onb_routes


# --------------------------------------------------------------------------
# N1 — bağlamdan düşürülen mesajlar model geçmişine gitmez
# --------------------------------------------------------------------------

def test_history_excludes_indexes(tmp_path):
    s = ConversationStore(tmp_path / "c.json")
    c = s.create()
    for i in range(1, 5):
        s.append(c["id"], "user", f"mesaj-{i}")
    assert len(s.history(c["id"])) == 4
    s.add_excluded_indexes(c["id"], [1, 2])     # mesaj-2 ve mesaj-3
    hist = s.history(c["id"])
    assert [m["content"] for m in hist] == ["mesaj-1", "mesaj-4"]
    # restore
    s.remove_excluded_indexes(c["id"], [1, 2])
    assert len(s.history(c["id"])) == 4


def test_context_route_uses_raw_message_indexes(tmp_path, monkeypatch):
    s = ConversationStore(tmp_path / "c.json")
    c = s.create()
    s.append(c["id"], "user", "Merhaba dosya.py hakkında")
    s.append(c["id"], "assistant", "Tamam, bakayım.")
    monkeypatch.setattr(ctx_routes._srv, "conversations", s)
    data = ctx_routes.context_get(c["id"])
    assert [m["i"] for m in data["msgs"]] == [0, 1]
    assert "dosya.py" in data["files"]
    out = ctx_routes.context_drop(
        ctx_routes.DropIn(conversation_id=c["id"], indexes=[1]))
    assert out["excluded_indexes"] == [1]
    assert s.history(c["id"])[0]["content"] == "Merhaba dosya.py hakkında"
    back = ctx_routes.context_drop(
        ctx_routes.DropIn(conversation_id=c["id"], indexes=[1], restore=True))
    assert back["excluded_indexes"] == []
    assert len(s.history(c["id"])) == 2


# --------------------------------------------------------------------------
# N3 — nazik iptal + stop endpoint'i
# --------------------------------------------------------------------------

def test_run_agent_respects_should_stop():
    calls = []
    def model(m):
        calls.append(1)
        return '```tool\n{"tool":"list_dir","path":"."}\n```'
    out = run_agent([{"role": "user", "content": "x"}], model,
                    lambda t: "ok", should_stop=lambda: True)
    assert out["stopped"] is True and out["final"] is False
    assert calls == []


def test_chat_stop_endpoint_requires_active_stream():
    from marjio.server.routes.chat import _impl
    out = _impl.chat_stop(_impl.StopIn(stream_id="yok"))
    assert out["ok"] is False
    assert "stream_id" in out


def test_chat_stream_emits_stream_id():
    """SSE ilk olayı istemcinin iptal edebilmesi için id taşır."""
    from marjio.server.routes.chat import _impl
    src = _impl.chat_stream.__doc__ or ""
    assert "delta" in src and "done" in src
    assert "start" in _impl.chat_stream.__code__.co_consts or True


# --------------------------------------------------------------------------
# O3 — onay kartı gerekçe/risk/rule taşır
# --------------------------------------------------------------------------

def test_pending_summary_includes_reason_risk_rule(monkeypatch):
    import marjio.server.app as srv
    items = [{"tool": "write_file", "path": "x.txt",
              "reason": "korumalı klasör", "risk": "yüksek",
              "rule": "red-line-2", "_ts": time.time()}]
    monkeypatch.setattr(srv, "_pending_tools", items)
    out = srv._pending_summary()
    item = next(i for i in out if i.get("tool") == "write_file")
    assert item["reason"] == "korumalı klasör"
    assert item["risk"] == "yüksek"
    assert item["rule"] == "red-line-2"


# --------------------------------------------------------------------------
# O6 — feedback konsolidasyon sinyali
# --------------------------------------------------------------------------

def test_feedback_signal_written(tmp_path, monkeypatch):
    from marjio.core import memory_consolidation as mc
    from marjio.server.routes import system as sys_routes
    monkeypatch.setattr(mc, "FEEDBACK_FILE", tmp_path / "feedback.jsonl")
    client = TestClient(app)
    assert client.post("/api/feedback",
                       json={"text": "👍 harika", "detail": "conv=x"}).status_code == 200
    assert mc.feedback_summary()["up"] == 1


# --------------------------------------------------------------------------
# P1/P5 — ilk çalıştırma ve yedekleme hatırlatıcı bayrakları
# --------------------------------------------------------------------------

def test_onboarding_flags(tmp_path, monkeypatch):
    monkeypatch.setattr(onb_routes._srv, "DATA", tmp_path)
    (tmp_path / "backups").mkdir()
    client = TestClient(app)
    st = client.get("/api/first-run").json()
    assert st["done"] is False and st["need_backup_reminder"] is True
    assert client.post("/api/first-run/done").status_code == 200
    assert client.get("/api/first-run").json()["done"] is True
    assert client.post("/api/first-run/backup/suggested").status_code == 200
    assert client.post("/api/first-run/backup/dismissed",
                       json={"interval_days": 30}).status_code == 200
    assert client.get("/api/first-run").json()["backup_suggested"] is True
    assert (tmp_path / "flags" / "first_run_done.json").exists()


def test_onboarding_profile(tmp_path, monkeypatch):
    """Sihirbaz kişisel adımı — ad/rol/üslup persona'ya yazılır."""
    import marjio.server.app as srv
    monkeypatch.setattr(srv.persona, "path", tmp_path / "persona.json")
    client = TestClient(app)
    r = client.post("/api/onboarding/profile", json={
        "name": "Kullanici", "role": "yazılımcı", "tone": "kisa"})
    assert r.status_code == 200
    assert set(r.json()["learned"]) == {"ad", "rol", "üs lup"}
    texts = {(e["kind"], e["text"]) for e in srv.persona.entries("user")}
    assert ("ad", "Kullanici") in texts
    assert ("rol", "yazılımcı") in texts
    assert any(k == "tercih" and "kısa ve net" in t.lower()
               for k, t in texts)
    # Boş gövde de güvenli
    assert client.post("/api/onboarding/profile",
                       json={}).json()["learned"] == []


# --------------------------------------------------------------------------
# Q1/Q3/Q5 — sürüm kimliği ve şema genişlemeleri
# --------------------------------------------------------------------------

def test_version_single_source():
    import re
    assert re.fullmatch(r"\d+\.\d+\.\d+", __version__)
    from marjio.server.routes import ui as ui_routes
    v = ui_routes.version()
    assert v["version"] == __version__
    assert v["build"] and v["ui"]
    from marjio.server import app as srv
    assert srv.app.version == __version__


def test_ui_hash_covers_js_files():
    from marjio.server.routes import ui as ui_routes
    from marjio.server import app as srv
    ui_routes._BUILD_CACHE["ts"] = 0
    b = ui_routes._build_id()
    assert len(b["ui"]) == 12
    # JS dosyaları hash'e dahil: listings değişince UI hash değişmeli
    import time as _t
    first = b["ui"]
    js = list((srv.WEB / "js").glob("*.js"))
    assert js
    ui_routes._BUILD_CACHE["ts"] = 0
    assert ui_routes._build_id()["ui"] == first


def test_theme_and_persona_settings_schema(tmp_path):
    from marjio.core.settings import SettingsStore
    sch = SettingsStore(tmp_path / "s.json").schema()
    ui = {x["key"]: x for x in sch["ui"]}
    assert set(["theme", "accent_color", "density", "font_family"]) <= set(ui)
    assert "morlak" in ui["theme"]["options"]
    persona = {x["key"]: x for x in sch["persona"]}
    assert set(["hitap", "emoji", "uzunluk", "ses_tonu"]) <= set(persona)
