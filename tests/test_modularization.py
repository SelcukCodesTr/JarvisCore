"""C1/C3 — modülerleştirme garantileri (exec façade yok, shim'ler sağlam)."""
from pathlib import Path

import jarviscore.server.app as srv
from jarviscore.server.routes import chat as chat_routes


ROOT = Path(__file__).resolve().parents[1]


def test_chat_no_exec_facade():
    src = (ROOT / "src/jarviscore/server/routes/chat/__init__.py").read_text(
        encoding="utf-8")
    assert "exec(" not in src
    assert "compile(" not in src
    assert hasattr(chat_routes, "router")


def test_chat_router_registers_all_endpoints():
    paths = {getattr(r, "path", None) for r in chat_routes.router.routes}
    assert {"/api/chat", "/api/chat/stream", "/api/team",
            "/api/team/stream", "/api/swarm", "/api/swarm/stream"} <= paths


def test_app_reexports_chat_symbols():
    for name in ("_chat_impl", "_persist_chat", "_dispatch_intent",
                 "_parse_subtasks", "_run_plan", "_run_swarm",
                 "_schedule_reminder_intent", "SLASH_COMMANDS", "ChatIn"):
        assert hasattr(srv, name), name


def test_chat_pending_tools_is_late_bound(monkeypatch):
    sentinel = [{"kind": "test"}]
    monkeypatch.setattr(srv, "_pending_tools", sentinel)
    from jarviscore.server.routes.chat import _impl
    assert len(_impl._pending_tools) == 1
    _impl._pending_tools.append({"kind": "test2"})
    assert len(sentinel) == 2


def test_large_modules_were_split():
    core = ROOT / "src/jarviscore/core"
    for name in ("prompts.py", "orc_parse.py", "orc_claims.py",
                 "model_inventory.py", "llama_server.py", "ollama_server.py",
                 "hardware_probe.py", "tools_base.py", "tools_web.py",
                 "tools_code.py"):
        assert (core / name).exists(), name
    assert (ROOT / "src/jarviscore/server/schemas.py").exists()
    assert (ROOT / "src/jarviscore/server/routes/research/__init__.py").exists()
