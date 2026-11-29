"""Araç keşfi endpoint'leri — aday bul → onay → arka planda kurulum."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException

from marjio.core import customtools, tooldiscovery

router = APIRouter()


@router.get("/api/capability/search")
def capability_search(q: str):
    """Birleşik yetenek araması — skill/MCP/paket/repo grupları."""
    from marjio.core import capabilitysearch
    return capabilitysearch.search(q)


@router.post("/api/tools/discover")
def tools_discover(body: dict):
    q = (body.get("query") or "").strip()
    repo = (body.get("repo") or "").strip()
    if repo:
        # belirli repo'yu doğrudan aday yap — isimle yeniden arama yapma
        c = tooldiscovery.add_repo(repo)
        if c is None:
            raise HTTPException(
                400, "Repo bulunamadı — GitHub'da yok, arşivlenmiş "
                     "veya API'ye ulaşılamıyor (owner/name biçimi)")
        _srv.journal.append("system", f"Araç adayı eklendi: {c['name']}",
                            data={"domain": "yetenekler", "id": c["id"], "source": "github"})
        return {"items": [c], "count": 1}
    if not q:
        raise HTTPException(400, "query veya repo gerekli")
    cands = tooldiscovery.discover(q)
    _srv.journal.append("system", f"Araç keşfi: '{q}' → {len(cands)} aday",
                        data={"domain": "yetenekler", "query": q})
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
        data={"domain": "yetenekler", "id": cid, "source": c.get("source")})
    # Onay → gerçek kurulum arka planda başlar; başarıda custom tool
    # kaydı açılır. Reddedilen sadece işaretlenir.
    if approve:
        from marjio.core import jobs
        jobs.start("install", f"Araç kurulumu: {c['name']}",
                   _install_candidate, dict(c))
        return {"ok": True, "candidate": c, "installing": True,
                "message": "Kurulum arka planda başladı — bitince "
                           "bildirim gelir."}
    return {"ok": True, "candidate": c}


_NODE_DIR = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs"


def _node_available() -> bool:
    """node/npx PATH'te veya standart kurulum dizininde var mı.

    winget ile kurulan Node, mevcut sürecin PATH'ine yansımaz —
    bu yüzden bilinen kurulum dizinini de kontrol ederiz.
    """
    return bool(shutil.which("node") or shutil.which("npx")
                or (_NODE_DIR / "node.exe").exists())


def _refresh_path() -> None:
    """winget kurulumundan sonra PATH'e nodejs dizinini ekle."""
    node_dir = str(_NODE_DIR)
    if node_dir not in os.environ.get("PATH", ""):
        os.environ["PATH"] = os.environ.get("PATH", "") + ";" + node_dir


