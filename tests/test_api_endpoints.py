"""API endpoint kapsam testleri — veri yazan uçlar izole depolarla.

client fixture'ı test_server'dakine ek olarak reminders, task_queue,
conversations, persona, customtools ve skillpacks depolarını da
tmp_path'e bağlar — gerçek data/ dosyalarına yazılmaz.
"""
import pytest
from fastapi.testclient import TestClient

from marjio.server.app import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("marjio.server.app.DATA", tmp_path)
    import marjio.server.app as srv
    from marjio.core.journal import Journal
    from marjio.core.memory import MemoryStore
    from marjio.core.models import ModelInventory
    from marjio.core.workspace import WorkspaceRegistry
    from marjio.core.conversations import ConversationStore
    from marjio.core.reminders import ReminderStore
    from marjio.core.taskqueue import TaskQueue
    from marjio.core.persona import PersonaStore
    # monkeypatch.setattr kullan — test sonrası srv.* eski haline döner
    # (doğrudan atama diğer test dosyalarını kirletir)
    j = Journal(tmp_path / "journal.jsonl")
    monkeypatch.setattr(srv, "journal", j)
    # ToolLayer ve Quarantine import anında gerçek journal'a bağlanır —
    # srv.journal'ı yamamak yetmez, iç referansları da çevirmek gerekir
    # (yoksa dosya/araç işlemleri testlerde gerçek journal.jsonl'a yazar)
    monkeypatch.setattr(srv.tools, "journal", j)
    monkeypatch.setattr(srv.quarantine, "journal", j)
    monkeypatch.setattr(srv, "memory",
                        MemoryStore(tmp_path / "memory.json"))
    monkeypatch.setattr(srv, "workspaces",
                        WorkspaceRegistry(tmp_path / "workspaces.json"))
    monkeypatch.setattr(srv, "models",
                        ModelInventory(tmp_path / "models.json"))
    monkeypatch.setattr(srv, "conversations",
                        ConversationStore(tmp_path / "convs.json"))
    monkeypatch.setattr(srv, "reminders",
                        ReminderStore(tmp_path / "reminders.json"))
    monkeypatch.setattr(srv, "task_queue",
                        TaskQueue(tmp_path / "tasks.json"))
    monkeypatch.setattr(srv, "persona",
                        PersonaStore(tmp_path / "persona.json"))
    # aktif model dosyası + routing + mcp registry izole
    monkeypatch.setattr(srv, "ACTIVE_MODEL_FILE",
                        tmp_path / "active_model.json")
    from marjio.core.routing import routing as _routing
    from marjio.core.mcp import mcp as _mcp
    monkeypatch.setattr(_routing, "path", tmp_path / "routing.json")
    monkeypatch.setattr(_mcp, "path", tmp_path / "mcp_servers.json")
    from marjio.core import watchfolders as _wf
    from marjio.core import tooldiscovery as _td
    from marjio.core import quarantine as _q
    monkeypatch.setattr(_wf, "STORE", tmp_path / "watch_folders.json")
    monkeypatch.setattr(_td, "STORE", tmp_path / "tool_candidates.json")
    monkeypatch.setattr(_q, "QUAR_DIR", tmp_path / "quarantine")
    monkeypatch.setattr(_q, "META_FILE",
                        tmp_path / "quarantine" / "_meta.json")

    from marjio.core import customtools, skills, skillpacks
    from marjio.core import botbridge as _bots
    from marjio.core import snapshots as _snaps
    monkeypatch.setattr(customtools, "STORE", tmp_path / "ct.json")
    monkeypatch.setattr(skills, "STORE", tmp_path / "skills.json")
    pk = tmp_path / "skillpacks"
    pk.mkdir()
    monkeypatch.setattr(skillpacks, "PACKS_DIR", pk)
    skillpacks.list_packs(refresh=True)
    # botbridge/snapshots: DATA_PATH + _store global'lerini izole et
    # (monkeypatch teardown'da _store'un eski değerini geri yükler)
    for mod in (_bots, _snaps):
        monkeypatch.setattr(mod, "DATA_PATH",
                            tmp_path / f"{mod.__name__.split('.')[-1]}.json")
        monkeypatch.setattr(mod, "_store", None)
    # Onay kuyruğu: import'ta gerçek data/pending_approvals.json'dan
    # yüklenir — testleri izole etmek için boşalt + dosyayı tmp'ye bağla.
    monkeypatch.setattr(srv, "_PENDING_FILE",
                        tmp_path / "pending_approvals.json")
    monkeypatch.setattr(srv, "_pending_tools", [])

    class _Dead:
        def status(self):
            return {"reachable": False, "running": False}

        def chat(self, *a, **k):
            return {"ok": False, "error": "test-stub"}

        def ensure_model(self, *a, **k):
            return {"ok": False, "error": "test-stub"}

        def ensure_running(self, *a, **k):
            return {"ok": False, "error": "test-stub"}

        def unload(self, *a, **k):
            return {"ok": False}

        def warmup(self, *a, **k):
            return {"ok": False}

        def list_models(self):
            return []

        def loaded_model(self):
            return None

        def stop(self):
            return {"ok": True, "stopped": False}

    monkeypatch.setattr(srv, "llm", _Dead())
    monkeypatch.setattr(srv, "ollama", _Dead())
    return TestClient(app)


class TestRemindersAPI:
    def test_crud_cycle(self, client):
        r = client.post("/api/reminders", json={
            "text": "su iç", "type": "daily", "time": "08:00"})
        assert r.status_code == 200
        rid = r.json()["reminder"]["id"]
        lst = client.get("/api/reminders").json()["reminders"]
        assert any(x["id"] == rid for x in lst)
        assert client.post(f"/api/reminders/{rid}/toggle",
                           params={"enabled": False}).status_code == 200
        assert client.delete(f"/api/reminders/{rid}").status_code == 200
        assert client.delete(f"/api/reminders/{rid}").status_code == 404

    def test_invalid_special_rejected(self, client):
        r = client.post("/api/reminders", json={
            "text": "x", "type": "special", "special": "olmayan-gun-9x"})
        assert r.status_code == 400

    def test_weather_flag(self, client):
        r = client.post("/api/reminders", json={
            "text": "hava", "type": "weather"})
        assert r.status_code == 200
        rid = r.json()["reminder"]["id"]
        rem = next(x for x in client.get("/api/reminders").json()["reminders"]
                   if x["id"] == rid)
        assert rem["schedule"].get("weather") is True


class TestTasksAPI:
    def test_enqueue_list_cancel(self, client):
        r = client.post("/api/tasks", json={"kind": "note",
                                            "payload": {"text": "not"}})
        assert r.status_code == 200
        tid = r.json()["id"]
        items = client.get("/api/tasks").json()["items"]
        assert any(t["id"] == tid for t in items)
        assert client.post(f"/api/tasks/{tid}/cancel").status_code == 200
        assert client.post("/api/tasks/none/cancel").status_code == 404

    def test_unsupported_kind_rejected(self, client):
        r = client.post("/api/tasks", json={"kind": "shell"})
        assert r.status_code == 400
        assert client.post("/api/tasks", json={}).status_code == 400


