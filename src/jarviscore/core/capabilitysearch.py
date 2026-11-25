"""Birleşik yetenek araması — tek sorguyla tüm kaynakları tarar.

Kaynaklar (anahtar gerektirmez):
- GitHub repo araması → ağaçta talimat dosyası (SKILL.md, CLAUDE.md,
  AGENTS.md, .cursorrules, commands/*.md) olan repolar → "skill" grubu
- GitHub repo araması (genel) → araç/framework/kütüphane repoları → "repo"
- Resmi MCP registry → "mcp" grubu
- npm registry search → "package" (js)
- PyPI arama sayfası → "package" (python)

Sonuçlar tipe göre gruplanır; her öğe kendi kurulum yolunu taşır.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from jarviscore.core.skillsearch import _github_get
from jarviscore.core import tooldiscovery

_UA_JSON = {"User-Agent": "JarvisCore/0.1 (capability-search)",
            "Accept": "application/vnd.github+json"}

# Talimat dosyası sayılan kalıplar — ağaç taramasında aranır
_INSTR_NAMES = {"skill.md", "claude.md", "agents.md", ".cursorrules"}
_INSTR_DIRS = ("commands/", ".claude/commands/", ".cursor/rules/",
               ".github/copilot-instructions.md")


def _tree_instr_paths(repo: str, branch: str) -> list[tuple[str, str]]:
    """(yol, tür) listesi — SKILL.md öncelikli."""
    raw, _ = _github_get(
        f"https://api.github.com/repos/{repo}/git/trees/"
        f"{urllib.parse.quote(branch, safe='')}?recursive=1")
    if raw is None:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    if data.get("truncated"):
        return []
    out: list[tuple[str, str]] = []
    for it in data.get("tree", []):
        if it.get("type") != "blob":
            continue
        p = it.get("path", "")
        low = p.lower()
        base = low.rsplit("/", 1)[-1]
        if base in _INSTR_NAMES:
            kind = "SKILL.md" if base == "skill.md" else base.upper()
            out.append((p, kind))
        elif low.endswith(".md") and any(d in low for d in _INSTR_DIRS):
            out.append((p, "komut/talimat"))
        if len(out) >= 4:
            break
    out.sort(key=lambda t: 0 if t[1] == "SKILL.md" else 1)
    return out[:3]


def _github_repos(q: str, limit: int = 10) -> list[dict[str, Any]]:
    """Tek repo araması — skill taraması ve repo grubu paylaşır.

    GitHub'in kendi eşleşmesi yeterli; sadece kurulamayan liste/
    derleme repolarını eleriz (tooldiscovery._relevant'in token
    şartı burada çok dar olurdu).
    """
    qq = urllib.parse.quote(f"{q} in:name,description,readme")
    raw, err = _github_get(
        "https://api.github.com/search/repositories?q=" + qq +
        "&per_page=" + str(limit * 2))
    if raw is None:
        return []
    try:
        items = json.loads(raw).get("items", [])
    except Exception:
        return []
    out = []
    for it in items:
        hay = (f"{it.get('full_name','')} {it.get('description') or ''}"
               ).lower()
        if any(h in hay for h in tooldiscovery._NON_TOOL_HINTS):
            continue
        out.append(it)
        if len(out) >= limit:
            break
    return out


def _scan_skills(repos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Repo ağaçlarında talimat dosyası ara (paralel)."""
    def one(it: dict[str, Any]) -> dict[str, Any] | None:
        repo = it["full_name"]
        branch = it.get("default_branch") or "main"
        paths = _tree_instr_paths(repo, branch)
        if not paths and branch != "master":
            paths = _tree_instr_paths(repo, "master")
            if paths:
                branch = "master"
        if not paths:
            return None
        path, kind = paths[0]
        return {
            "name": repo, "kind": kind,
            "description": (it.get("description") or "")[:200],
            "url": it["html_url"],
            "stars": it.get("stargazers_count", 0),
            "updated": (it.get("pushed_at") or "")[:10],
            "ref": f"github:{repo}@{branch}!{path}",
            "alt_paths": [p for p, _ in paths[1:]],
        }
    with ThreadPoolExecutor(max_workers=4) as ex:
        return [r for r in ex.map(one, repos[:8]) if r]


