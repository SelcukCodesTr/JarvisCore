"""v2.2.9 — discovery/capability_install kapsaması.

Endpoint testleri + _install_candidate strateji birim testleri.
Store'lar tmp_path'e izole edilir (client fixture'ının ilgili kısmı).
"""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from marjio.core.journal import Journal
    from marjio.server import app as srv
    j = Journal(tmp_path / "journal.jsonl")
    monkeypatch.setattr(srv, "journal", j)
    monkeypatch.setattr(srv.tools, "journal", j)
    monkeypatch.setattr(srv.quarantine, "journal", j)
    from marjio.core.reminders import ReminderStore
    monkeypatch.setattr(srv, "reminders",
                        ReminderStore(tmp_path / "reminders.json"))
    import marjio.core.tooldiscovery as td
    import marjio.core.customtools as ct
    from marjio.core import jobs
    from marjio.core.mcp import mcp as _mcp
    monkeypatch.setattr(td, "STORE", tmp_path / "tool_candidates.json")
    monkeypatch.setattr(ct, "STORE", tmp_path / "ct.json")
    monkeypatch.setattr(_mcp, "path", tmp_path / "mcp_servers.json")
    monkeypatch.setattr(jobs, "JOBS_FILE", tmp_path / "jobs.json")
    return TestClient(srv.app)


class TestDiscoveryEndpoints:
    def test_capability_search(self, client, monkeypatch):
        from marjio.core import capabilitysearch
        monkeypatch.setattr(capabilitysearch, "search",
                            lambda q: {"q": q, "groups": {"pkg": []}})
        r = client.get("/api/capability/search", params={"q": "pdf"})
        assert r.status_code == 200 and r.json()["q"] == "pdf"

    def test_discover_query_repo_and_errors(self, client, monkeypatch):
        import marjio.core.tooldiscovery as td
        monkeypatch.setattr(td, "discover",
                            lambda q: [{"id": "c1", "name": "x"}])
        r = client.post("/api/tools/discover", json={"query": "pdf"})
        assert r.json()["count"] == 1
        monkeypatch.setattr(td, "add_repo",
                            lambda repo: {"id": "r1", "name": repo})
        r = client.post("/api/tools/discover", json={"repo": "o/n"})
        assert r.json()["items"][0]["name"] == "o/n"
        assert client.post("/api/tools/discover",
                           json={}).status_code == 400
        monkeypatch.setattr(td, "add_repo", lambda repo: None)
        assert client.post("/api/tools/discover",
                           json={"repo": "bad"}).status_code == 400

    def test_candidates_list_decision(self, client, monkeypatch):
        import marjio.core.tooldiscovery as td
        monkeypatch.setattr(td, "discover",
                            lambda q: [{"id": "c1", "name": "x"}])
        c = td.add_package("paket-x", "pkg", "desc", "", "")
        r = client.get("/api/tools/candidates")
        assert any(i["id"] == c["id"] for i in r.json()["items"])
        r = client.post(f"/api/tools/candidates/{c['id']}/decision",
                        json={"approve": False})
        assert r.status_code == 200 and r.json()["ok"]
        assert client.post("/api/tools/candidates/yok/decision",
                           json={"approve": True}).status_code == 404
        # approve → gerçek jobs.start thread'i _install_candidate'ı
        # çalıştırır; stratejiyi stub'layıp thread'in bitmesini bekle.
        import marjio.server.routes.discovery as disc
        monkeypatch.setattr(disc, "_install_candidate",
                            lambda cc: True)
        r = client.post(f"/api/tools/candidates/{c['id']}/decision",
                        json={"approve": True})
        assert r.status_code == 200 and r.json()["installing"]

    def test_candidate_readme_and_delete(self, client, monkeypatch):
        import marjio.core.tooldiscovery as td
        monkeypatch.setattr(td, "fetch_readme",
                            lambda c: {"ok": True, "readme": "# hi"})
        c = td.add_package("paket-y", "pkg", "", "", "")
        r = client.get(f"/api/tools/candidates/{c['id']}/readme")
        assert r.status_code == 200 and r.json()["readme"] == "# hi"
        assert client.get("/api/tools/candidates/yok/readme"
                          ).status_code == 404
        assert client.delete(
            f"/api/tools/candidates/{c['id']}").status_code == 200
        assert client.delete(
            f"/api/tools/candidates/{c['id']}").status_code == 404

    def test_capability_readme(self, client, monkeypatch):
        import marjio.core.tooldiscovery as td
        monkeypatch.setattr(td, "fetch_readme",
                            lambda c: {"ok": True, "readme": "rm"})
        r = client.get("/api/capability/readme",
                       params={"repo": "owner/name"})
        assert r.status_code == 200
        assert client.get("/api/capability/readme",
                          params={"repo": "bad repo!"}
                          ).status_code == 400
        monkeypatch.setattr(td, "fetch_readme",
                            lambda c: {"ok": False, "error": "yok"})
        assert client.get("/api/capability/readme",
                          params={"repo": "o/n"}).status_code == 404