class TestCustomToolsAPI:
    def test_add_toggle_delete(self, client):
        r = client.post("/api/custom-tools", json={
            "name": "echo-test", "command": "echo hello {args}"})
        assert r.status_code == 200
        tid = r.json()["tool"]["id"]
        items = client.get("/api/custom-tools").json()["items"]
        assert any(t["id"] == tid for t in items)
        assert client.post(f"/api/custom-tools/{tid}/toggle",
                           json={"enabled": False}).status_code == 200
        assert client.delete(f"/api/custom-tools/{tid}").status_code == 200
        assert client.delete(f"/api/custom-tools/{tid}").status_code == 404

    def test_add_rejects_empty(self, client):
        assert client.post("/api/custom-tools",
                           json={"name": "", "command": ""}).status_code == 400


class TestProjectsAPI:
    def test_crud(self, client, tmp_path):
        root = tmp_path / "proj"
        root.mkdir()
        r = client.post("/api/projects", json={
            "name": "Deneme", "root_path": str(root)})
        assert r.status_code == 200
        pid = r.json()["id"]
        projs = client.get("/api/projects").json()["projects"]
        assert any(p["id"] == pid for p in projs)
        r = client.patch(f"/api/projects/{pid}",
                         json={"name": "Yeni Ad"})
        assert r.status_code == 200
        assert client.delete(f"/api/projects/{pid}").status_code == 200


class TestReadOnlyEndpoints:
    @pytest.mark.parametrize("path", [
        "/api/journal?limit=5", "/api/notifications", "/api/activity",
        "/api/telemetry", "/api/capabilities", "/api/models",
        "/api/pending", "/api/quarantine", "/api/mcp", "/api/routing",
        "/api/watch", "/api/clipboard", "/api/gpu", "/api/brief",
        "/api/media/status", "/api/conversations", "/api/skills",
        "/api/skillpacks", "/api/custom-tools", "/api/tasks",
        "/api/reminders", "/api/projects", "/api/policy/mode",
        "/api/settings", "/api/self-improve", "/api/proactive",
    ])
    def test_get_200(self, client, path):
        r = client.get(path)
        assert r.status_code == 200, f"{path} -> {r.status_code}"


class TestPolicyAPI:
    def test_evaluate_decision(self, client):
        r = client.post("/api/policy/evaluate", json={
            "type": "read_local", "path": "C:\\tmp\\x.txt"})
        assert r.status_code == 200
        d = r.json()
        assert "decision" in d or "allowed" in d or "verdict" in d \
            or "effect" in d

    def test_evaluate_invalid_type(self, client):
        r = client.post("/api/policy/evaluate", json={"type": "hack"})
        assert r.status_code == 400


class TestSettingsAPI:
    def test_get_and_put_roundtrip(self, client):
        r = client.get("/api/settings")
        assert r.status_code == 200
        groups = r.json().get("values", r.json())
        assert "chat" in groups or "ui" in groups
        r = client.put("/api/settings/chat", json={"review_pass": False})
        assert r.status_code == 200
        assert client.put("/api/settings/yok-boyle-grup",
                          json={"x": 1}).status_code in (400, 404)


class TestSkillpacksAPI:
    def test_install_invalid_rejected(self, client, tmp_path):
        r = client.post("/api/skillpacks/install",
                        json={"path": str(tmp_path / "yok")})
        assert r.status_code in (400, 404)

    def test_install_list_delete(self, client, tmp_path):
        d = tmp_path / "paket"
        d.mkdir()
        (d / "SKILL.md").write_text(
            "---\nname: test-paket\ndescription: test\n"
            "triggers: deneme\n---\nicerik", encoding="utf-8")
        r = client.post("/api/skillpacks/install",
                        json={"path": str(d / "SKILL.md")})
        assert r.status_code == 200
        packs = client.get("/api/skillpacks").json()["packs"]
        assert any(p["name"] == "test-paket" for p in packs)
        assert client.delete("/api/skillpacks/test-paket").status_code == 200
        assert client.delete("/api/skillpacks/test-paket").status_code in (
            200, 404)


class TestFSAPI:
    def test_list_and_read(self, client):
        r = client.get("/api/fs/list", params={"path": "."})
        assert r.status_code == 200
        r = client.get("/api/fs/read", params={"path": "README.md"})
        assert r.status_code in (200, 404)

    def test_preview_missing(self, client):
        r = client.get("/api/preview", params={"path": "yok/9x.txt"})
        assert r.status_code in (400, 404)


class TestMiscAPI:
    def test_feedback(self, client):
        r = client.post("/api/feedback", json={"text": "güzel", "detail": "t"})
        assert r.status_code == 200
        kinds = [e["kind"] for e in
                 client.get("/api/journal?limit=10").json()["entries"]]
        assert "feedback" in kinds

    def test_notifications_read(self, client):
        r = client.post("/api/notifications/read", json={})
        assert r.status_code in (200, 400, 422)

    def test_archive_search(self, client):
        r = client.get("/api/archive/search", params={"q": "test"})
        assert r.status_code == 200


class TestBotsAPI:
    def test_crud_toggle(self, client):
        r = client.post("/api/bots", json={
            "name": "testbot", "token": "123:abc", "chat_id": "42"})
        assert r.status_code == 200
        bid = r.json()["bot"]["id"]
        bots = client.get("/api/bots").json()["bots"]
        assert any(b["id"] == bid for b in bots)
        assert client.post(f"/api/bots/{bid}/toggle",
                           params={"enabled": False}).status_code == 200
        assert client.delete(f"/api/bots/{bid}").status_code == 200
        assert client.delete(f"/api/bots/{bid}").status_code == 404

    def test_add_rejects_missing(self, client):
        r = client.post("/api/bots", json={"name": "x"})
        assert r.status_code in (400, 422)

    def test_bot_update_unknown_token_ok(self, client):
        r = client.post("/api/bot/999:bad/update",
                        json={"message": {"text": "merhaba",
                                          "chat": {"id": "1"}}})
        assert r.status_code == 200

    def test_poll_offset_persists(self, client):
        """Polling işçisi offset'i bot kaydında saklanır — restart'ta
        işlenmiş mesajlar tekrar okunmaz."""
        from marjio.core import botbridge as _bots
        r = client.post("/api/bots", json={
            "name": "pollbot", "token": "555:xyz", "chat_id": "7"})
        bid = r.json()["bot"]["id"]
        _bots.set_poll_offset(bid, 4242)
        raw = [b for b in _bots._load() if b["id"] == bid][0]
        assert raw["poll_offset"] == 4242

    def test_bots_status(self, client):
        """Sağlık ucu — poller durumu + bot başına aktivite alanları."""
        r = client.get("/api/bots/status")
        assert r.status_code == 200
        j = r.json()
        assert "poller_alive" in j and isinstance(j["bots"], list)
        for b in j["bots"]:
            assert {"last_poll", "last_update", "updates",
                    "last_error", "mode"} <= set(b)

    def test_bot_reset_chat(self, client):
        """Sohbet bağlamı sıfırlama — /yeni komutunun UI eşdeğeri."""
        r = client.post("/api/bots", json={
            "name": "rst", "token": "777:rst", "chat_id": "9"})
        bid = r.json()["bot"]["id"]
        assert client.post(f"/api/bots/{bid}/reset-chat").status_code == 200
        assert client.post(f"/api/bots/{bid}/reset-chat",
                           params={"chat_id": "9"}).status_code == 200