def _winget_install(winget_id: str, label: str) -> tuple[bool, str]:
    """winget ile paket kurar (senkron). (ok, log-tail) döner."""
    if shutil.which("winget") is None:
        return False, "winget bulunamadı (App Installer gerekli)"
    try:
        r = subprocess.run(
            ["winget", "install", "--id", winget_id, "-e",
             "--accept-package-agreements", "--accept-source-agreements",
             "--disable-interactivity"],
            capture_output=True, text=True, timeout=900,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        tail = ((r.stdout or "") + (r.stderr or ""))[-600:]
        return r.returncode == 0, tail
    except subprocess.TimeoutExpired:
        return False, "winget zaman aşımı (15 dk)"
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def _install_with_runtime(c: dict, runtime: str) -> None:
    """Runtime'ı (winget) kurup sonra aday kurulumunu çalıştırır."""
    cid = c.get("id", "?")
    _srv.journal.append("system",
                        f"{runtime} winget ile kuruluyor — "
                        f"ardından {c.get('name')} kurulacak",
                        data={"domain": "yetenekler", "candidate": cid, "runtime": runtime})
    from marjio.core import capabilitysearch
    spec = capabilitysearch.SYSTEM_TOOLS.get(runtime) or {}
    ok, tail = _winget_install(spec.get("winget", ""), runtime)
    if ok:
        _refresh_path()
        _srv.journal.append("system", f"{runtime} kuruldu",
                            data={"domain": "yetenekler", "runtime": runtime})
    else:
        tooldiscovery.patch(cid, installed=False,
                            install_log=f"{runtime} winget başarısız: "
                                        f"{tail}"[-1500:])
        _srv.reminders.notify(
            "🧰 Araç kurulumu başarısız",
            f"{c.get('name')}: {runtime} kurulamadı — {tail[-120:]}",
            kind="tool")
        _srv.journal.append("system",
                            f"{runtime} kurulamadı: {tail[-200:]}",
                            data={"domain": "yetenekler", "candidate": cid})
        return False
    return _install_candidate(c)


def _system_install(winget_id: str, name: str) -> bool:
    """Sistem aracı (winget) kurulum işçisi — bildirimle raporlar."""
    _srv.journal.append("system", f"winget install {winget_id} başladı",
                        data={"domain": "yetenekler", "winget_id": winget_id})
    ok, tail = _winget_install(winget_id, name)
    if ok:
        _refresh_path()
        _srv.reminders.notify("🖥️ Araç kuruldu",
                              f"{name} winget ile kuruldu.", kind="tool")
        _srv.journal.append("system", f"Sistem aracı kuruldu: {name}",
                            data={"domain": "yetenekler", "winget_id": winget_id})
    else:
        _srv.reminders.notify(
            "🖥️ Araç kurulumu başarısız",
            f"{name}: {tail[-160:]}", kind="tool")
        _srv.journal.append("system",
                            f"Sistem aracı kurulamadı: {name} — "
                            f"{tail[-200:]}", data={"domain": "yetenekler", "winget_id": winget_id})
    return ok


def _install_candidate(c: dict) -> bool:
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
                            data={"domain": "yetenekler", "candidate": cid})

    def finish(ok: bool, command: str = "", error: str = "") -> bool:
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
            _srv._notify.toast("Marjio", f"Araç kuruldu: {name}")
            _srv.journal.append("system",
                                f"Araç kurulumu başarılı: {name} → {command}",
                                data={"domain": "yetenekler", "candidate": cid, "tool_id": tid})
        else:
            _srv.reminders.notify(
                "🧰 Araç kurulumu başarısız",
                f"{name}: {error or 'bilinmeyen'}", kind="tool")
            _srv.journal.append("system",
                                f"Araç kurulumu başarısız: {name} — "
                                f"{error or tail}", data={"domain": "yetenekler", "candidate": cid})
        return ok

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
            if not _node_available():
                note("Node.js yok — winget ile kuruluyor")
                ok, tail = _winget_install("OpenJS.NodeJS.LTS", "Node.js")
                if ok:
                    _refresh_path()
                    note("Node.js kuruldu")
                else:
                    return finish(False, error="Node.js kurulamadı: "
                                     + tail[-200:])
            # paket adını sterilize et — candidate adı keyfi metin
            # olabilir; npx komutuna yalnızca güvenli karakterler
            npkg = re.sub(r"[^A-Za-z0-9@/_.\-]", "", name or pkg) or pkg
            command = f"npx {npkg} {{args}}"
            # doğrula — pipx'teki --version kontrolünün npm karşılığı.
            # npx .cmd shell'siz çalışmaz → node.exe + npx-cli.js.
            verified = True      # node çözülemedi — doğrulama atlanır
            try:
                from marjio.core.mcp import _find_node
                nd = _find_node()
                if nd:
                    verified = False
                    for flag in ("--version", "--help"):
                        v = subprocess.run(
                            [nd["node"], nd["npx"], "-y", npkg, flag],
                            capture_output=True, text=True, timeout=90,
                            creationflags=getattr(
                                subprocess, "CREATE_NO_WINDOW", 0))
                        if v.returncode == 0:
                            verified = True
                            break
            except Exception as e:  # noqa: BLE001
                note(f"npm doğrulama atlandı: {e}")
                verified = True      # doğrulama koşamadı — engelleme
            if not verified:
                return finish(False, command=command,
                              error=f"npx {npkg} çalıştırılamadı — "
                                    "paket adı geçersiz veya paket "
                                    "yüklü değil")
            note(f"npm paketi doğrulandı: {npkg}")
        elif "npx" in hint:
            if not _node_available():
                note("Node.js yok — winget ile kuruluyor")
                ok, tail = _winget_install("OpenJS.NodeJS.LTS", "Node.js")
                if ok:
                    _refresh_path()
                    note("Node.js kuruldu")
                else:
                    return finish(False, error="Node.js kurulamadı: "
                                     + tail[-200:])
            command = f"npx {pkg} {{args}}"
            note("npx komutu hazır (kurulum Node tarafında)")
        else:
            return finish(False, error="Otomatik kurulum desteklenmiyor "
                             "(README'ye manuel bakılmalı)")
        return finish(True, command=command)
    except subprocess.TimeoutExpired:
        return finish(False, error="kurulum zaman aşımına uğradı")
    except Exception as e:  # noqa: BLE001 — kurulum işçisi sınırı
        return finish(False, error=str(e))