class TestCapabilityInstall:
    def test_system_validation(self, client, monkeypatch):
        from marjio.core import jobs
        monkeypatch.setattr(jobs, "start", lambda *a, **k: "jid")
        assert client.post("/api/capability/install", json={
            "type": "system", "item": {"winget_id": "bad id!"}}
        ).status_code == 400
        r = client.post("/api/capability/install", json={
            "type": "system",
            "item": {"winget_id": "OpenJS.NodeJS.LTS", "name": "Node"}})
        assert r.status_code == 200 and r.json()["installing"]
        assert client.post("/api/capability/install",
                           json={"type": "yok"}).status_code == 400

    def test_mcp_parse(self, client):
        r = client.post("/api/capability/install", json={
            "type": "mcp",
            "item": {"name": "srv-x",
                     "install_hint": "npx -y @scope/pkg-mcp"}})
        assert r.status_code == 200 and r.json()["installed"]
        r = client.post("/api/capability/install", json={
            "type": "mcp", "item": {"name": "x", "install_hint": "???"}})
        assert r.status_code == 400

    def test_skill(self, client, monkeypatch):
        from marjio.core import skillpacks
        monkeypatch.setattr(skillpacks, "install_from_github",
                            lambda ref: {"name": "pack", "ref": ref})
        r = client.post("/api/capability/install", json={
            "type": "skill", "item": {"ref": "owner/repo"}})
        assert r.status_code == 200 and r.json()["installed"]
        assert client.post("/api/capability/install", json={
            "type": "skill", "item": {}}).status_code == 400

        def _boom(ref):
            raise ValueError("kotu ref")
        monkeypatch.setattr(skillpacks, "install_from_github", _boom)
        assert client.post("/api/capability/install", json={
            "type": "skill", "item": {"ref": "x"}}).status_code == 400

    def test_package_and_repo(self, client, monkeypatch):
        import marjio.core.tooldiscovery as td
        from marjio.core import jobs
        started = []
        monkeypatch.setattr(jobs, "start",
                            lambda *a, **k: started.append(a) or "jid")
        monkeypatch.setattr(td, "add_package",
                            lambda *a: {"id": "p1", "name": "pak",
                                        "status": "pending"})
        r = client.post("/api/capability/install", json={
            "type": "package",
            "item": {"name": "pak", "ecosystem": "pkg"}})
        assert r.status_code == 200 and r.json()["installing"]
        assert started
        monkeypatch.setattr(td, "add_repo",
                            lambda n: {"id": "r1", "name": n,
                                       "status": "pending"})
        r = client.post("/api/capability/install", json={
            "type": "repo", "item": {"name": "owner/repo"}})
        assert r.status_code == 200
        monkeypatch.setattr(td, "add_repo",
                            lambda n: {"id": "r2", "name": n,
                                       "status": "rejected"})
        assert client.post("/api/capability/install", json={
            "type": "repo", "item": {"name": "o/r"}}).status_code == 400
        monkeypatch.setattr(td, "add_repo", lambda n: None)
        assert client.post("/api/capability/install", json={
            "type": "repo", "item": {"name": "o/r"}}).status_code == 400