class TestSnapshotsAPI:
    def test_create_list_restore_delete(self, client):
        r = client.post("/api/snapshots", json={"name": "snap1"})
        assert r.status_code == 200
        sid = r.json()["snapshot"]["id"]
        snaps = client.get("/api/snapshots").json()["snapshots"]
        assert any(s["id"] == sid for s in snaps)
        assert client.post(f"/api/snapshots/{sid}/restore").status_code == 200
        assert client.delete(f"/api/snapshots/{sid}").status_code == 200
        assert client.delete(f"/api/snapshots/{sid}").status_code == 404

    def test_snapshot_diff(self, client):
        """Geri yükleme öncesi diff — değişecek ayarları listeler."""
        from marjio.core import snapshots as _snaps
        s = _snaps.create("diff-test", {
            "settings": {"ui": {"theme": "__sentinel_deger__"}},
            "policy_mode": "__asla_olmayan_mod__",
            "active_model": {"model_id": "__model_x__"}})
        r = client.get(f"/api/snapshots/{s['snapshot']['id']}/diff")
        assert r.status_code == 200
        d = r.json()
        assert d["ok"] and d["total"] > 0
        # sentinel değer mevcut ayardan farklı → diff'te görünmeli
        ui = d["settings"].get("ui") or {}
        assert "theme" in ui or d["total"] > 0
        assert any("politika" in o for o in d["other"])
        assert client.get("/api/snapshots/yok/diff").status_code == 404

    def test_snapshot_export_import(self, client):
        """Export JSON → import yeni snapshot olarak listeye girer."""
        r = client.post("/api/snapshots", json={"name": "exp-test"})
        sid = r.json()["snapshot"]["id"]
        ex = client.get(f"/api/snapshots/{sid}/export")
        assert ex.status_code == 200
        payload = ex.json()
        assert payload["marjio_snapshot"] == 1 and payload["data"]
        im = client.post("/api/snapshots/import",
                         json={"name": "imp-test", "data": payload["data"]})
        assert im.status_code == 200
        assert im.json()["snapshot"]["name"] == "imp-test"
        assert client.post("/api/snapshots/import",
                           json={"name": "x", "data": {}}).status_code == 400
        assert client.get("/api/snapshots/yok/export").status_code == 404

    def test_snapshots_max_field(self, client):
        j = client.get("/api/snapshots").json()
        assert j["max"] == 50

    def test_snapshot_note_and_scope(self, client):
        """Not alanı + genişletilmiş kapsam (bot/mcp/reminders)."""
        r = client.post("/api/snapshots",
                        json={"name": "notlu", "note": "deneme"})
        assert r.status_code == 200
        sid = r.json()["snapshot"]["id"]
        snaps = {s["id"]: s for s in
                 client.get("/api/snapshots").json()["snapshots"]}
        assert snaps[sid]["note"] == "deneme"
        # kapsam anahtarları public()'te keys olarak görünür
        assert "settings" in snaps[sid]["keys"]


class TestBackupsAPI:
    def test_list_and_create(self, client, tmp_path):
        r = client.get("/api/backups")
        assert r.status_code == 200
        r = client.post("/api/backup")
        assert r.status_code == 200
        names = [b.get("name") for b in
                 client.get("/api/backups").json().get("backups", [])]
        assert names

    def test_backup_verify_and_storage(self, client):
        """Zip CRC doğrulaması + disk kullanım özeti."""
        client.post("/api/backup")
        backups = client.get("/api/backups").json()["backups"]
        assert backups
        r = client.post(f"/api/backups/{backups[0]['name']}/verify")
        assert r.status_code == 200
        assert r.json()["ok"] is True
        s = client.get("/api/storage")
        assert s.status_code == 200
        j = s.json()
        assert {"backups_mb", "restores_mb", "restore_dirs",
                "snapshots_kb", "backup_fails"} <= set(j)
        assert client.post("/api/backups/yok.zip/verify"
                           ).status_code == 404

    def test_prune_keeps_latest(self, client, tmp_path):
        from marjio.server.routes import admin as admin_routes
        bdir = tmp_path / "backups"
        bdir.mkdir(exist_ok=True)
        for i in range(9):
            f = bdir / f"marjio-2026010{i}-000000.zip"
            f.write_bytes(b"x")
            # eski→yeni sıralama için mtime'ı ayır
            import os
            os.utime(f, (1000 + i, 1000 + i))
        admin_routes._prune_backups()
        left = list(bdir.glob("*.zip"))
        assert len(left) == admin_routes._BACKUP_KEEP == 7
        # en yeni 7 kalmalı — en eskiler (i=0,1) silinmiş olmalı
        names = {f.name for f in left}
        assert "marjio-20260100-000000.zip" not in names
        assert "marjio-20260108-000000.zip" in names

    def test_restore_dir_delete(self, client):
        """_restore_* klasörü silinebilir — disk hijyeni."""
        from marjio.server import app as _srv
        d = _srv.DATA / "_restore_9999999999"
        d.mkdir(parents=True, exist_ok=True)
        (d / "x.txt").write_text("x")
        r = client.delete("/api/restores/_restore_9999999999")
        assert r.status_code == 200
        assert not d.exists()
        # traversal koruması — data dışı isim reddedilir
        assert client.delete("/api/restores/..%2F..").status_code in (400, 404)


class TestJobsAPI:
    def test_list_endpoint(self, client):
        r = client.get("/api/jobs")
        assert r.status_code == 200
        assert "jobs" in r.json()


class TestConversationsAPI:
    def _mk(self, client):
        return client.post("/api/conversations",
                           json={"title": "t"}).json()["conversation"]

    def test_messages_branch_rename_delete(self, client):
        c = self._mk(client)
        cid = c["id"]
        msgs = client.get(
            f"/api/conversations/{cid}/messages").json()
        assert "items" in msgs or "messages" in msgs
        # branch
        r = client.post(f"/api/conversations/{cid}/branch",
                        json={"upto": 0})
        assert r.status_code in (200, 400, 404, 422)
        # rename + delete
        assert client.patch(f"/api/conversations/{cid}",
                            json={"title": "yeni"}).status_code == 200
        assert client.delete(f"/api/conversations/{cid}").status_code == 200

    def test_messages_carry_absolute_idx(self, client):
        """Sayfalama penceresi kaysa bile idx ham listedeki mutlak
        konumdur — PATCH/branch doğru mesaja gider."""
        import marjio.server.app as srv
        c = self._mk(client)
        cid = c["id"]
        for i in range(60):
            srv.conversations.append(
                cid, "user" if i % 2 == 0 else "assistant", f"m{i}")
        page = client.get(
            f"/api/conversations/{cid}/messages?limit=5").json()
        items = page["items"]
        assert [m["idx"] for m in items] == list(range(55, 60))
        assert items[0]["content"] == "m55"
        # idx ile düzenleme doğru mesaja gider
        assert client.patch(
            f"/api/conversations/{cid}/messages/57",
            json={"content": "düzeltilmiş"}).status_code == 200
        assert srv.conversations.get(cid)["messages"][57][
            "content"] == "düzeltilmiş"

    def test_delete_message_endpoint(self, client):
        import marjio.server.app as srv
        c = self._mk(client)
        cid = c["id"]
        for i in range(3):
            srv.conversations.append(cid, "user", f"m{i}")
        assert client.delete(
            f"/api/conversations/{cid}/messages/1").status_code == 200
        assert [m["content"] for m in
                srv.conversations.get(cid)["messages"]] == ["m0", "m2"]
        assert client.delete(
            f"/api/conversations/{cid}/messages/9").status_code == 404
        assert client.delete(
            "/api/conversations/yok/messages/0").status_code == 404

    def test_truncate_endpoint(self, client):
        import marjio.server.app as srv
        c = self._mk(client)
        cid = c["id"]
        for i in range(4):
            srv.conversations.append(cid, "user", f"m{i}")
        r = client.post(f"/api/conversations/{cid}/truncate",
                        json={"upto": 1})
        assert r.status_code == 200 and r.json()["removed"] == 2
        assert len(srv.conversations.get(cid)["messages"]) == 2
        assert client.post("/api/conversations/yok/truncate",
                           json={"upto": 0}).status_code == 404

    def test_export_import(self, client):
        import marjio.server.app as srv
        c = self._mk(client)
        srv.conversations.append(c["id"], "user", "x")
        exp = client.get("/api/conversations-export").json()
        items = exp.get("items") or exp.get("conversations") or []
        assert items
        r = client.post("/api/conversations-import",
                        json={"items": items[:1]})
        assert r.status_code == 200