def _mcp_registry(q: str) -> list[dict[str, Any]]:
    """Resmi MCP registry'sinden sunucu ara."""
    url = ("https://registry.modelcontextprotocol.io/v0/servers"
           f"?search={urllib.parse.quote(q)}&limit=6")
    raw, _ = _github_get(url)
    if raw is None:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    out = []
    for e in data.get("servers", []):
        s = e.get("server", e) if isinstance(e, dict) else {}
        name = s.get("name") or ""
        if not name:
            continue
        pkgs = s.get("packages") or []
        hint = ""
        for p in pkgs:
            ident = p.get("identifier", "")
            reg = (p.get("registryType") or "").lower()
            if reg == "npm" or ident.startswith("@"):
                hint = f"npx -y {ident}"
            elif reg == "pypi" or ident:
                hint = f"uvx {ident}"
            if hint:
                break
        remotes = s.get("remotes") or []
        remote_url = ""
        for r in remotes:
            remote_url = r.get("url", "")
            if remote_url:
                break
        out.append({
            "name": name,
            "description": (s.get("description") or "")[:200],
            "url": s.get("repository") or s.get("homepage") or "",
            "version": s.get("version", ""),
            "install_hint": hint or (f"remote: {remote_url}" if remote_url else ""),
            "remote_url": remote_url,
        })
        if len(out) >= 5:
            break
    return out


def _npm_search(q: str) -> list[dict[str, Any]]:
    url = ("https://registry.npmjs.org/-/v1/search?text=" +
           urllib.parse.quote(q) + "&size=5")
    raw, _ = _github_get(url)
    if raw is None:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    out = []
    for o in data.get("objects", []):
        p = o.get("package", {})
        name = p.get("name")
        if not name:
            continue
        out.append({
            "name": name, "ecosystem": "npm",
            "description": (p.get("description") or
                            " ".join(p.get("keywords") or [])[:80])[:160],
            "url": f"https://www.npmjs.com/package/{name}",
            "install_hint": f"npm install {name}",
        })
    return out


def _pypi_search(q: str) -> list[dict[str, Any]]:
    """PyPI'de isim eşleşmesi dene — çok-kelimeli sorgularda zayıf.

    Not: PyPI'nin resmi arama API'si yok; HTML sayfası JS ile
    render edildiği için kazınamıyor. Bu yüzden sadece normalize
    edilmiş tek-isim tahmini yapar (tooldiscovery ile aynı).
    """
    guess = re.sub(r"[^a-z0-9]+", "-", q.lower()).strip("-")
    if not guess:
        return []
    raw, _ = _github_get(f"https://pypi.org/pypi/{urllib.parse.quote(guess)}/json")
    if raw is None:
        return []
    try:
        info = json.loads(raw).get("info", {})
    except Exception:
        return []
    name = info.get("name")
    if not name:
        return []
    return [{"name": name, "ecosystem": "pypi",
             "description": (info.get("summary") or "")[:160],
             "url": f"https://pypi.org/project/{name}/",
             "install_hint": f"pip install {name}"}]


