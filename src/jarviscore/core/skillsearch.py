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

_TOKEN_CACHE: str | None = None


def _github_token() -> str:
    """Opsiyonel GitHub token — env GITHUB_TOKEN veya
    data/github_token.txt. Rate-limit'i 10x/50x yükseltir."""
    global _TOKEN_CACHE
    if _TOKEN_CACHE is not None:
        return _TOKEN_CACHE
    tok = ""
    try:
        import os
        tok = (os.environ.get("GITHUB_TOKEN")
               or os.environ.get("GH_TOKEN") or "").strip()
        if not tok:
            from pathlib import Path
            f = Path(__file__).resolve().parents[3] / "data" / \
                "github_token.txt"
            if f.exists():
                tok = f.read_text(encoding="utf-8").strip()
    except Exception:
        tok = ""
    _TOKEN_CACHE = tok
    return tok


def _headers() -> dict[str, str]:
    h = dict(_UA)
    tok = _github_token()
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return h


def _get(url: str, timeout: int = 15) -> bytes | None:
    try:
        import ssl
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            ctx = ssl.create_default_context()
        req = urllib.request.Request(url, headers=_headers())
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


def _github_get(url: str) -> tuple[bytes | None, str | None]:
    """(içerik, hata) döner — rate-limit/ağ hatasını ayırt eder."""
    try:
        import ssl
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            ctx = ssl.create_default_context()
        req = urllib.request.Request(url, headers=_headers())
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx))
        with opener.open(req, timeout=15) as r:
            return r.read(1024 * 1024), None
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            return None, "GitHub limit aşıldı — 1 dakika bekleyip tekrar dene"
        return None, f"GitHub hatası: HTTP {e.code}"
    except Exception as e:
        return None, f"Bağlantı hatası: {e}"


def search(query: str, limit: int = 8) -> dict[str, Any]:
    """GitHub'da SKILL.md içeren repoları arar.

    {"items": [...], "error": str|None} döner.
    """
    q = (query or "").strip()
    if not q:
        return {"items": [], "error": None}
    qq = urllib.parse.quote(f"{q} skill in:name,description,readme")
    raw, err = _github_get(
        "https://api.github.com/search/repositories?q=" + qq +
        "&sort=updated&order=desc&per_page=15")
    if raw is None:
        return {"items": [], "error": err or "GitHub'a ulaşılamadı"}
    try:
        items = json.loads(raw).get("items", [])
    except Exception:
        return {"items": [], "error": "GitHub yanıtı okunamadı"}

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
    return {"items": out, "error": None}