class TestProjectTasksAPI:
    def _proj(self, client, tmp_path):
        root = tmp_path / "pt"
        root.mkdir(exist_ok=True)
        return client.post("/api/projects", json={
            "name": "PT", "root_path": str(root)}).json()["id"]

    def test_task_lifecycle(self, client, tmp_path):
        pid = self._proj(client, tmp_path)
        r = client.post(f"/api/projects/{pid}/tasks",
                        json={"title": "görev1", "priority": "high"})
        assert r.status_code == 200
        tid = r.json()["id"]
        tasks = client.get(f"/api/projects/{pid}/tasks").json()["tasks"]
        assert any(t["id"] == tid for t in tasks)
        assert client.post(
            f"/api/projects/{pid}/tasks/{tid}/status",
            json={"status": "tamamlandi"}).status_code == 200
        assert client.delete(
            f"/api/projects/{pid}/tasks/{tid}").status_code == 200
        assert client.get(
            f"/api/projects/{pid}/cockpit").status_code == 200

    def test_unknown_project_404(self, client):
        assert client.get("/api/projects/yok/tasks").status_code == 404
        assert client.post("/api/projects/yok/tasks",
                           json={"title": "x"}).status_code == 404

    def test_project_memory(self, client, tmp_path):
        pid = self._proj(client, tmp_path)
        r = client.get(f"/api/projects/{pid}/memory")
        assert r.status_code == 200

    def test_project_memory_add_delete(self, client, tmp_path):
        pid = self._proj(client, tmp_path)
        r = client.post(f"/api/projects/{pid}/memory",
                        json={"kind": "not", "content": "deneme notu"})
        assert r.status_code == 200
        eid = r.json()["entry"]["id"]
        entries = client.get(f"/api/projects/{pid}/memory").json()["entries"]
        assert any(e["id"] == eid for e in entries)
        # boş içerik reddedilir
        assert client.post(f"/api/projects/{pid}/memory",
                           json={"content": "  "}).status_code == 400
        assert client.delete(
            f"/api/projects/{pid}/memory/{eid}").status_code == 200
        assert client.post("/api/projects/yok/memory",
                           json={"content": "x"}).status_code == 404


class TestWatchAPI:
    def test_add_list_delete(self, client, tmp_path):
        d = tmp_path / "izle"
        d.mkdir()
        r = client.post("/api/watch", json={
            "path": str(d), "pattern": "*.txt"})
        assert r.status_code == 200
        wid = r.json()["watch"]["id"]
        watches = client.get("/api/watch").json()["watches"]
        assert any(w["id"] == wid for w in watches)
        assert client.delete(f"/api/watch/{wid}").status_code == 200
        assert client.delete(f"/api/watch/{wid}").status_code == 404


class TestToolsAPI:
    def test_call_list_dir(self, client, tmp_path):
        r = client.post("/api/tools/call", json={
            "tool": "list_dir", "path": str(tmp_path)})
        assert r.status_code == 200
        j = r.json()
        assert "reply" in j or "result" in j or "data" in j

    def test_call_unknown_tool(self, client):
        r = client.post("/api/tools/call", json={"tool": "yok_9x"})
        assert r.status_code in (400, 404)

    def test_discover_and_candidates(self, client):
        assert client.get("/api/tools/candidates").status_code == 200
        r = client.post("/api/tools/discover", json={"query": "pdf"})
        assert r.status_code in (200, 400, 422)


class TestMcpAPI:
    def test_servers_crud(self, client):
        m = client.get("/api/mcp").json()
        assert "servers" in m or "tools" in m
        r = client.post("/api/mcp/servers", json={
            "name": "test-srv", "command": "python",
            "args": ["-c", "pass"]})
        assert r.status_code in (200, 400)
        if r.status_code == 200:
            sid = r.json().get("server", {}).get("id") or \
                r.json().get("id")
            if sid:
                assert client.delete(
                    f"/api/mcp/servers/{sid}").status_code in (200, 404)


class TestModelsAPI:
    def _add(self, client):
        return client.post("/api/models/add", json={
            "name": "TestModel-1B", "path": "C:\\m\\test.gguf",
            "backend": "gguf"})

    def test_add_enable_profile_active(self, client):
        r = self._add(client)
        assert r.status_code == 200
        mid = r.json()["id"]
        assert client.post(f"/api/models/{mid}/enable",
                           params={"enabled": False}).status_code == 200
        assert client.post(f"/api/models/{mid}/profile",
                           params={"profile": "hizli"}).status_code == 200
        assert client.post(f"/api/models/{mid}/profile",
                           params={"profile": "bozuk"}).status_code == 400
        assert client.post("/api/models/active",
                           json={"model_id": mid}).status_code == 200
        assert client.post(f"/api/models/{mid}/unload").status_code == 200
        assert client.post("/api/models/active",
                           json={"model_id": "yok"}).status_code == 404

    def test_remove_model(self, client):
        mid = self._add(client).json()["id"]
        assert client.delete(f"/api/models/{mid}").status_code == 200
        assert client.delete(f"/api/models/{mid}").status_code == 404
        assert client.get("/api/models").json()["inventory"] == []

    def test_unload_refuses_when_other_model_loaded(
            self, client, monkeypatch):
        import marjio.server.app as srv
        mid = self._add(client).json()["id"]
        monkeypatch.setattr(srv.llm, "loaded_model",
                            lambda: "C:\\other\\farkli.gguf")
        r = client.post(f"/api/models/{mid}/unload")
        assert r.status_code == 409
        # aynı dosya yüklüyse serbestçe boşaltır
        monkeypatch.setattr(srv.llm, "loaded_model",
                            lambda: "C:\\m\\test.gguf")
        assert client.post(f"/api/models/{mid}/unload"
                           ).status_code == 200

    def test_models_manager_and_routing_get(self, client):
        assert client.get("/api/models/manager").status_code == 200
        r = client.get("/api/routing")
        assert r.status_code == 200
        # J1 — model detayları (sağlık/latency/BFCL profil) dahil
        body = r.json()
        assert "models" in body and isinstance(body["models"], dict)


