"""Git worktree izolasyonu — büyük değişiklikleri ana ağaçtan ayırır.

Aktif worktree varken ``ToolLayer._resolve`` repo içi dosya
yollarını worktree köküne eşler; ajan diff'leri ana çalışma
ağacını kirletmez, merge kullanıcı onayıyla geri alınır.

- Kayıt: ``data/worktrees.json`` (ad → repo/wt_path/branch/active)
- Worktree dizinleri: ``data/worktrees/<ad>/`` — repo DIŞINDA
  (yedek ``_BACKUP_SKIP`` ile atlanır, .gitignore'a dokunulmaz)
- Git yazma işlemleri ``tools.run_command`` üzerinden → RUN_COMMAND
  politika kapısı + onay kuyruğu aynen çalışır. ``WT_BYPASS``
  contextvar'ı worktree yönetim komutlarının kendisinin remap'e
  takılmasını önler.
- ``/wt`` slash komutları ``replies._wt_reply`` üzerinden; özellik
  Mimar+ karakter seviyesinde açılır (ROADMAP iş akışı disiplini).
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

_lock = threading.RLock()
_FILE: Path | None = None
_cache: dict[str, Any] = {"mtime": 0.0, "data": {}}


def _path() -> Path:
    global _FILE
    if _FILE is None:
        try:
            from marjio.server import app as _srv  # noqa: PLC0415
            _FILE = _srv.DATA / "worktrees.json"
        except Exception:  # noqa: BLE001 — core bağımsız kullanım
            _FILE = Path("data/worktrees.json")
    return _FILE


def _wt_root() -> Path:
    return _path().parent / "worktrees"


def _load() -> dict[str, Any]:
    p = _path()
    try:
        mt = p.stat().st_mtime
    except OSError:
        mt = 0.0
    if mt != _cache["mtime"]:
        try:
            _cache["data"] = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — bozuk kayıt → boş başla
            _cache["data"] = {}
        _cache["mtime"] = mt
    return dict(_cache["data"])


def _save(d: dict[str, Any]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(p)
    _cache["data"] = d
    _cache["mtime"] = p.stat().st_mtime


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", (name or "").lower()).strip("-")
    return s[:40] or f"wt-{int(time.time())}"


def list_all() -> list[dict[str, Any]]:
    return [{"name": k, **v} for k, v in _load().items()]


def get(name: str) -> dict[str, Any] | None:
    e = _load().get(_slug(name))
    return {"name": _slug(name), **e} if e else None


def active() -> dict[str, Any] | None:
    for k, v in _load().items():
        if v.get("active") and not v.get("merged"):
            return {"name": k, **v}
    return None


def _set_active(name: str | None) -> None:
    with _lock:
        d = _load()
        for k, v in d.items():
            v["active"] = (k == name)
        _save(d)


def _git_exe() -> str:
    from marjio.core.tools import _git_exe as _ge  # noqa: PLC0415
    return _ge() or "git"


def _git(tools: Any, repo: Path, args: list[str],
         timeout: int = 60) -> Any:
    """RUN_COMMAND politikasıyla git çalıştırır; WT_BYPASS ile
    yol eşlemesini atlar (yönetim komutları ana repo'da kalır)."""
    from marjio.core import tools as _tools_mod  # noqa: PLC0415
    git = _git_exe()
    g = f'"{git}"' if " " in git else git
    # Argümanlar her zaman tırnaklanır ve içteki " temizlenir —
    # task/commit mesajı gibi kullanıcı-kaynaklı metinler cmd.exe
    # tırnaklamasını kırıp komut enjeksiyonu yapamasın.
    def _q(a: str) -> str:
        return '"' + str(a).replace('"', "") + '"'
    cmd = f"{g} -C {_q(repo)} " + " ".join(_q(a) for a in args)
    tok = _tools_mod.WT_BYPASS.set(True)
    try:
        return tools.run_command(cmd, timeout=timeout)
    finally:
        _tools_mod.WT_BYPASS.reset(tok)


def _pending(res: Any) -> bool:
    return bool((res.data or {}).get("pending_approval"))


def _is_git_repo(tools: Any, repo: Path) -> bool:
    r = _git(tools, repo, ["rev-parse", "--git-dir"], timeout=15)
    return bool(r.ok)


def begin(tools: Any, repo: str, name: str, task: str = "") -> dict[str, Any]:
    """Yeni worktree açar ve aktif yapar. Döner: {ok, name, wt_path,
    branch} veya {ok:False, error} / {pending_approval:True,...}."""
    repo_p = Path(repo).expanduser().resolve()
    if not repo_p.is_dir():
        return {"ok": False, "error": f"Klasör yok: {repo_p}"}
    if not _is_git_repo(tools, repo_p):
        return {"ok": False,
                "error": f"Git deposu değil: {repo_p}"}
    slug = _slug(name or task)
    with _lock:
        d = _load()
        if slug in d and not d[slug].get("merged"):
            return {"ok": False,
                    "error": f"`{slug}` zaten kayıtlı — /wt liste"}
        wt = _wt_root() / slug
        if wt.exists():
            return {"ok": False,
                    "error": f"Dizin dolu: {wt} — /wt iptal {slug}"}
        branch = f"marjio/{slug}"
        res = _git(tools, repo_p,
                   ["worktree", "add", str(wt), "-b", branch])
        if _pending(res):
            return {"ok": False, "pending_approval": True,
                    "tool": "run_command", "command": res.data.get(
                        "command", ""),
                    "reason": res.data.get("reason"),
                    "hint": "Worktree oluşturma onay bekliyor — "
                            "/onay ile onaylayın."}
        if not res.ok:
            return {"ok": False,
                    "error": (res.data.get("output")
                              or res.data.get("error")
                              or "git worktree add başarısız")[:400]}
        for k, v in d.items():
            v["active"] = False
        d[slug] = {"repo": str(repo_p), "wt_path": str(wt),
                   "branch": branch, "task": (task or "")[:200],
                   "created": time.time(), "active": True,
                   "merged": False}
        _save(d)
    try:
        from marjio.core import character as _ch  # noqa: PLC0415
        _ch.achieve("first_worktree", label=slug)
    except Exception:  # noqa: BLE001 — rozet hatası işi bozmasın
        pass
    return {"ok": True, "name": slug, "wt_path": str(wt),
            "branch": branch, "repo": str(repo_p)}


def merge(tools: Any, name: str) -> dict[str, Any]:
    """Worktree'deki işi ana dala merge'ler; ardından worktree'yi
    kaldırır. Commit'lenmemiş değişiklik önce worktree içinde
    commit'lenir (RUN_COMMAND kapısından geçer)."""
    e = get(name)
    if not e:
        return {"ok": False, "error": f"Kayıt yok: {name}"}
    if e.get("merged"):
        return {"ok": False, "error": f"`{e['name']}` zaten merge edildi"}
    repo = Path(e["repo"])
    wt = Path(e["wt_path"])
    branch = e["branch"]
    # 1) worktree'de bekleyen değişiklikleri commit'le (politika kapılı)
    st = _git(tools, wt, ["status", "--porcelain"], timeout=20)
    if st.ok and (st.data.get("output") or "").strip():
        for sub in (["add", "-A"],
                    ["commit", "-m",
                     f"Marjio worktree: {e.get('task') or e['name']}"]):
            r = _git(tools, wt, sub, timeout=60)
            if _pending(r):
                return {"ok": False, "pending_approval": True,
                        "tool": "run_command",
                        "command": r.data.get("command", ""),
                        "reason": r.data.get("reason"),
                        "hint": "Worktree commit'i onay bekliyor."}
            if not r.ok:
                return {"ok": False,
                        "error": (r.data.get("output")
                                  or "worktree commit başarısız")[:400]}
    # 2) ana repoda merge — RUN_COMMAND kapısından geçer
    r = _git(tools, repo,
             ["merge", "--no-ff", branch,
              "-m", f"Marjio worktree merge: {e.get('task') or e['name']}"],
             timeout=120)
    if _pending(r):
        return {"ok": False, "pending_approval": True,
                "tool": "run_command", "command": r.data.get("command", ""),
                "reason": r.data.get("reason"),
                "hint": "Merge onay bekliyor — /onay ile onaylayın."}
    if not r.ok:
        return {"ok": False,
                "error": (r.data.get("output")
                          or "merge başarısız — çakışma olabilir; "
                             "worktree korunuyor")[:500]}
    # 3) temizlik: worktree kaldır + branch sil + kaydı kapat
    _git(tools, repo, ["worktree", "remove", "--force", str(wt)],
         timeout=60)
    _git(tools, repo, ["branch", "-d", branch], timeout=30)
    with _lock:
        d = _load()
        if e["name"] in d:
            d[e["name"]]["merged"] = True
            d[e["name"]]["active"] = False
            d[e["name"]]["merged_at"] = time.time()
            _save(d)
    try:
        from marjio.core import character as _ch  # noqa: PLC0415
        _ch.award("worktree_merge", 6, label=f"wt merge: {e['name']}")
        _ch.achieve("first_merge", label=e["name"])
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "name": e["name"], "merged": branch,
            "repo": str(repo)}