class TestInstallCandidate:
    """_install_candidate strateji birim testleri — subprocess stub'lı."""

    @pytest.fixture()
    def disc(self):
        import marjio.server.routes.discovery as d
        return d

    class _Proc:
        def __init__(self, rc=0, out="", err=""):
            self.returncode, self.stdout, self.stderr = rc, out, err

    def _fake_subp(self, monkeypatch, disc, results=None):
        import subprocess as _sp
        import types
        calls = []
        results = results or {}

        def fake_run(cmd, **kw):
            calls.append(cmd)
            key = " ".join(str(c) for c in cmd)
            for pat, res in results.items():
                if pat in key:
                    if isinstance(res, Exception):
                        raise res
                    return res
            return self._Proc(0, "ok")
        monkeypatch.setattr(
            disc, "subprocess",
            types.SimpleNamespace(run=fake_run,
                                  TimeoutExpired=_sp.TimeoutExpired,
                                  CREATE_NO_WINDOW=0))
        return calls

    def test_pypi_pipx_flow(self, client, monkeypatch, disc):
        calls = self._fake_subp(monkeypatch, disc)
        c = {"id": "pc1", "name": "paketim", "source": "pypi",
             "install_hint": ""}
        assert disc._install_candidate(c) is True
        joined = [" ".join(map(str, x)) for x in calls]
        assert any("pipx" in j and "install" in j for j in joined)
        assert any("pipx" in j and "--version" in j for j in joined)

    def test_github_git_spec(self, client, monkeypatch, disc):
        calls = self._fake_subp(monkeypatch, disc)
        c = {"id": "gc1", "name": "gh-pkg", "source": "github",
             "url": "https://github.com/o/r", "install_hint": "pipx"}
        assert disc._install_candidate(c) is True
        joined = [" ".join(map(str, x)) for x in calls]
        assert any("git+https://github.com/o/r" in j for j in joined)

    def test_pipx_missing_fails(self, client, monkeypatch, disc):
        import subprocess as _sp
        import types

        def fake_run(cmd, **kw):
            key = " ".join(map(str, cmd))
            if "pipx" in key and "--version" in key:
                return self._Proc(1)
            if "pip" in key and "install" in key:
                return self._Proc(1, "", "pip hatasi")
            return self._Proc(0)
        monkeypatch.setattr(
            disc, "subprocess",
            types.SimpleNamespace(run=fake_run,
                                  TimeoutExpired=_sp.TimeoutExpired,
                                  CREATE_NO_WINDOW=0))
        c = {"id": "pf1", "name": "x", "source": "pypi",
             "install_hint": ""}
        assert disc._install_candidate(c) is False

    def test_pipx_spec_fallback(self, client, monkeypatch, disc):
        calls = self._fake_subp(
            monkeypatch, disc,
            {"git+https": self._Proc(1, "", "git hatasi")})
        c = {"id": "fb1", "name": "ghpkg", "source": "github",
             "url": "https://github.com/o/r", "install_hint": "pipx"}
        assert disc._install_candidate(c) is True
        joined = [" ".join(map(str, x)) for x in calls]
        assert sum("pipx" in j and "install" in j for j in joined) >= 2

    def test_npm_node_present(self, client, monkeypatch, disc):
        monkeypatch.setattr(disc, "_node_available", lambda: True)
        import marjio.core.mcp as _m
        monkeypatch.setattr(_m, "_find_node", lambda: None)
        c = {"id": "np1", "name": "npm-pkg", "source": "npm",
             "install_hint": "npm install npm-pkg"}
        assert disc._install_candidate(c) is True

    def test_npm_node_missing_winget(self, client, monkeypatch, disc):
        monkeypatch.setattr(disc, "_node_available", lambda: False)
        winget_calls = []
        monkeypatch.setattr(
            disc, "_winget_install",
            lambda wid, label: winget_calls.append(wid) or (True, "ok"))
        monkeypatch.setattr(disc, "_refresh_path", lambda: None)
        import marjio.core.mcp as _m
        monkeypatch.setattr(_m, "_find_node", lambda: None)
        c = {"id": "np2", "name": "npm-pkg2", "source": "npm",
             "install_hint": ""}
        assert disc._install_candidate(c) is True
        assert "OpenJS.NodeJS.LTS" in winget_calls

    def test_npm_winget_fails(self, client, monkeypatch, disc):
        monkeypatch.setattr(disc, "_node_available", lambda: False)
        monkeypatch.setattr(disc, "_winget_install",
                            lambda wid, label: (False, "winget yok"))
        c = {"id": "np3", "name": "npm-pkg3", "source": "npm",
             "install_hint": ""}
        assert disc._install_candidate(c) is False

    def test_npx_hint(self, client, monkeypatch, disc):
        monkeypatch.setattr(disc, "_node_available", lambda: True)
        c = {"id": "nx1", "name": "x", "source": "other",
             "install_hint": "npx -y somepkg"}
        assert disc._install_candidate(c) is True

    def test_unsupported(self, client, disc):
        c = {"id": "un1", "name": "x", "source": "other",
             "install_hint": "manuel kur"}
        assert disc._install_candidate(c) is False

    def test_timeout(self, client, monkeypatch, disc):
        import subprocess as _sp
        import types

        def fake_run(cmd, **kw):
            raise _sp.TimeoutExpired(cmd, 1)
        monkeypatch.setattr(
            disc, "subprocess",
            types.SimpleNamespace(run=fake_run,
                                  TimeoutExpired=_sp.TimeoutExpired,
                                  CREATE_NO_WINDOW=0))
        c = {"id": "to1", "name": "x", "source": "pypi",
             "install_hint": ""}
        assert disc._install_candidate(c) is False