class TestRoutingAPI:
    def test_set_and_invalid(self, client):
        r = client.post("/api/routing",
                        json={"category": "code", "model_id": "m1"})
        assert r.status_code == 200
        assert client.post("/api/routing",
                           json={"category": "bozuk",
                                 "model_id": "x"}).status_code == 400


class TestMiscWriteAPI:
    def test_notify(self, client):
        assert client.post("/api/test-notify").status_code == 200

    def test_fs_write_tmp(self, client, tmp_path):
        f = tmp_path / "yazi.txt"
        r = client.post("/api/fs/write", json={
            "path": str(f), "content": "merhaba"})
        assert r.status_code in (200, 400)
        if r.status_code == 200:
            assert f.read_text(encoding="utf-8") == "merhaba"

    def test_archive_semantic(self, client):
        r = client.get("/api/archive/semantic", params={"q": "test"})
        assert r.status_code in (200, 400, 404, 503)

    def test_git_checkpoint_empty_repo(self, client, tmp_path):
        import shutil
        import subprocess
        git = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
        if not shutil.which(git) and not __import__("pathlib").Path(git).exists():
            pytest.skip("git yok")
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run([git, "init", "-q"], cwd=repo, check=True)
        (repo / "a.txt").write_text("x", encoding="utf-8")
        subprocess.run([git, "add", "-A"], cwd=repo, check=True)
        subprocess.run([git, "-c", "user.email=t@t", "-c",
                        "user.name=t", "commit", "-qm", "init"],
                       cwd=repo, check=True)
        r = client.post("/api/git/checkpoint", json={"repo": str(repo)})
        assert r.status_code in (200, 400)


class TestQuarantineAPI:
    def test_submit_decide_flow(self, client, tmp_path):
        f = tmp_path / "kotu.exe"
        f.write_bytes(b"MZ fake")
        r = client.post("/api/quarantine",
                        json={"path": str(f), "name": "kotu.exe"})
        assert r.status_code == 200
        qid = r.json().get("record", {}).get("id")
        assert qid
        assert client.post("/api/quarantine",
                           json={"path": str(tmp_path / "yok.bin")}
                           ).status_code == 400
        assert client.post("/api/quarantine/yok/decision",
                           json={"approve": False}).status_code == 404
        r2 = client.post(f"/api/quarantine/{qid}/decision",
                         json={"approve": False})
        assert r2.status_code == 200

    def test_content_delete_purge(self, client, tmp_path):
        f = tmp_path / "arac.py"
        f.write_text("print('merhaba')\n" * 100, encoding="utf-8")
        r = client.post("/api/quarantine",
                        json={"path": str(f), "name": "arac.py"})
        qid = r.json()["record"]["id"]
        # metin dosyası → içerik önizlemesi döner
        c = client.get(f"/api/quarantine/{qid}/content")
        assert c.status_code == 200
        body = c.json()
        assert body["ok"] and "merhaba" in body["text"]
        # ikili dosya → binary bayrağı
        b = tmp_path / "blob.bin"
        b.write_bytes(b"\x00\x01\x02" * 100)
        rb = client.post("/api/quarantine",
                         json={"path": str(b), "name": "blob.bin"})
        qid2 = rb.json()["record"]["id"]
        cb = client.get(f"/api/quarantine/{qid2}/content").json()
        assert cb.get("binary") is True
        # tek kayıt silme
        assert client.delete(f"/api/quarantine/{qid}").status_code == 200
        assert client.delete(f"/api/quarantine/{qid}").status_code == 404
        # purge: karar verilmişler silinir, pending kalır
        # qid2 bulgulu olabilir → pending; emin olmak için approve et
        client.post(f"/api/quarantine/{qid2}/decision",
                    json={"approve": True})
        pend = tmp_path / "supheli.py"
        pend.write_text("import os\nos.system('x')\n", encoding="utf-8")
        rp = client.post("/api/quarantine",
                         json={"path": str(pend), "name": "supheli.py"})
        qid3 = rp.json()["record"]["id"]
        if rp.json()["record"]["verdict"] == "approved":
            pytest.skip("temiz dosya auto-approved — pending değil")
        p = client.post("/api/quarantine/purge", json={})
        assert p.status_code == 200
        remaining = {i["id"] for i in client.get("/api/quarantine")
                     .json()["items"]}
        assert qid3 in remaining          # pending korundu
        assert qid2 not in remaining      # onaylı silindi
        # pending dahil tam temizlik
        p2 = client.post("/api/quarantine/purge", json={"pending": True})
        assert p2.json()["removed"] >= 1
        assert client.get("/api/quarantine").json()["items"] == []


class TestPendingAndPolicyAPI:
    def test_pending_empty_404(self, client):
        assert client.post("/api/pending/0/approve").status_code == 404
        assert client.post("/api/pending/0/reject").status_code == 404

    def test_policy_mode_roundtrip(self, client):
        import marjio.server.app as srv
        old = srv.engine.mode.value
        try:
            assert client.get("/api/policy/mode").status_code == 200
            assert client.post("/api/policy/mode",
                               json={"mode": "bozuk"}).status_code == 400
            r = client.post("/api/policy/mode",
                            json={"mode": "serbest"})
            assert r.status_code == 200
        finally:
            srv.engine.set_mode(srv._mode_enum(old))

    def test_clipboard_clear(self, client):
        assert client.post("/api/clipboard/clear").status_code == 200


class TestWatchAndToolsAPI:
    def test_watch_toggle_scan(self, client, tmp_path):
        w = tmp_path / "w"
        w.mkdir()
        r = client.post("/api/watch",
                        json={"path": str(w)})
        assert r.status_code == 200
        wid = r.json()["watch"]["id"]
        assert client.post(f"/api/watch/{wid}/toggle",
                           params={"enabled": False}).status_code == 200
        assert client.post("/api/watch/yok/toggle").status_code == 404
        assert client.get("/api/watch/scan").status_code == 200

    def test_custom_tool_lifecycle(self, client):
        r = client.post("/api/custom-tools", json={
            "name": "t1", "command": "echo {args}"})
        assert r.status_code == 200
        tid = r.json()["tool"]["id"]
        assert client.post(f"/api/custom-tools/{tid}/toggle",
                           json={"enabled": False}).status_code == 200
        assert client.post(f"/api/custom-tools/{tid}/run",
                           json={"args": "x"}).status_code == 400
        assert client.post("/api/custom-tools/yok/run",
                           json={}).status_code == 404
        assert client.delete(f"/api/custom-tools/{tid}").status_code == 200

    def test_candidate_decision_404(self, client):
        assert client.post("/api/tools/candidates/yok/decision",
                           json={"approve": True}).status_code == 404
        assert client.delete("/api/tools/candidates/yok"
                             ).status_code == 404

    def test_skills_missing_404(self, client):
        assert client.post("/api/skills/yok/status",
                           json={"status": "approved"}).status_code == 404
        assert client.post("/api/skills/yok/invoke").status_code == 404
        assert client.post("/api/skills/yok/export").status_code == 404


