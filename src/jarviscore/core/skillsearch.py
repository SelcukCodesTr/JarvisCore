"""İnternetten SKILL.md paketi arama — GitHub tabanlı.

Agent Skills formatı (SKILL.md + frontmatter) GitHub'da yaygın;
repo araması yapıp ağaçta SKILL.md içeren depoları aday olarak döner.
Kurulum skillpacks.install_from_github üzerinden raw dosyayla yapılır.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

_UA = {"User-Agent": "JarvisCore/0.1 (skill-search)",
       "Accept": "application/vnd.github+json"}


def _get(url: str, timeout: int = 15) -> bytes | None:
    try:
        import ssl
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            ctx = ssl.create_default_context()
        req = urllib.request.Request(url, headers=_UA)
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx))
        with opener.open(req, timeout=timeout) as r:
            return r.read(1024 * 1024)
    except Exception:
        return None


def fetch_text(url: str, timeout: int = 15) -> str | None:
    """URL'den metin çeker (utf-8)."""
    raw = _get(url, timeout=timeout)
    if raw is None:
        return None
    return raw.decode("utf-8-sig", errors="replace")


def _tree_skill_paths(repo: str, branch: str) -> list[str]:
    """Repo ağacında SKILL.md dosyalarını bulur (recursive tree)."""
    raw = _get(f"https://api.github.com/repos/{repo}/git/trees/"
               f"{urllib.parse.quote(branch, safe='')}?recursive=1",
               timeout=15)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    if data.get("truncated"):
        return []
    return [it["path"] for it in data.get("tree", [])
            if it.get("type") == "blob"
            and it.get("path", "").lower().endswith("skill.md")][:4]


def _relevant_repo(it: dict[str, Any], query: str) -> bool:
    """Repo skill/paket havuzu mu? alakasız dev repolarını ele."""
    hay = (f"{it.get('full_name','')} {it.get('description') or ''}"
           ).lower()
    toks = [t for t in __import__("re").split(r"[^a-z0-9]+", query.lower())
            if len(t) > 2]
    if toks and not any(t in hay for t in toks):
        return False
    skill_hint = any(w in hay for w in (
        "skill", "agent", "claude", "prompt", "mcp", "beceri", "yetenek"))
    return skill_hint


def search(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """GitHub'da SKILL.md içeren repoları arar.

    Her aday için repo ağacı çekilip SKILL.md yolu bulunur; kurulum
    'github:owner/repo@branch!yol' referansıyla yapılabilir.
    """
    q = (query or "").strip()
    if not q:
        return []
    # skill/paket bağlamı için sorguyu daralt
    qq = urllib.parse.quote(f"{q} skill in:name,description,readme")
    raw = _get("https://api.github.com/search/repositories?q=" + qq +
               "&sort=updated&order=desc&per_page=15", timeout=15)
    if not raw:
        return []
    try:
        items = json.loads(raw).get("items", [])
    except Exception:
        return []

    out: list[dict[str, Any]] = []
    for it in items:
        if len(out) >= limit:
            break
        if not _relevant_repo(it, q):
            continue
        repo = it["full_name"]
        branch = it.get("default_branch") or "main"
        paths = _tree_skill_paths(repo, branch)
        if not paths:
            # bazı repolarda branch main değil — master dene
            if branch != "master":
                paths = _tree_skill_paths(repo, "master")
                if paths:
                    branch = "master"
        if not paths:
            continue
        out.append({
            "name": repo,
            "description": (it.get("description") or "")[:200],
            "url": it["html_url"],
            "stars": it.get("stargazers_count", 0),
            "updated": (it.get("pushed_at") or "")[:10],
            "skill_paths": paths,
            "ref": f"github:{repo}@{branch}!{paths[0]}",
        })
    return out
