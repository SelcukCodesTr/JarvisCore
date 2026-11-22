"""Araç keşfi endpoint'leri — aday bul → onay → arka planda kurulum."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import threading

from fastapi import APIRouter, HTTPException

from jarviscore.core import customtools, tooldiscovery
from jarviscore.server import app as _srv

router = APIRouter()


@router.get("/api/capability/search")
def capability_search(q: str):
    """Birleşik yetenek araması — skill/MCP/paket/repo grupları."""
    from jarviscore.core import capabilitysearch
    return capabilitysearch.search(q)


@router.post("/api/tools/discover")
def tools_discover(body: dict):
    q = (body.get("query") or "").strip()
    repo = (body.get("repo") or "").strip()
    if repo:
        # belirli repo'yu doğrudan aday yap — isimle yeniden arama yapma
        c = tooldiscovery.add_repo(repo)
        if c is None:
            raise HTTPException(400, "Repo bulunamadı veya geçersiz")
        _srv.journal.append("system", f"Araç adayı eklendi: {c['name']}",
                            data={"id": c["id"], "source": "github"})
        return {"items": [c], "count": 1}
    if not q:
        raise HTTPException(400, "query veya repo gerekli")
    cands = tooldiscovery.discover(q)
    _srv.journal.append("system", f"Araç keşfi: '{q}' → {len(cands)} aday",
                        data={"query": q})
    return {"items": cands, "count": len(cands)}


@router.get("/api/tools/candidates")
def tools_candidates(status: str | None = None):
    return {"items": tooldiscovery.list_candidates(status)}


@router.post("/api/tools/candidates/{cid}/decision")
def tools_candidate_decide(cid: str, body: dict):
    approve = bool(body.get("approve"))
    c = tooldiscovery.decide(cid, approve)
    if not c:
        raise HTTPException(404, "Aday yok")
    _srv.journal.append(
        "system",
        f"Araç adayı {'onaylandı' if approve else 'reddedildi'}: {c['name']}",
        data={"id": cid, "source": c.get("source")})
    # Onay → gerçek kurulum arka planda başlar; başarıda custom tool
    # kaydı açılır. Reddedilen sadece işaretlenir.
    if approve:
        threading.Thread(target=_install_candidate, args=(dict(c),),
                         daemon=True, name="tool-install").start()
        return {"ok": True, "candidate": c, "installing": True,
                "message": "Kurulum arka planda başladı — bitince "
                           "bildirim gelir."}
    return {"ok": True, "candidate": c}


def _install_candidate(c: dict) -> None:
    """Onaylanan araç adayını gerçekten kurar.

    Stratejiler: PyPI → pipx (yoksa pip --user ile kurulur), GitHub
    Python → pipx git+, Node → npx (kurulum gerektirmez, doğrulanır).
    Başarıda customtools'a ÇALIŞAN komutla kayıt açılır; her adım
    journal + bildirimle raporlanır.
    """
    cid = c.get("id", "?")
    name = c.get("name", "?")
    hint = (c.get("install_hint") or "").lower()
    src = c.get("source", "")
    log: list[str] = []

    def note(msg: str) -> None:
        log.append(msg)
        _srv.journal.append("system", f"Kurulum {name}: {msg}",
                            data={"candidate": cid})

    def finish(ok: bool, command: str = "", error: str = "") -> None:
        tail = " | ".join(log[-4:])
        tooldiscovery.patch(cid, installed=ok,
                            install_log="\n".join(log)[-2000:],
                            install_command=command or None)
        if ok:
            res = customtools.add(
                name, command,
                description=(c.get("description") or "")[:200])
            tid = (res.get("tool") or {}).get("id")
            tooldiscovery.patch(cid, custom_tool_id=tid)
            _srv.reminders.notify(
                "🧰 Araç kuruldu",
                f"{name} hazır — '{command}' komutu kayıtlı.",
                kind="tool")
            _srv._notify.toast("JarvisCore", f"Araç kuruldu: {name}")
            _srv.journal.append("system",
                                f"Araç kurulumu başarılı: {name} → {command}",
                                data={"candidate": cid, "tool_id": tid})
        else:
            _srv.reminders.notify(
                "🧰 Araç kurulumu başarısız",
                f"{name}: {error or 'bilinmeyen'}", kind="tool")
            _srv.journal.append("system",
                                f"Araç kurulumu başarısız: {name} — "
                                f"{error or tail}", data={"candidate": cid})

    try:
        # --- strateji seç ---
        pkg = name.split("/")[-1].split(".")[0].strip()
        command = ""
        if src == "pypi" or "pipx" in hint or "pip " in hint:
            # pipx'i `python -m pipx` ile çağır — PATH'e gerek yok
            def _pipx_ok() -> bool:
                try:
                    r = subprocess.run(
                        [sys.executable, "-m", "pipx", "--version"],
                        capture_output=True, timeout=30,
                        creationflags=getattr(
                            subprocess, "CREATE_NO_WINDOW", 0))
                    return r.returncode == 0
                except Exception:
                    return False
            if not _pipx_ok():
                note("pipx bulunamadı — pip --user ile kuruluyor")
                r = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "--user",
                     "pipx"], capture_output=True, text=True, timeout=300,
                    creationflags=getattr(
                        subprocess, "CREATE_NO_WINDOW", 0))
                if r.returncode != 0 or not _pipx_ok():
                    return finish(False, error="pipx kurulamadı: "
                                     + (r.stderr or "")[-200:])
            if src == "github" and c.get("url"):
                m = re.match(r"https://github\.com/([^/]+/[^/?#]+)",
                             c["url"])
                spec = f"git+{m.group(0)}" if m else pkg
            else:
                spec = pkg
            note(f"pipx install {spec}")
            r = subprocess.run([sys.executable, "-m", "pipx", "install",
                                spec], capture_output=True, text=True,
                               timeout=600,
                               creationflags=getattr(
                                   subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0 and spec != pkg:
                note(f"pipx install {pkg} (PyPI adıyla)")
                r = subprocess.run([sys.executable, "-m", "pipx", "install",
                                    pkg], capture_output=True, text=True,
                                   timeout=600,
                                   creationflags=getattr(
                                       subprocess, "CREATE_NO_WINDOW", 0))
            if r.returncode != 0:
                return finish(False, error="pipx install başarısız: "
                                 + ((r.stderr or r.stdout or "")[-200:]))
            command = f"python -m pipx run {pkg} {{args}}"
            # doğrula: pipx run --version dene
            v = subprocess.run([sys.executable, "-m", "pipx", "run", pkg,
                                "--version"],
                               capture_output=True, text=True, timeout=60,
                               creationflags=getattr(
                                   subprocess, "CREATE_NO_WINDOW", 0))
            if v.returncode != 0:
                return finish(False, command=command,
                              error="kuruldu ama --version doğrulaması "
                                    "geçemedi")
            note(f"doğrulandı: {pkg} --version çalışıyor")
        elif src == "npm" or "npm install" in hint or "npm i " in hint:
            if shutil.which("npx") is None and shutil.which("npm") is None:
                return finish(False, error="Node.js/npx kurulu değil")
            command = f"npx {name} {{args}}"
            note(f"npm paketi — npx ile çalışır: {name}")
        elif "npx" in hint:
            if shutil.which("npx") is None and shutil.which("npm") is None:
                return finish(False, error="Node.js/npx kurulu değil")
            command = f"npx {pkg} {{args}}"
            note("npx komutu hazır (kurulum Node tarafında)")
        else:
            return finish(False, error="Otomatik kurulum desteklenmiyor "
                             "(README'ye manuel bakılmalı)")
        finish(True, command=command)
    except subprocess.TimeoutExpired:
        finish(False, error="kurulum zaman aşımına uğradı")
    except Exception as e:  # noqa: BLE001 — kurulum işçisi sınırı
        finish(False, error=str(e))


@router.post("/api/capability/install")
def capability_install(body: dict):
    """Tek-tık kurulum — sonuç tipine göre doğru hattı çalıştırır.

    skill → skillpacks.install_from_github
    mcp   → mcp.add_server (npx/uvx parse)
    package/repo → tooldiscovery adayı + onay + arka plan kurulumu
    """
    t = (body.get("type") or "").strip()
    it = body.get("item") or {}

    if t == "skill":
        from jarviscore.core import skillpacks
        ref = (it.get("ref") or "").strip()
        if not ref:
            raise HTTPException(400, "ref gerekli")
        try:
            res = skillpacks.install_from_github(ref)
        except (ValueError, OSError) as e:
            raise HTTPException(400, str(e))
        _srv.journal.append("system",
                            f"Skill paketi kuruldu: {res['name']}",
                            data={"pack": res["name"]})
        return {"ok": True, "installed": True,
                "message": f"Paket kuruldu: {res['name']}",
                "result": res}

    if t == "mcp":
        from jarviscore.core.mcp import mcp as _mcp
        hint = (it.get("install_hint") or "").strip()
        m = re.match(r"^(npx|uvx|python|node|docker)\s+(.+)$", hint)
        if not m:
            raise HTTPException(
                400, "Otomatik eklenemiyor — MCP sekmesinden elle ekle"
                     + (f" (remote: {it.get('remote_url')})"
                        if it.get("remote_url") else ""))
        command, args = m.group(1), m.group(2).strip().split()
        rec = _mcp.add_server(name=it.get("name") or command,
                              command=command, args=args)
        _srv.journal.append("system",
                            f"MCP sunucusu eklendi: {rec['name']}")
        return {"ok": True, "installed": True,
                "message": f"MCP eklendi: {rec['name']}", "result": rec}

    if t in ("package", "repo"):
        if t == "package" and (it.get("ecosystem") == "npm"
                               or "npm" in (it.get("install_hint") or "")):
            if shutil.which("npx") is None and shutil.which("npm") is None:
                raise HTTPException(
                    400, "Node.js kurulu değil — npm paketi çalıştırılamaz. "
                         "Önce Node.js kur, ya da PyPI paketlerine bak.")
        if t == "package":
            c = tooldiscovery.add_package(
                it.get("name") or "", it.get("ecosystem") or "pkg",
                it.get("description") or "", it.get("url") or "",
                it.get("install_hint") or "")
        else:
            c = tooldiscovery.add_repo(it.get("name") or "")
            if c is None:
                raise HTTPException(400, "Repo bulunamadı veya geçersiz")
        if c.get("status") == "rejected":
            raise HTTPException(400, "Bu aday daha önce reddedilmiş")
        tooldiscovery.decide(c["id"], True)
        threading.Thread(target=_install_candidate, args=(dict(c),),
                         daemon=True, name="cap-install").start()
        _srv.journal.append("system",
                            f"Yetenek kurulumu başlatıldı: {c['name']}",
                            data={"id": c["id"], "type": t})
        return {"ok": True, "installing": True,
                "message": f"Kurulum başladı: {c['name']} — "
                           "bitince bildirim gelir."}

    raise HTTPException(400, f"Bilinmeyen tip: {t}")


@router.get("/api/capability/readme")
def capability_readme(repo: str):
    """GitHub reposunun README'sini döner (kurulum talimatı için)."""
    fn = (repo or "").strip().strip("/")
    if not re.match(r"^[\w.-]+/[\w.-]+$", fn):
        raise HTTPException(400, "Geçersiz repo")
    c = {"source": "github", "url": f"https://github.com/{fn}"}
    res = tooldiscovery.fetch_readme(c)
    if not res.get("ok"):
        raise HTTPException(404, res.get("error", "README bulunamadı"))
    return res


@router.get("/api/tools/candidates/{cid}/readme")
def candidate_readme(cid: str):
    """Adayın README önizlemesi (inceleme için)."""
    for c in tooldiscovery.list_candidates():
        if c["id"] == cid:
            return tooldiscovery.fetch_readme(c)
    raise HTTPException(404, "Aday bulunamadı")


@router.delete("/api/tools/candidates/{cid}")
def tools_candidate_remove(cid: str):
    if not tooldiscovery.remove(cid):
        raise HTTPException(404, "Aday yok")
    return {"ok": True}