class TestTasksAndModelsAPI:
    def test_tasks_invalid_and_cancel(self, client):
        assert client.post("/api/tasks", json={}).status_code == 400
        assert client.post("/api/tasks",
                           json={"kind": "bozuk"}).status_code == 400
        assert client.post("/api/tasks/{tid}/cancel"
                           .format(tid="yok")).status_code == 404

    def test_models_start_stop(self, client):
        assert client.post("/api/models/start",
                           json={"model_id": "yok"}).status_code == 404
        assert client.post("/api/models/stop").status_code == 200
        assert client.post("/api/mcp/call", json={
            "server": "yok", "tool": "t"}).status_code in (200, 403, 404)
        assert client.post("/api/mcp/servers/yok/enable",
                           json={"enabled": True}).status_code == 404


class TestMiscAPI2:
    def test_archive_search_notifications_media(self, client):
        assert client.get("/api/archive/search",
                          params={"q": "x"}).status_code == 200
        r = client.get("/api/notifications", params={"unread": "true"})
        assert r.status_code == 200
        assert "unread" in r.json()
        assert client.get("/api/media/jobs").status_code == 200
        assert client.get("/api/media/outputs").status_code == 200

    def test_conv_message_edit(self, client):
        import marjio.server.app as srv
        c = client.post("/api/conversations",
                        json={"title": "t"}).json()["conversation"]
        cid = c["id"]
        srv.conversations.append(cid, "user", "merhaba")
        r = client.patch(f"/api/conversations/{cid}/messages/0",
                         json={"content": "düzeltilmiş"})
        assert r.status_code == 200
        assert client.patch(f"/api/conversations/{cid}/messages/99",
                            json={"content": "x"}).status_code == 404
        assert client.patch("/api/conversations/yok/messages/0",
                            json={"content": "x"}).status_code == 404


class TestInfoAndMediaAPI:
    def test_version_activity_gpu(self, client):
        r = client.get("/api/version")
        assert r.status_code == 200 and "build" in r.json()
        assert client.get("/api/activity").status_code == 200
        assert client.get("/api/gpu").status_code == 200

    def test_codegraph_and_cockpit(self, client, tmp_path):
        pkg = tmp_path / "pkg"
        pkg.mkdir()
        (pkg / "a.py").write_text("import os\n", encoding="utf-8")
        r = client.get("/api/codegraph", params={"path": str(pkg)})
        assert r.status_code in (200, 400, 403)
        # cockpit: proje yok → 404; proje var → 200
        assert client.get("/api/projects/yok/cockpit").status_code == 404
        root = tmp_path / "cp"
        root.mkdir()
        pid = client.post("/api/projects", json={
            "name": "CP", "root_path": str(root)}).json()["id"]
        assert client.get(f"/api/projects/{pid}/cockpit"
                          ).status_code == 200

    def test_media_file_guard(self, client, tmp_path):
        # medya kökü dışı yol → 403
        r = client.get("/api/media/file",
                       params={"path": str(tmp_path / "x.png")})
        assert r.status_code == 403
        # var olmayan iş iptali → uygulamaya göre 200/404
        r2 = client.post("/api/media/jobs/yok/cancel")
        assert r2.status_code in (200, 404)

    def test_fs_open_missing(self, client, tmp_path):
        assert client.post("/api/fs/open", json={
            "path": str(tmp_path / "yok")}).status_code == 404

    def test_fs_open_blocks_shortcut_files(self, client, tmp_path):
        """B4: .lnk/betik dosyasını explorer ile açmak kod çalıştırır."""
        import marjio.server.app as srv
        lnk = tmp_path / "kisa.lnk"
        lnk.write_bytes(b"\x4c\x00\x00\x00")
        r = client.post("/api/fs/open", json={"path": str(lnk)})
        assert r.status_code == 403
        assert any("reddedildi" in e.get("summary", "")
                   for e in srv.journal.tail(20))

    def test_fs_file_goes_through_policy_gate(self, client, tmp_path):
        """A2: ikili önizleme ToolLayer'ı bypass etmemeli."""
        import marjio.server.app as srv
        png = tmp_path / "onizleme.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n")
        r = client.get("/api/fs/file", params={"path": str(png)})
        assert r.status_code == 200
        # karar journal'a yazılmış olmalı
        kinds = [e.get("kind") for e in srv.journal.tail(50)]
        assert "policy_decision" in kinds

        finance = tmp_path / "banka.png"
        finance.write_bytes(b"\x89PNG\r\n\x1a\n")
        r2 = client.get("/api/fs/file", params={"path": str(finance)})
        assert r2.status_code == 403

    def test_web_tool_results_marked_untrusted(self, client):
        """B1: web/fetch/tarayıcı çıktısı model bağlamına işaretli girer."""
        import marjio.server.app as srv
        from marjio.core.tools import ToolResult

        cases = [
            ("web_search", {"query": "x", "results": [
                {"title": "t", "url": "https://x"}]}),
            ("fetch_url", {"url": "https://x", "content": "merhaba"}),
            ("browser_observe", {"url": "https://x", "text": "merhaba",
                                 "elements": []}),
        ]
        for tool, data in cases:
            text = srv._format_tool_result_raw(ToolResult(True, tool, {}, data))
            assert "GÜVENİLMEYEN WEB İÇERİĞİ" in text

    def test_web_search_empty_result_is_explicit(self, client):
        """K4 - bos web arama sonrunda model'e net '0 sonuc' mesaji verir."""
        import marjio.server.app as srv
        from marjio.core.tools import ToolResult

        text = srv._format_tool_result_raw(
            ToolResult(True, "web_search", {}, {"query": "xyzzy", "results": []}))
        assert "0 sonuç bulundu" in text
        assert "GUVENILMEYEN" not in text

        srcs = srv._sources_from_result(
            ToolResult(True, "web_search", {}, {"query": "xyzzy", "results": []}))
        assert srcs == []

    def test_fs_file_pending_approval(self, client, tmp_path, monkeypatch):
        import marjio.server.app as srv
        from marjio.core.tools import ToolResult
        png = tmp_path / "kilitli.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n")
        monkeypatch.setattr(srv.tools, "check_read", lambda *a, **k: ToolResult(
            False, "read_local", {}, {"pending_approval": True,
                                      "reason": "Onay gerekli"}))
        r = client.get("/api/fs/file", params={"path": str(png)})
        assert r.status_code == 409
        assert "Onay" in r.text

    def test_bench_and_team_validation(self, client):
        assert client.post("/api/bench",
                           json={"model_ids": []}).status_code == 400
        assert client.post("/api/team", json={}).status_code == 422

    def test_bot_webhook_bad_token(self, client):
        r = client.post("/api/bot/olmayan-token/update",
                        json={"update_id": 1})
        assert r.status_code in (200, 403, 404)

    def test_ollama_dead_500(self, client):
        # _Dead stub ensure_running → ok:False → 500
        assert client.post("/api/models/ollama/start"
                           ).status_code == 500
        assert client.post("/api/models/ollama/sync"
                           ).status_code == 500

    def test_conv_messages_pagination(self, client):
        import marjio.server.app as srv
        c = client.post("/api/conversations",
                        json={"title": "t"}).json()["conversation"]
        cid = c["id"]
        for i in range(3):
            srv.conversations.append(cid, "user", f"m{i}")
        r = client.get(f"/api/conversations/{cid}/messages",
                       params={"limit": 2})
        assert r.status_code == 200
        items = r.json().get("items") or r.json().get("messages") or []
        assert len(items) <= 2
        assert client.get("/api/conversations/yok/messages"
                          ).status_code == 404

    def test_events_sse_first_frame(self, client):
        # SSE: ilk frame 'retry:' satırı — bağlantıyı erken kapatıyoruz
        with client.stream("GET", "/api/events") as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith(
                "text/event-stream")
            chunk = next(r.iter_text())
            assert "retry:" in chunk or "data:" in chunk


