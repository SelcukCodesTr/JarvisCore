"""Seviye/karakter paketi testleri — /sor ayrıştırma + çalıştırma,
paralel swarm kapısı, /iyilestir kapısı, prosedür silme endpoint'i,
worktree önerisi eşiği."""
import json
import urllib.request

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import marjio.server.app as srv
from marjio.core import character as ch


@pytest.fixture(autouse=True)
def _tmp_char(tmp_path, monkeypatch):
    monkeypatch.setattr(ch, "_FILE", tmp_path / "character.json")
    yield


def _set_xp(xp: int) -> None:
    """Günlük XP tavanını (200) aşan seviyeler için doğrudan yaz."""
    ch._path().write_text(json.dumps({"xp": xp}), encoding="utf-8")


class _Rec:
    def __init__(self, **kw):
        self.__dict__.update(kw)


class _FakeModels:
    def __init__(self, recs):
        self._recs = recs

    def all(self, enabled_only=False):
        return [r for r in self._recs
                if not enabled_only or getattr(r, "enabled", True)]

    def get(self, mid):
        return next((r for r in self._recs if r.id == mid), None)


def _recs():
    return [
        _Rec(id="qwen3-coder-next", name="Qwen3-Coder-Next",
             alias="kodcu", path=r"C:\m\next.gguf", enabled=True,
             backend="gguf", profile="derin"),
        _Rec(id="qwen3vl-8b", name="Qwen3VL-8B",
             alias="göz", path=r"C:\m\vl.gguf", enabled=True,
             backend="gguf", profile="dengeli"),
    ]


class _FakeJournal:
    def append(self, *a, **k):
        pass

    def tail(self, n=100, **k):
        return []


# ---------- /sor — model+soru ayrıştırma ----------

def test_ask_split_pipe(monkeypatch):
    from marjio.server import modelops as mo
    monkeypatch.setattr(srv, "models", _FakeModels(_recs()))
    rec, q = mo._split_ask_query("kodcu | bu kodu açıkla")
    assert rec is not None and rec.alias == "kodcu"
    assert q == "bu kodu açıkla"


def test_ask_split_prefix_alias(monkeypatch):
    from marjio.server import modelops as mo
    monkeypatch.setattr(srv, "models", _FakeModels(_recs()))
    rec, q = mo._split_ask_query("kodcu bu kodu açıkla")
    assert rec is not None and rec.alias == "kodcu"
    assert q == "bu kodu açıkla"


def test_ask_split_multibut_id(monkeypatch):
    from marjio.server import modelops as mo
    monkeypatch.setattr(srv, "models", _FakeModels(_recs()))
    rec, q = mo._split_ask_query("qwen3vl-8b resmi açıkla")
    assert rec is not None and rec.id == "qwen3vl-8b"
    assert q == "resmi açıkla"


def test_ask_split_no_match_is_strict(monkeypatch):
    """'qwen' gibi belirsiz kısa önekler model+yutmaz — regex
    substring değil katı eşleşme gerekir."""
    from marjio.server import modelops as mo
    monkeypatch.setattr(srv, "models", _FakeModels(_recs()))
    rec, q = mo._split_ask_query("qwen kodu açıkla")
    assert rec is None


def test_ask_model_usage_and_empty_question():
    from marjio.server import modelops as mo
    assert "Kullanım" in mo._ask_model("")["reply"]
    # borulu ama soru yok
    monkey = __import__("pytest").MonkeyPatch()
    try:
        monkey.setattr(srv, "models", _FakeModels(_recs()))
        r = mo._ask_model("kodcu |")
        assert "soru yok" in r["reply"]
    finally:
        monkey.undo()


def test_ask_model_runs_and_restores(tmp_path, monkeypatch):
    from marjio.server import modelops as mo
    monkeypatch.setattr(srv, "models", _FakeModels(_recs()))
    monkeypatch.setattr(srv, "journal", _FakeJournal())
    am = tmp_path / "active_model.json"
    am.write_text(json.dumps({"model_id": "qwen3vl-8b"}))
    monkeypatch.setattr(srv, "ACTIVE_MODEL_FILE", am)
    monkeypatch.setattr(srv, "_persist_chat", lambda b, r: r)
    seen = {}

    def fake_impl(body, **kw):
        seen["active"] = json.loads(am.read_text())["model_id"]
        return {"reply": "test cevabı", "backend": "llama.cpp:x"}
    monkeypatch.setattr(srv, "_chat_impl", fake_impl)

    r = mo._ask_model("kodcu | merhaba")
    assert "test cevabı" in r["reply"]
    assert seen["active"] == "qwen3-coder-next"   # hedef aktifti
    assert json.loads(am.read_text())["model_id"] == "qwen3vl-8b"  # geri alındı