class TestStatusDomainCoverage:
    """v2.2.9 — status domain GET uçları + winget/runtime işçileri."""

    @pytest.fixture()
    def disc(self):
        import marjio.server.routes.discovery as d
        return d

    class _Proc:
        def __init__(self, rc=0, out="", err=""):
            self.returncode, self.stdout, self.stderr = rc, out, err

    def test_persona(self, client):
        r = client.get("/api/persona")
        assert r.status_code == 200
        data = r.json()
        assert "marjio" in data and "user" in data

    def test_proactive(self, client):
        r = client.get("/api/proactive")
        assert r.status_code == 200
        assert "items" in r.json() and "count" in r.json()

    def test_self_improve_history(self, client):
        r = client.get("/api/self-improve")
        assert r.status_code == 200 and "items" in r.json()
        r = client.get("/api/self-improve", params={"limit": 2})
        assert r.status_code == 200

    def test_gpu_stats(self, client):
        r = client.get("/api/gpu")
        assert r.status_code == 200
        data = r.json()
        # loadwatch state veya nvidia-smi çıktısı — dict dönmeli
        assert isinstance(data, dict)

    def test_codegraph_bad_path(self, client):
        r = client.get("/api/codegraph", params={"path": "/nonexistent/x"})
        assert r.status_code in (400, 403)

    def test_codegraph_small_file(self, client, tmp_path):
        f = tmp_path / "mod_a.py"
        f.write_text("import os\n", encoding="utf-8")
        r = client.get("/api/codegraph", params={"path": str(tmp_path)})
        # politika izin verirse 200, vermezse 403 — shape kontrolü
        assert r.status_code in (200, 400, 403)

    def test_brief(self, client):
        r = client.get("/api/brief")
        assert r.status_code == 200
        assert "reply" in r.json() and "date" in r.json()

    def test_winget_install_paths(self, client, monkeypatch, disc):
        import subprocess as _sp
        import types
        # winget yok
        monkeypatch.setattr(disc.shutil, "which", lambda x: None)
        ok, tail = disc._winget_install("X.Y", "lbl")
        assert ok is False and "winget" in tail
        # winget var, başarı
        monkeypatch.setattr(disc.shutil, "which",
                            lambda x: "/usr/bin/winget" if x == "winget"
                            else None)
        monkeypatch.setattr(
            disc, "subprocess",
            types.SimpleNamespace(
                run=lambda *a, **k: self._Proc(0, "installed"),
                TimeoutExpired=_sp.TimeoutExpired, CREATE_NO_WINDOW=0))
        ok, tail = disc._winget_install("X.Y", "lbl")
        assert ok is True
        # timeout
        def _timeout(*a, **k):
            raise _sp.TimeoutExpired("winget", 900)
        monkeypatch.setattr(
            disc, "subprocess",
            types.SimpleNamespace(run=_timeout,
                                  TimeoutExpired=_sp.TimeoutExpired,
                                  CREATE_NO_WINDOW=0))
        ok, tail = disc._winget_install("X.Y", "lbl")
        assert ok is False and "zaman" in tail

    def test_system_install_worker(self, client, monkeypatch, disc):
        monkeypatch.setattr(disc, "_winget_install",
                            lambda wid, label: (True, "ok"))
        monkeypatch.setattr(disc, "_refresh_path", lambda: None)
        assert disc._system_install("OpenJS.NodeJS.LTS", "Node") is True
        monkeypatch.setattr(disc, "_winget_install",
                            lambda wid, label: (False, "hata"))
        assert disc._system_install("X.Y", "Bad") is False

    def test_install_with_runtime(self, client, monkeypatch, disc):
        # winget başarısız → False, _install_candidate çağrılmaz
        monkeypatch.setattr(disc, "_winget_install",
                            lambda wid, label: (False, "yok"))
        called = []
        monkeypatch.setattr(disc, "_install_candidate",
                            lambda c: called.append(c) or True)
        c = {"id": "rt1", "name": "npm-pkg", "source": "npm"}
        assert disc._install_with_runtime(c, "node.js") is False
        assert not called
        # winget başarılı → runtime kurulup aday kurulumuna geçer
        monkeypatch.setattr(disc, "_winget_install",
                            lambda wid, label: (True, "ok"))
        monkeypatch.setattr(disc, "_refresh_path", lambda: None)
        monkeypatch.setattr(
            disc.capabilitysearch if hasattr(disc, "capabilitysearch")
            else __import__("marjio.core.capabilitysearch",
                            fromlist=["x"]),
            "SYSTEM_TOOLS", {"node.js": {"winget": "OpenJS.NodeJS.LTS"}})
        assert disc._install_with_runtime(c, "node.js") is True
        assert called