def discard(tools: Any, name: str) -> dict[str, Any]:
    """Worktree'yi ve branch'i siler — değişiklikler GİDER."""
    e = get(name)
    if not e:
        return {"ok": False, "error": f"Kayıt yok: {name}"}
    if e.get("merged"):
        with _lock:
            d = _load()
            d.pop(e["name"], None)
            _save(d)
        return {"ok": True, "name": e["name"], "note": "kayıt temizlendi"}
    repo = Path(e["repo"])
    r = _git(tools, repo,
             ["worktree", "remove", "--force", e["wt_path"]], timeout=60)
    if _pending(r):
        return {"ok": False, "pending_approval": True,
                "tool": "run_command", "command": r.data.get("command", ""),
                "reason": r.data.get("reason"),
                "hint": "Worktree silme onay bekliyor."}
    _git(tools, repo, ["branch", "-D", e["branch"]], timeout=30)
    with _lock:
        d = _load()
        d.pop(e["name"], None)
        _save(d)
    return {"ok": True, "name": e["name"], "discarded": e["branch"]}


def deactivate(name: str | None = None) -> dict[str, Any]:
    """Aktif worktree'yi kapatır (dosyalar kalır, yönlendirme biter)."""
    act = active()
    if act is None:
        return {"ok": False, "error": "Aktif worktree yok"}
    if name and act["name"] != _slug(name):
        return {"ok": False,
                "error": f"Aktif worktree `{act['name']}` — "
                         f"`{_slug(name)}` değil"}
    _set_active(None)
    return {"ok": True, "name": act["name"],
            "note": "yönlendirme kapatıldı — dosyalar worktree'de duruyor"}


def map_path(p: Path) -> Path:
    """Aktif worktree varsa repo-içi yolu wt köküne eşler.

    Sıra önemli: önce wt içi kontrol (wt repo dışında ama yine de
    'repo dışı' sayılır), sonra repo-içi. ``data/`` ve ``.git``
    yolları ASLA eşlenmez — kullanıcı verisi ve repo içi Marjio
    verisi worktree'ye taşınmaz."""
    try:
        act = active()
    except Exception:  # noqa: BLE001 — asla çözümlemeyi bozma
        return p
    if not act:
        return p
    try:
        wt = Path(act["wt_path"]).resolve()
        repo = Path(act["repo"]).resolve()
    except Exception:  # noqa: BLE001
        return p
    try:
        if p == wt or wt in p.parents:
            return p
        if repo in p.parents or p == repo:
            rel = p.relative_to(repo) if p != repo else Path(".")
            if rel.parts and rel.parts[0] in ("data", ".git"):
                return p
            return wt / rel
    except (OSError, ValueError):
        return p
    return p