# ---------- paralel swarm kapısı ----------

def test_swarm_slots_gated_by_level():
    """Toz/Çırak/Usta'da ağa hiç çıkmadan 1 döner."""
    from marjio.server.routes.chat import _impl_team as tm
    assert tm._swarm_parallel_slots() == 1


def test_swarm_slots_from_props(tmp_path, monkeypatch):
    _set_xp(800)   # Efsane
    from marjio.server.routes.chat import _impl_team as tm
    monkeypatch.setattr(tm, "llm",
                        type("L", (), {"base_url": "http://x"})())

    class _R:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"total_slots": 3}).encode()
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: _R())
    assert tm._swarm_parallel_slots() == 3


# ---------- /iyilestir kapısı ----------

def test_iyilestir_locked_below_efesane():
    from marjio.server import scheduler as sch
    r = sch._iyilestir_command("")
    assert "Efsane" in r["reply"]


def test_iyilestir_clean_when_no_patterns(tmp_path, monkeypatch):
    _set_xp(800)   # Efsane
    from marjio.server import scheduler as sch
    monkeypatch.setattr(srv, "journal", _FakeJournal())
    r = sch._iyilestir_command("")
    assert "temiz" in r["reply"]


# ---------- form bedeli + seviye geçmişi ----------

def test_form_penalties_thresholds():
    assert ch.form_penalties(100) == []
    assert ch.form_penalties(50) == []
    pens = ch.form_penalties(39)
    assert any("paralel" in p for p in pens)
    pens = ch.form_penalties(10)
    assert any("kritik" in p for p in pens)
    assert any("paralel" in p for p in pens)


def test_level_history_recorded_on_levelup():
    r = ch.award("seed", 60)          # Toz → Çırak
    assert r["leveled"] == "Çırak"
    st = ch.status()
    assert st["level_history"] and \
        st["level_history"][-1]["to"] == "Çırak"
    assert st["level_history"][-1]["from"] == "Toz"
    assert "form_penalties" in st


def test_swarm_slots_blocked_by_low_form(tmp_path, monkeypatch):
    """Mimar+ ama form<40 → paralel yine de kapalı."""
    _set_xp(500)                       # Mimar
    ch._norm(ch._load())["form"] = 30
    ch._save(ch._norm(ch._load()))
    from marjio.server.routes.chat import _impl_team as tm
    assert tm._swarm_parallel_slots() == 1


def test_iyilestir_blocked_by_low_form(tmp_path, monkeypatch):
    _set_xp(800)                       # Efsane
    d = ch._norm(ch._load()); d["form"] = 30
    ch._save(d)
    from marjio.server import scheduler as sch
    r = sch._iyilestir_command("")
    assert "Formun düşük" in r["reply"]


def test_karakter_gecmis_renders_timeline():
    from marjio.server.routes.chat._impl_intents_cmds import (
        _karakter_command)
    ch.award("seed", 60)               # Toz → Çırak
    ch.achieve("first_worktree", label="deneme")
    r = _karakter_command("gecmis")
    assert "Toz → Çırak" in r["reply"]
    assert "İzole Usta" in r["reply"]
    # argümansız çağrı normal dökümü verir
    r2 = _karakter_command("")
    assert "XP kaynakları" in r2["reply"] or "Açılan yetenekler" in r2["reply"]


# ---------- olay türü etiketleri (kullanıcı dostu) ----------

def test_kind_labels_are_turkish():
    """İç kind adları kullanıcıya ham gösterilmez."""
    assert ch.kind_label("turn_ok") == "Sağlıklı sohbet turu"
    assert ch.kind_label("routine_fail") == "Başarısız rutin"
    assert ch.kind_label("bilinmeyen_tur") == "bilinmeyen_tur"  # fallback
    assert "kind_labels" in ch.status()


# ---------- prosedür silme endpoint'i ----------

def test_procedures_delete_route(tmp_path, monkeypatch):
    from marjio.core.procedures import Procedures
    from marjio.server.routes import status as st_routes
    store = Procedures(tmp_path / "procedures.json")
    pid = store.upsert({"title": "test şablonu", "steps": ["a"]}) \
        if hasattr(store, "upsert") else None
    if pid is None:
        # upsert yoksa doğrudan kayıt enjekte et
        data = store._load()
        data["procedures"]["p1"] = {"id": "p1", "title": "t",
                                    "uses": 1}
        store._save(data)
        pid = "p1"
    monkeypatch.setattr(srv, "procedures", store)
    monkeypatch.setattr(srv, "journal", _FakeJournal())
    app = FastAPI()
    app.include_router(st_routes.router)
    c = TestClient(app)
    r = c.delete(f"/api/procedures/{pid}")
    assert r.status_code == 200
    assert c.delete(f"/api/procedures/{pid}").status_code == 404