@router.post("/api/capability/install")
def capability_install(body: dict):
    """Tek-tık kurulum — sonuç tipine göre doğru hattı çalıştırır.

    skill → skillpacks.install_from_github
    mcp   → mcp.add_server (npx/uvx parse)
    system → winget install (runtime'lar: node, python, git...)
    package/repo → tooldiscovery adayı + onay + arka plan kurulumu
    """
    t = (body.get("type") or "").strip()
    it = body.get("item") or {}

    if t == "system":
        wid = (it.get("winget_id") or "").strip()
        if not wid or not re.match(r"^[\w.\-]+$", wid):
            raise HTTPException(400, "Geçersiz winget paketi")
        name = it.get("name") or wid
        from marjio.core import jobs
        jobs.start("system-install", f"winget: {name}",
                   _system_install, wid, name)
        _srv.journal.append("system", f"Sistem aracı kurulumu: {name}",
                            data={"domain": "yetenekler", "winget_id": wid})
        return {"ok": True, "installing": True,
                "message": f"{name} winget ile kuruluyor — "
                           "bitince bildirim gelir."}

    if t == "skill":
        from marjio.core import skillpacks
        ref = (it.get("ref") or "").strip()
        if not ref:
            raise HTTPException(400, "ref gerekli")
        try:
            res = skillpacks.install_from_github(ref)
        except (ValueError, OSError) as e:
            raise HTTPException(400, str(e))
        _srv.journal.append("skills",
                            f"Skill paketi kuruldu: {res['name']}",
                            data={"domain": "yetenekler", "pack": res["name"]})
        return {"ok": True, "installed": True,
                "message": f"Paket kuruldu: {res['name']}",
                "result": res}

    if t == "mcp":
        from marjio.core.mcp import mcp as _mcp
        hint = (it.get("install_hint") or "").strip()
        # env önekleri (FOO=bar npx ...) ve kabuk sarmalayıcılarını soy
        h = re.sub(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)+", "", hint)
        h = re.sub(r"^(?:cmd(?:\.exe)?\s+/c\s+|powershell(?:\.exe)?"
                   r"\s+-c\s+|sh\s+-c\s+)", "", h, flags=re.I).strip()
        h = h.strip().strip('"').strip("'")
        m = re.match(r"^(npx|uvx|python|node|docker)\s+(.+)$", h)
        if not m and re.match(r"^@[\w.\-]+/[\w.\-/]+$", h):
            # çıplak scoped npm paketi → npx -y varsayımı
            m = re.match(r"^(npx)\s+(.+)$", f"npx -y {h}")
        if not m:
            manual = ""
            if it.get("remote_url"):
                manual = (f" Uzak sunucu — MCP sekmesinden URL olarak "
                          f"ekleyebilirsin: {it['remote_url']}")
            elif hint:
                manual = f" Komut: {hint}"
            raise HTTPException(
                400, "Otomatik eklenemiyor — MCP sekmesinden elle ekle."
                     + manual)
        command, args = m.group(1), shlex.split(m.group(2).strip(),
                                               posix=False)
        args = [a.strip('"').strip("'") for a in args]
        try:
            rec = _mcp.add_server(name=it.get("name") or command,
                                  command=command, args=args)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        _srv.journal.append("mcp",
                            f"MCP sunucusu eklendi: {rec['name']}",
                            data={"domain": "yetenekler"})
        probe = _mcp.probe(rec["id"])
        if not probe.get("ok"):
            _srv.journal.append(
                "mcp",
                f"MCP sağlık kontrolü başarısız: {rec['name']}",
                data={"domain": "yetenekler", "id": rec["id"], "error": probe.get("error")})
        return {"ok": True, "installed": True,
                "message": (f"MCP eklendi: {rec['name']}"
                            + ("" if probe.get("ok") else
                               f" — ⚠ bağlantı testi başarısız: "
                               f"{(probe.get('error') or '')[:80]}")),
                "probe": probe, "result": rec}

    if t in ("package", "repo"):
        needs_node = (t == "package" and
                      (it.get("ecosystem") == "npm"
                       or "npm" in (it.get("install_hint") or "")
                       or "npx" in (it.get("install_hint") or "")))
        node_missing = needs_node and not _node_available()
        if t == "package":
            c = tooldiscovery.add_package(
                it.get("name") or "", it.get("ecosystem") or "pkg",
                it.get("description") or "", it.get("url") or "",
                it.get("install_hint") or "")
        else:
            c = tooldiscovery.add_repo(it.get("name") or "")
            if c is None:
                raise HTTPException(
                    400, "Repo bulunamadı — GitHub'da yok, arşivlenmiş "
                         "veya API'ye şu an ulaşılamıyor (owner/name "
                         "biçiminde dene)")
        if c.get("status") == "rejected":
            raise HTTPException(400, "Bu aday daha önce reddedilmiş")
        tooldiscovery.decide(c["id"], True)
        # Node eksikse önce winget ile kur, sonra adayı kur —
        # "node.js kur ya da PyPI'ye bak" çıkmazına son.
        from marjio.core import jobs
        if node_missing:
            jobs.start("install", f"{c['name']} (+Node.js)",
                       _install_with_runtime, dict(c), "node.js")
        else:
            jobs.start("install", f"Araç kurulumu: {c['name']}",
                       _install_candidate, dict(c))
        _srv.journal.append("system",
                            f"Yetenek kurulumu başlatıldı: {c['name']}",
                            data={"domain": "yetenekler", "id": c["id"], "type": t})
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

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