def _repo_items(repos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Genel repo adayları — araç keşfi akışına uygun."""
    out = []
    for it in repos[:6]:
        name = it["full_name"]
        out.append({
            "name": name,
            "description": (it.get("description") or "")[:200],
            "url": it["html_url"],
            "stars": it.get("stargazers_count", 0),
            "language": it.get("language") or "",
            "install_hint": tooldiscovery._install_hint(it),
        })
    return out


# Sistem araçları — winget ile kurulan runtime'lar. npm/PyPI araması
# "node.js kur" gibi istekleri paket sanıp çıkmaza sokuyordu; bunlar
# doğrudan kurulabilir sistem bileşenleri.
SYSTEM_TOOLS: dict[str, dict[str, str]] = {
    "node.js": {"winget": "OpenJS.NodeJS.LTS", "bin": "node",
                "desc": "Node.js çalıştırma ortamı (npm/npx dahil)"},
    "nodejs": {"winget": "OpenJS.NodeJS.LTS", "bin": "node",
               "desc": "Node.js çalıştırma ortamı (npm/npx dahil)"},
    "node": {"winget": "OpenJS.NodeJS.LTS", "bin": "node",
             "desc": "Node.js çalıştırma ortamı"},
    "npm": {"winget": "OpenJS.NodeJS.LTS", "bin": "npm",
            "desc": "Node.js paketi yöneticisi (Node.js ile gelir)"},
    "npx": {"winget": "OpenJS.NodeJS.LTS", "bin": "npx",
            "desc": "Node.js paket çalıştırıcı (Node.js ile gelir)"},
    "python": {"winget": "Python.Python.3.13", "bin": "python",
               "desc": "Python yorumlayıcısı"},
    "git": {"winget": "Git.Git", "bin": "git",
            "desc": "Git sürüm kontrol sistemi"},
    "ffmpeg": {"winget": "Gyan.FFmpeg", "bin": "ffmpeg",
               "desc": "Video/ses işleme aracı"},
    "docker": {"winget": "Docker.DockerDesktop", "bin": "docker",
               "desc": "Docker masaüstü konteyner platformu"},
    "go": {"winget": "GoLang.Go", "bin": "go", "desc": "Go dili"},
    "golang": {"winget": "GoLang.Go", "bin": "go", "desc": "Go dili"},
    "rust": {"winget": "Rustlang.Rustup", "bin": "cargo",
             "desc": "Rust araç zinciri (rustup)"},
    "rustup": {"winget": "Rustlang.Rustup", "bin": "cargo",
               "desc": "Rust araç zinciri"},
    "java": {"winget": "EclipseAdoptium.Temurin.21.JDK", "bin": "java",
             "desc": "Java JDK 21"},
    "jdk": {"winget": "EclipseAdoptium.Temurin.21.JDK", "bin": "java",
            "desc": "Java JDK 21"},
    "uv": {"winget": "astral-sh.uv", "bin": "uv",
           "desc": "Python paket/ortam yöneticisi (astral)"},
    "cmake": {"winget": "Kitware.CMake", "bin": "cmake",
              "desc": "CMake derleme sistemi"},
}


def _system_items(q: str) -> list[dict[str, Any]]:
    """Sorgu bilinen bir sistem aracına benziyorsa winget kurulum öğesi."""
    import shutil
    ql = q.lower().strip()
    hits: list[dict[str, Any]] = []
    seen: set[str] = set()
    for alias, spec in SYSTEM_TOOLS.items():
        # sorgu alias'ı içeriyor veya alias sorguyu içeriyor
        # ("node.js lts" → node.js; "python kur" → python)
        if not (alias in ql or ql in alias or
                any(w == alias for w in re.split(r"[^a-z0-9.]+", ql))):
            continue
        wid = spec["winget"]
        if wid in seen:
            continue
        seen.add(wid)
        hits.append({
            "name": alias,
            "description": spec["desc"],
            "winget_id": wid,
            "bin": spec["bin"],
            "installed": bool(shutil.which(spec["bin"])),
            "install_hint": f"winget install {wid}",
            "url": f"https://learn.microsoft.com/windows/package-manager/",
        })
    # 'node.js' gibi alias eşleşmesi aynı winget'e düşenleri tekilleştir
    return hits[:4]


def _installed_marks() -> dict[str, Any]:
    """Kurulu/pending durumlarını tek seferde toplar — sonuçlara rozet."""
    marks: dict[str, Any] = {"packs": [], "mcp": set(), "cand": {}}
    try:
        from jarviscore.core import skillpacks
        for p in skillpacks.list_packs():
            marks["packs"].append({
                "name": p["name"],
                "source": (p.get("source") or "").split("@")[0],
            })
    except Exception:
        pass
    try:
        from jarviscore.core.mcp import mcp as _mcp
        for s in _mcp.status():
            marks["mcp"].add((s.get("name") or s.get("id") or "").lower())
    except Exception:
        pass
    try:
        for c in tooldiscovery.list_candidates():
            marks["cand"][(c.get("name") or "").lower()] = {
                "status": c.get("status"),
                "installed": bool(c.get("installed")),
            }
    except Exception:
        pass
    return marks


def _mark(item: dict[str, Any], key: str,
          marks: dict[str, Any]) -> dict[str, Any]:
    """Sonuç öğesine 'installed'/'candidate' durumu ekler."""
    name = (item.get("name") or "").lower()
    if key == "system":
        return item  # installed zaten _system_items'ta hesaplandı
    if key == "skill":
        repo = name
        for p in marks["packs"]:
            src = (p.get("source") or "").lower()
            if src and (src == repo or src.startswith(repo + "/")
                        or repo.endswith("/" + src)):
                item["installed"] = True
                item["pack_name"] = p["name"]
                break
            # paket adı repo son parçasıyla eşleşebilir
            if p["name"] == repo.rsplit("/", 1)[-1]:
                item["installed"] = True
                item["pack_name"] = p["name"]
                break
    elif key == "mcp":
        item["installed"] = name in marks["mcp"]
    else:
        c = marks["cand"].get(name)
        if c:
            item["candidate_status"] = c["status"]
            item["installed"] = c["installed"] or c["status"] == "approved"
    return item


def _score_item(it: dict[str, Any], key: str) -> float:
    """Basit sıralama skoru: yıldız (log) + tazelik + tür bonusu."""
    s = 0.0
    stars = it.get("stars") or 0
    if stars:
        import math
        s += min(40.0, math.log10(stars + 1) * 12)
    upd = it.get("updated") or ""
    if upd:
        try:
            from datetime import datetime, timezone
            dt = datetime.fromisoformat(upd.replace("Z", "+00:00"))
            days = (datetime.now(timezone.utc) - dt).days
            s += max(0.0, 20.0 - days / 30.0)
        except Exception:
            pass
    # tür bonusu: skill/mcp/system doğrudan kurulabilir → öne
    s += {"skill": 15, "mcp": 12, "system": 25, "package": 5,
          "repo": 0}.get(key, 0)
    if it.get("installed"):
        s -= 5  # kurulu olanlar geriye
    return s


def search(query: str) -> dict[str, Any]:
    """Tek sorgu → gruplanmış yetenek sonuçları."""
    q = (query or "").strip()
    if not q:
        return {"query": q, "groups": {}, "errors": {}}

    errors: dict[str, str] = {}
    repos: list[dict[str, Any]] = []
    mcp_items: list[dict[str, Any]] = []
    npm_items: list[dict[str, Any]] = []
    pypi_items: list[dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=4) as ex:
        f_repo = ex.submit(_github_repos, q, 10)
        f_mcp = ex.submit(_mcp_registry, q)
        f_npm = ex.submit(_npm_search, q)
        f_pypi = ex.submit(_pypi_search, q)
        try:
            repos = f_repo.result(timeout=25)
        except Exception as e:
            errors["github"] = str(e)
        for key, fut, lst in (("mcp", f_mcp, mcp_items),
                              ("npm", f_npm, npm_items),
                              ("pypi", f_pypi, pypi_items)):
            try:
                lst.extend(fut.result(timeout=25))
            except Exception as e:
                errors[key] = str(e)

    skill_items = _scan_skills(repos) if repos else []
    repo_items = _repo_items(repos)

    groups: dict[str, list[dict[str, Any]]] = {}
    sys_items = _system_items(q)
    if sys_items:
        groups["system"] = sys_items
    if skill_items:
        groups["skill"] = skill_items
    if mcp_items:
        groups["mcp"] = mcp_items
    pkgs = npm_items + pypi_items
    if pkgs:
        groups["package"] = pkgs
    if repo_items:
        groups["repo"] = repo_items

    marks = _installed_marks()
    for key, items in groups.items():
        for it in items:
            _mark(it, key, marks)
        items.sort(key=lambda x: -_score_item(x, key))
    return {"query": q, "groups": groups, "errors": errors}