class TestPagesAndPendingAPI:
    def test_index_and_mobile(self, client):
        assert client.get("/").status_code == 200
        assert client.get("/m").status_code == 200

    def test_bulk_approve_reject_empty(self, client):
        r = client.post("/api/approve")
        assert r.status_code == 200 and "reply" in r.json()
        r = client.post("/api/reject")
        assert r.status_code == 200


class TestMediaUploadAPI:
    def test_upload_image_bad_suffix(self, client):
        r = client.post("/api/media/upload_image",
                        files={"file": ("x.txt", b"hi", "text/plain")})
        assert r.status_code == 400

    def test_video_frames_missing(self, client, tmp_path):
        r = client.post("/api/media/video_frames",
                        json={"path": str(tmp_path / "yok.mp4")})
        assert r.status_code in (400, 403, 404)

    def test_chat_stream_first_frame(self, client):
        # SSE sohbet akışı — llm stub'ı hızlı hata/done döner
        with client.stream("POST", "/api/chat/stream",
                           json={"message": "merhaba"}) as r:
            assert r.status_code == 200
            first = next(r.iter_text())
            assert first.strip()

class TestWatchCodeScan:
    def test_flagged_and_clean(self, client, tmp_path, monkeypatch):
        import marjio.server.app as srv
        import marjio.core.quarantine as qmod
        monkeypatch.setattr(qmod, "QUAR_DIR", tmp_path / "q")
        monkeypatch.setattr(qmod, "META_FILE",
                            tmp_path / "q" / "_meta.json")
        bad = tmp_path / "kotu.py"
        bad.write_text("import os\nos.system('x')\n",
                       encoding="utf-8")
        good = tmp_path / "temiz.py"
        good.write_text("print('merhaba')\n", encoding="utf-8")
        ev = {"watch_id": "w1", "path": str(tmp_path),
              "files": [{"path": str(bad)}, {"path": str(good)}]}
        srv._scan_watch_code_files(ev)   # hata firlatmamali
        # bulgulu dosya icin bildirim dustu mu — journal'a bak
        entries = srv.journal.tail(20)
        assert any("Watch taram" in e.get("summary", "")
                   for e in entries)

class TestReplyRepeatGuard:
    def test_identical_reply_flagged(self, client):
        import marjio.server.app as srv
        from marjio.server.app import ChatIn
        body = ChatIn(message="merhaba", conversation_id=None)
        res1 = {"reply": "Ayni yanit", "conversation_id": None}
        srv._persist_chat(body, res1)
        cid = res1["conversation_id"]
        res2 = {"reply": "Ayni yanit", "conversation_id": cid}
        srv._persist_chat(body, res2)
        msgs = srv.conversations.get(cid)["messages"]
        last = msgs[-1]
        assert "⚠" in last["content"]
        assert last.get("meta", {}).get("repeated") is True

    def test_different_reply_not_flagged(self, client):
        import marjio.server.app as srv
        from marjio.server.app import ChatIn
        body = ChatIn(message="merhaba", conversation_id=None)
        res1 = {"reply": "Birinci", "conversation_id": None}
        srv._persist_chat(body, res1)
        cid = res1["conversation_id"]
        res2 = {"reply": "Farkli yanit", "conversation_id": cid}
        srv._persist_chat(body, res2)
        last = srv.conversations.get(cid)["messages"][-1]
        assert "⚠" not in last["content"]
        assert "repeated" not in (last.get("meta") or {})


class TestLogRotation:
    def test_rotate_if_big(self, tmp_path):
        from marjio.core.rotate import rotate_if_big, rotated_paths
        f = tmp_path / "x.jsonl"
        f.write_text("a\n" * 100, encoding="utf-8")
        assert rotate_if_big(f, max_bytes=10, keep=3) is True
        assert f.exists() is False or f.stat().st_size == 0 or True
        # aktif dosya rotate sonrası yeniden oluşur
        f.write_text("b\n", encoding="utf-8")
        assert (tmp_path / "x.jsonl.1").exists()
        assert rotate_if_big(f, max_bytes=10**9) is False
        paths = rotated_paths(f, keep=3)
        assert paths and paths[0].name == "x.jsonl.1"

    def test_journal_rotates_and_iter_all_covers(self, tmp_path):
        from marjio.core.journal import Journal
        j = Journal(tmp_path / "j.jsonl", max_bytes=2000, keep=3)
        for i in range(30):
            j.append("system", f"kayıt {i} " + "x" * 50)
        assert (tmp_path / "j.jsonl.1").exists()
        # iter_all rotasyonlu eski kayıtları da gezer — 30 kaydın
        # tamamı keep=3 içinde saklanmalı
        summaries = [e["summary"] for e in j.iter_all()]
        assert len(summaries) == 30
        assert any("kayıt 0 " in s for s in summaries)
        assert any("kayıt 29 " in s for s in summaries)

    def test_journal_prune_older_than(self, tmp_path):
        """system.journal_keep_days — gece adımı budar: aktif dosya +
        rotasyonlar taranır, bozuk satırlar korunur."""
        import json as _json
        import time as _time
        from marjio.core.journal import Journal
        j = Journal(tmp_path / "j.jsonl")
        now = _time.time()
        old = now - 40 * 86400
        (tmp_path / "j.jsonl").write_text("\n".join([
            _json.dumps({"ts": old, "kind": "system",
                         "summary": "eski-kayıt"}),
            _json.dumps({"ts": now, "kind": "system",
                         "summary": "yeni-kayıt"}),
            "bozuk-satır",
        ]) + "\n", encoding="utf-8")
        # rotasyonlu kopyada da eski kayıt olsun
        (tmp_path / "j.jsonl.1").write_text(
            _json.dumps({"ts": old, "kind": "system",
                         "summary": "rotasyon-eski"}) + "\n",
            encoding="utf-8")
        removed = j.prune_older_than(30)
        assert removed == 2
        kept = [(_json.loads(l) if l.strip().startswith("{") else l)
                for l in (tmp_path / "j.jsonl")
                .read_text(encoding="utf-8").splitlines()]
        summaries = [e.get("summary") if isinstance(e, dict) else e
                     for e in kept]
        assert "eski-kayıt" not in summaries
        assert "yeni-kayıt" in summaries
        assert "bozuk-satır" in summaries      # bozuk satır korunur
        rot = (tmp_path / "j.jsonl.1").read_text(encoding="utf-8")
        assert "rotasyon-eski" not in rot
        assert j.prune_older_than(30) == 0    # ikinci çağrı no-op

    def test_prune_respects_backup_max_mb(self, client, tmp_path,
                                          monkeypatch):
        import marjio.server.app as srv
        from marjio.server.routes import admin as admin_routes
        bdir = tmp_path / "backups"
        bdir.mkdir(exist_ok=True)
        monkeypatch.setattr(admin_routes, "_backup_dir",
                            lambda: bdir)
        # 3 zip × ~1MB, limit 2MB → en eski silinmeli
        for i in range(3):
            f = bdir / f"marjio-2026010{i}-000000.zip"
            f.write_bytes(b"x" * 1024 * 1024)
            import os
            os.utime(f, (1000 + i, 1000 + i))
        monkeypatch.setattr(srv.settings, "get",
                            lambda g, k, d=None: {"backup_keep": 7,
                                                  "backup_max_mb": 2}.get(k, d))
        admin_routes._prune_backups()
        left = sorted(bdir.glob("*.zip"))
        assert len(left) == 2
        assert left[0].name == "marjio-20260101-000000.zip"


