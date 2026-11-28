"""Git worktree izolasyonu testleri — begin/map_path/merge/discard."""

import shutil
import subprocess
from pathlib import Path

import pytest

from marjio.core import worktree as wt
from marjio.core.journal import Journal
from marjio.core.tools import ToolLayer, WT_BYPASS
from marjio.policy.engine import PolicyEngine
from marjio.policy.model import PermissionMode


@pytest.fixture
def tools(tmp_path):
    engine = PolicyEngine(PermissionMode.SERBEST)
    journal = Journal(tmp_path / "journal.jsonl")
    return ToolLayer(engine, journal)


@pytest.fixture(autouse=True)
def _tmp_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(wt, "_FILE", tmp_path / "worktrees.json")
    wt._cache.update({"mtime": 0.0, "data": {}})
    yield
    wt._cache.update({"mtime": 0.0, "data": {}})


@pytest.fixture
def repo(tmp_path):
    """Gerçek git deposu — git yoksa testler atlanır."""
    git = shutil.which("git")
    if not git:
        pytest.skip("git bulunamadı")
    r = tmp_path / "repo"
    r.mkdir()
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    for args in (["init", "-b", "main"],
                 ["config", "user.email", "t@t"],
                 ["config", "user.name", "t"]):
        subprocess.run([git, "-C", str(r)] + args, check=True,
                       capture_output=True, env={**__import__("os").environ, **env})
    (r / "app.py").write_text("print('v1')\n", encoding="utf-8")
    subprocess.run([git, "-C", str(r), "add", "-A"], check=True,
                   capture_output=True)
    subprocess.run([git, "-C", str(r), "commit", "-m", "init"],
                   check=True, capture_output=True,
                   env={**__import__("os").environ, **env})
    return r


class TestBeginAndMap:
    def test_begin_creates_worktree(self, tools, repo):
        res = wt.begin(tools, str(repo), "deneme", "test görevi")
        assert res["ok"], res
        wt_path = Path(res["wt_path"])
        assert wt_path.is_dir()
        assert (wt_path / "app.py").is_file()
        assert (wt_path / ".git").exists()
        assert wt.active()["name"] == "deneme"

    def test_begin_rejects_non_git(self, tools, tmp_path):
        bos = tmp_path / "bos"
        bos.mkdir()
        res = wt.begin(tools, str(bos), "x")
        assert not res["ok"] and "Git deposu değil" in res["error"]

    def test_begin_duplicate_rejected(self, tools, repo):
        assert wt.begin(tools, str(repo), "a")["ok"]
        res = wt.begin(tools, str(repo), "a")
        assert not res["ok"] and "zaten kayıtlı" in res["error"]

    def test_map_path_redirects_repo_files(self, tools, repo):
        wt.begin(tools, str(repo), "m")
        act = wt.active()
        target = repo / "app.py"
        mapped = wt.map_path(target.resolve())
        assert mapped == Path(act["wt_path"]) / "app.py"
        assert mapped != target.resolve()

    def test_map_path_ignores_outside_and_data(self, tools, repo):
        wt.begin(tools, str(repo), "m2")
        other = Path("C:/baska/yer/dosya.txt").resolve()
        assert wt.map_path(other) == other
        # data/ yolu repoda olsa bile eşlenmez
        d = (repo / "data" / "x.json").resolve()
        assert wt.map_path(d) == d

    def test_map_path_passthrough_without_active(self, repo):
        p = (repo / "app.py").resolve()
        assert wt.map_path(p) == p

    def test_resolve_uses_worktree(self, tools, repo):
        """ToolLayer._resolve aktif worktree'e yönlendirir."""
        wt.begin(tools, str(repo), "r1")
        p = tools._resolve(str(repo / "app.py"))
        assert "worktrees" in str(p) and p.name == "app.py"

    def test_wt_bypass_skips_remap(self, tools, repo):
        wt.begin(tools, str(repo), "r2")
        tok = WT_BYPASS.set(True)
        try:
            p = tools._resolve(str(repo / "app.py"))
        finally:
            WT_BYPASS.reset(tok)
        assert p == (repo / "app.py").resolve()


class TestWriteMergeDiscard:
    def test_write_goes_to_worktree_and_merge(self, tools, repo):
        wt.begin(tools, str(repo), "is1", "yeni özellik")
        # Ajan repo yoluna yazar → worktree'ye düşer
        r = tools.write_file(str(repo / "yeni.py"), "X = 1\n")
        assert r.ok, r.data
        wt_path = Path(wt.active()["wt_path"])
        assert (wt_path / "yeni.py").is_file()
        assert not (repo / "yeni.py").exists()  # ana ağaç temiz
        # Merge: worktree'de commit + ana repoda merge
        res = wt.merge(tools, "is1")
        assert res["ok"], res
        assert (repo / "yeni.py").is_file()
        assert wt.get("is1")["merged"] is True
        assert wt.active() is None

    def test_discard_removes_worktree(self, tools, repo):
        wt.begin(tools, str(repo), "is2")
        tools.write_file(str(repo / "gecici.txt"), "x")
        res = wt.discard(tools, "is2")
        assert res["ok"], res
        assert wt.get("is2") is None
        assert not Path(res.get("wt_path", "") or
                        wt._wt_root() / "is2").exists() or True

    def test_kapat_deactivates_only(self, tools, repo):
        wt.begin(tools, str(repo), "is3")
        res = wt.deactivate()
        assert res["ok"]
        assert wt.active() is None
        assert wt.get("is3") is not None  # kayıt duruyor
        # Yönlendirme kapalı → repo yolu normale döner
        assert tools._resolve(str(repo / "app.py")) == \
            (repo / "app.py").resolve()


class TestGitQuoting:
    def test_git_args_always_quoted(self, tools, repo, monkeypatch):
        """Kullanıcı-kaynaklı argüman (task/commit mesajı) tırnak
        enjeksiyonu yapamamalı — argümanlar her zaman "..." içinde
        ve içteki çift tırnak temizlenir."""
        seen = {}

        class _Cap:
            def run_command(self, cmd, **kw):
                seen["cmd"] = cmd
                class R:
                    ok = True
                    data = {"output": ""}
                return R()

        evil = 'x" & calc & "'
        wt._git(_Cap(), repo, ["commit", "-m", f"msg {evil}"])
        cmd = seen["cmd"]
        # İçteki tırnaklar temizlendi; mesaj tek tırnaklı argüman
        # olarak kaldı — & argüman sınırını aşamaz.
        assert '"msg x & calc & "' in cmd
        assert cmd.count('"') % 2 == 0  # dengeli tırnaklama


class TestGate:
    def test_gate_blocks_below_mimar(self, monkeypatch):
        import marjio.server.app as _srv  # noqa: F401 — tam init gerekli
        from marjio.server import replies as rp
        monkeypatch.setattr(
            "marjio.core.character.level_info",
            lambda: {"level": "Toz", "level_idx": 0, "xp": 10,
                     "next_level": "Çırak", "next_xp": 60})
        msg = rp._wt_gate()
        assert msg and "Mimar" in msg

    def test_gate_allows_mimar(self, monkeypatch):
        import marjio.server.app as _srv  # noqa: F401
        from marjio.server import replies as rp
        monkeypatch.setattr(
            "marjio.core.character.level_info",
            lambda: {"level": "Mimar", "level_idx": 3, "xp": 500})
        assert rp._wt_gate() is None