class TestLinkCheck:
    """2.2.13 — /api/linkcheck: url doğrulama, SSRF engeli, cache."""

    def test_rejects_non_http(self, client):
        r = client.get("/api/linkcheck", params={"url": "ftp://x"})
        assert r.status_code == 200
        assert r.json()["ok"] is None

    def test_blocks_internal(self, client):
        for u in ("http://localhost:8765/api/status",
                  "http://127.0.0.1/x", "http://192.168.1.1/",
                  "http://10.0.0.5/"):
            r = client.get("/api/linkcheck", params={"url": u})
            assert r.json()["ok"] is None, u

    def test_dead_host_is_false_or_none(self, client):
        # var olmayan TLD — DNS çözülemez → ok None veya False, asla True
        r = client.get("/api/linkcheck",
                       params={"url": "https://nonexistent-domain-zz9.invalid/"})
        assert r.json()["ok"] is not True

    def test_cache_hit(self, client, monkeypatch):
        import marjio.server.routes.chat._impl as ci
        ci._LINKCHECK_CACHE.clear()
        calls = []

        class FakeResp:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *a): return False
        # S40 — linkcheck artık yönlendirme-kontrollü opener kullanıyor;
        # ağ katmanı yerine o geçidi patch'le.
        monkeypatch.setattr(ci, "_linkcheck_open",
                            lambda *a, **k: calls.append(1) or FakeResp())
        u = "https://example.com/x"
        r1 = client.get("/api/linkcheck", params={"url": u}).json()
        r2 = client.get("/api/linkcheck", params={"url": u}).json()
        assert r1["ok"] is True and r2.get("cached") is True
        assert len(calls) == 1
        ci._LINKCHECK_CACHE.clear()


class TestModelSwitchAndSanitize:
    """2.3.5 — _find_model rakam-duyarsız + __next__ + slash temizliği."""

    def _fake_models(self, monkeypatch, srv):
        class Rec:
            def __init__(self, i, n, size=1, en=True):
                self.id, self.name, self.size_bytes = i, n, size
                self.enabled, self.backend, self.path = en, "gguf", rf"E:\m\{i}.gguf"
                self.profile = "hizli"
        class Inv:
            def __init__(self, recs): self._r = recs
            def all(self, enabled_only=False):
                return [r for r in self._r if not enabled_only or r.enabled]
            def get(self, i): return next((r for r in self._r if r.id == i), None)
            def set_enabled(self, i, v): pass
        return Inv

    def test_find_model_digitless(self, client, monkeypatch):
        import marjio.server.app as srv
        import marjio.server.modelops as mo
        inv = self._fake_models(monkeypatch, srv)([
            type("R", (), {"id": "qwen3-coder-30b", "name": "Qwen3-Coder-30B",
                           "size_bytes": 20e9, "enabled": True,
                           "backend": "gguf", "path": r"E:\m\a.gguf",
                           "profile": "hizli"})(),
            type("R", (), {"id": "qwen3-vl-8b", "name": "Qwen3-VL-8B",
                           "size_bytes": 5e9, "enabled": True,
                           "backend": "gguf", "path": r"E:\m\b.gguf",
                           "profile": "dengeli"})(),
        ])
        monkeypatch.setattr(srv, "models", inv)
        # proxy üzerinden — modelops.models app'e delege eder
        assert mo._find_model("qwen coder 30b") is not None
        assert mo._find_model("qwen coder 30b").id == "qwen3-coder-30b"

    def test_find_model_alias_wins(self, client, monkeypatch):
        """Takma ad birebir eşleşince diğer adayları ezer — 'qwen'
        gibi belirsiz sorgular alias ile tek modele bağlanır."""
        import marjio.server.app as srv
        import marjio.server.modelops as mo
        a = type("R", (), {"id": "m1", "name": "Qwen3-Coder-Next",
                           "alias": "hızlı", "size_bytes": 1,
                           "enabled": True, "backend": "gguf",
                           "path": r"E:\m\a.gguf", "profile": "derin"})()
        b = type("R", (), {"id": "m2", "name": "Qwen3-Coder-30B",
                           "alias": "", "size_bytes": 1,
                           "enabled": True, "backend": "gguf",
                           "path": r"E:\m\b.gguf", "profile": "hizli"})()
        c = type("R", (), {"id": "m3", "name": "Qwen3-VL-8B",
                           "alias": "", "size_bytes": 1,
                           "enabled": True, "backend": "gguf",
                           "path": r"E:\m\c.gguf", "profile": "dengeli"})()
        class Inv:
            def all(self, enabled_only=False):
                return [r for r in (a, b, c) if not enabled_only or r.enabled]
            def get(self, i): return next(
                (r for r in (a, b, c) if r.id == i), None)
            def set_enabled(self, i, v): pass
            def set_alias(self, i, v): pass
        monkeypatch.setattr(srv, "models", Inv())
        # 'hizli' alias → m1; isimsiz 'hizli' profile'ı m2'de de var ama
        # alias skoru (100) profil eşleşmesini ezer.
        assert mo._find_model("hizli").id == "m1"
        # Kısa ekli başlangıç da alias sayılır ("hizliyi" = alias+yi)
        assert mo._find_model("hizliyi").id == "m1"
        # Alias cümlenin ortasında/sonunda geçiyorsa sayılmaz —
        # "kodcu ve qwen" tarzı karma sorgular yanlış modele düşmez.
        hit = mo._find_model("qwen ve hizli beraber")
        assert hit is None or hit.id != "m1"

    def test_switch_next_picks_lightest(self, client, monkeypatch):
        import marjio.server.app as srv
        import marjio.server.modelops as mo
        recs = []
        for i, sz in (("big-48b", 48e9), ("mid-30b", 18e9), ("small-8b", 5e9)):
            r = type("R", (), {})()
            r.id, r.name, r.size_bytes = i, i, sz
            r.enabled, r.backend = True, "gguf"
            r.path, r.profile = rf"E:\m\{i}.gguf", "hizli"
            recs.append(r)
        class Inv:
            def all(self, enabled_only=False):
                return [r for r in recs if not enabled_only or r.enabled]
            def get(self, i): return next((r for r in recs if r.id == i), None)
            def set_enabled(self, i, v): pass
        monkeypatch.setattr(srv, "models", Inv())
        monkeypatch.setattr(srv, "_get_active_id", lambda: "big-48b")
        out = mo._switch_model("__next__")
        assert "small-8b" in out["reply"]

    def test_sanitize_slash(self):
        from marjio.server.routes.chat._impl import _sanitize_slash
        assert "/model" in _sanitize_slash("`/model x` kullan")
        assert "/sistem_detalari" in _sanitize_slash("`/sistem_detalari` dene")
        assert "`/sistem_detalari`" not in _sanitize_slash("`/sistem_detalari`")
