"""Araç keşfi — internetten aday araçlar bulur, kullanıcı onayına sunar.

Kaynaklar (anahtar gerektirmez):
- GitHub Repository Search API
- PyPI JSON API (isim bazlı)

Onaylanan aday customtools'a dönüştürülür; reddedilen silinir.
Adaylar data/tool_candidates.json'da 'pending' olarak tutulur.
"""

from __future__ import annotations

import json
import math
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
STORE = DATA / "tool_candidates.json"

_UA = {"User-Agent": "Marjio/0.1 (tool-discovery)",
       "Accept": "application/vnd.github+json"}


def _load() -> list[dict[str, Any]]:
    if STORE.exists():
        try:
            return json.loads(STORE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []


def _save(items: list[dict[str, Any]]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps(items, ensure_ascii=False, indent=2),
                     encoding="utf-8")


def _get(url: str, timeout: int = 20) -> bytes | None:
    try:
        import ssl
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            ctx = ssl.create_default_context()
        hdrs = dict(_UA)
        if "github.com" in url:
            try:
                from marjio.core.skillsearch import _github_token
                tok = _github_token()
                if tok:
                    hdrs["Authorization"] = f"Bearer {tok}"
            except Exception:
                pass
        req = urllib.request.Request(url, headers=hdrs)
        opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx))
        with opener.open(req, timeout=timeout) as r:
            return r.read(2 * 1024 * 1024)
    except Exception:
        return None


# Araç olmayan liste/mevgal koleksiyonları — aday olarak göstermeyiz
_NON_TOOL_HINTS = (
    "awesome", "curated list", "collection of", "list of",
    "cheat sheet", "interview", "roadmap", "tutorial",
    "public-apis", "freecodecamp", "ossu", "system-design-primer",
    "book-of-secret", "the-book-of",
    # eğitim/öğrenci projeleri — araç değil, kurs ödevi/example repo
    "bootcamp", "kamp", "egitim", "eğitim", "kurs", "course",
    "homework", "odev", "ödev", "assignment", "bitirme", "stajyer",
    "intern", "frontend-101", "backend-101", "101-egitimi",
    "web-sitesi", "web sitesi", "website", "portfolio", "portfolyo",
    "kodluyoruz", "tobeto", "patika", "reactcamp", "campus",
)
_TOOL_HINTS = re.compile(
    r"\b(cli|mcp|tool|command[- ]line|utilit\w+|plugin|extension|sdk)\b",
    re.IGNORECASE)


def _relevant(it: dict[str, Any], query: str) -> bool:
    """Repo gerçekten 'araç' mı? Liste/egitim repolarini eler,
    sorgu terimi geçenleri tutar."""
    name = (it.get("full_name") or "").lower()
    desc = (it.get("description") or "").lower()
    hay = name + " " + desc
    if any(h in hay for h in _NON_TOOL_HINTS):
        return False
    # sorgu terimlerinden en az biri isimde/açıklamada geçmeli
    toks = [t for t in re.split(r"[^a-z0-9]+", query.lower()) if len(t) > 2]
    if toks and not any(t in hay for t in toks):
        return False
    return True


def _github(query: str, limit: int = 5) -> list[dict[str, Any]]:
    q = urllib.parse.quote(f"{query} in:name,description,readme")
    raw = _get(f"https://api.github.com/search/repositories?q={q}"
               f"&sort=stars&order=desc&per_page={limit * 3}")
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    out = []
    for it in data.get("items", []):
        if len(out) >= limit:
            break
        if not _relevant(it, query):
            continue
        out.append({
            "id": f"gh-{it['id']}", "source": "github",
            "name": it["full_name"],
            "description": (it.get("description") or "")[:200],
            "url": it["html_url"],
            "stars": it.get("stargazers_count", 0),
            "language": it.get("language") or "",
            "pushed_at": it.get("pushed_at") or "",
            "install_hint": _install_hint(it),
        })
    return out


def _score(c: dict[str, Any]) -> int:
    """Basit aday skoru: yıldız (log) + bakım yeniliği (son push)
    + araç-kalıbı bonusu (cli/mcp/tool vb.)."""
    stars = c.get("stars") or 0
    s = math.log10(stars + 1) * 15 if stars else 0
    hay = f"{c.get('name','')} {c.get('description','')}".lower()
    if _TOOL_HINTS.search(hay):
        s += 12
    pushed = c.get("pushed_at") or ""
    if pushed:
        try:
            from datetime import datetime, timezone
            dt = datetime.fromisoformat(pushed.replace("Z", "+00:00"))
            days = (datetime.now(timezone.utc) - dt).days
            s += max(0, 30 - days // 10)   # 300+ gün → 0, taze → 30
        except Exception:
            pass
    return int(min(100, s))


def _install_hint(repo: dict[str, Any]) -> str:
    """Depoya göre kabaca kurulum önerisi üretir."""
    name = (repo.get("name") or "").lower()
    if repo.get("language") == "Python" or name.endswith(".py"):
        return f"pipx run {name.split('/')[-1]}  ya da  python -m {name.split('/')[-1]}"
    if name.endswith(".js") or repo.get("language") == "TypeScript":
        return f"npx {name.split('/')[-1]}"
    return "README'deki kurulum adımlarını izle"


def _pypi(query: str) -> list[dict[str, Any]]:
    """PyPI'de isim eşleşmesi ara (simple API)."""
    q = urllib.parse.quote(query.lower().replace(" ", "-"))
    raw = _get(f"https://pypi.org/pypi/{q}/json", timeout=10)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    info = data.get("info", {})
    if not info.get("name"):
        return []
    return [{
        "id": f"pypi-{info['name'].lower()}", "source": "pypi",
        "name": info["name"],
        "description": (info.get("summary") or "")[:200],
        "url": f"https://pypi.org/project/{info['name']}/",
        "stars": None,
        "install_hint": f"pipx run {info['name']}  ya da  python -m {info['name']}",
    }]


def add_repo(full_name: str) -> dict[str, Any] | None:
    """Belirli bir GitHub reposunu doğrudan aday yapar (arama yapmaz).

    'owner/name' formatı bekler; repo GitHub API'den doğrulanır.
    """
    fn = (full_name or "").strip().strip("/")
    if not re.match(r"^[\w.-]+/[\w.-]+$", fn):
        return None
    raw = _get(f"https://api.github.com/repos/{fn}", timeout=15)
    if not raw:
        return None
    try:
        it = json.loads(raw)
    except Exception:
        return None
    if it.get("archived") or it.get("disabled"):
        return None
    c = {
        "id": f"gh-{it.get('id', fn)}", "source": "github",
        "name": it["full_name"],
        "description": (it.get("description") or "")[:200],
        "url": it["html_url"],
        "stars": it.get("stargazers_count", 0),
        "language": it.get("language") or "",
        "pushed_at": it.get("pushed_at") or "",
        "install_hint": _install_hint(it),
        "score": 0, "status": "pending", "created_at": time.time(),
        "query": f"repo:{fn}",
    }
    c["score"] = _score(c)
    store = _load()
    existing = {x["id"]: x for x in store}
    if c["id"] in existing:
        # mevcut adayın statüsünü koru, veriyi tazele
        old = existing[c["id"]]
        c["status"] = old.get("status", "pending")
        c["created_at"] = old.get("created_at", c["created_at"])
        store = [x for x in store if x["id"] != c["id"]]
    _save(store + [c])
    return c


def add_package(name: str, ecosystem: str, description: str = "",
                url: str = "", install_hint: str = "") -> dict[str, Any]:
    """npm/pypi paketini doğrudan aday yapar (arama yapmaz)."""
    cid = f"{ecosystem}-{name.lower()[:60]}"
    c = {
        "id": cid, "source": ecosystem,
        "name": name, "description": (description or "")[:200],
        "url": url or "", "stars": None, "language": "",
        "pushed_at": "", "install_hint": install_hint or "",
        "score": 50, "status": "pending", "created_at": time.time(),
        "query": f"cap:{name}",
    }
    store = _load()
    old = {x["id"]: x for x in store}.get(cid)
    if old:
        c["status"] = old.get("status", "pending")
        c["created_at"] = old.get("created_at", c["created_at"])
        store = [x for x in store if x["id"] != cid]
    _save(store + [c])
    return c


def discover(query: str, *, limit: int = 6) -> list[dict[str, Any]]:
    """Adayları arar ve 'pending' olarak kaydeder; mevcut pending'leri
    aynı id ile günceller (tekrar aramada liste şişmez)."""
    q = (query or "").strip()
    if not q:
        return []
    cands = _github(q, limit) + _pypi(q)
    # mevcut kayıtlardaki status'ü koru
    existing = {c["id"]: c for c in _load()}
    for c in cands:
        c["score"] = _score(c)
        c["status"] = existing.get(c["id"], {}).get("status", "pending")
        c["created_at"] = existing.get(c["id"], {}).get(
            "created_at", time.time())
    store = _load()
    ids = {c["id"] for c in cands}
    # eski pending'lerden bu sorguya ait olmayanları koru; yenileri ekle
    others = [c for c in store if c["id"] not in ids
              and c.get("status") == "pending"
              and c.get("query") != q]
    merged = others + [{**c, "query": q} for c in cands]
    _save(merged)
    return cands


_PENDING_TTL_S = 30 * 86400   # pending aday 30 gün sonra bayatlar
_PENDING_MAX = 200            # pending kayıt tavanı — en eskiler budanır


def _prune_pending(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bekleyen aday envanterini budar: 30 günden eski pending'ler
    ve 200'ü aşan fazlalık (en yeniden başlayarak) düşer.
    Onaylı/reddedilmiş kayıtlar tarihçe olarak korunur."""
    now = time.time()
    kept = [c for c in items
            if c.get("status") != "pending"
            or now - float(c.get("created_at") or 0) < _PENDING_TTL_S]
    pend = sorted((c for c in kept if c.get("status") == "pending"),
                  key=lambda c: -float(c.get("created_at") or 0))
    if len(pend) > _PENDING_MAX:
        drop = {id(c) for c in pend[_PENDING_MAX:]}
        kept = [c for c in kept if id(c) not in drop]
    return kept


def list_candidates(status: str | None = None) -> list[dict[str, Any]]:
    items = _load()
    # eski kayıtlarda score yoksa hesapla
    for c in items:
        if "score" not in c:
            c["score"] = _score(c)
    items = _prune_pending(items)
    if status:
        items = [c for c in items if c.get("status") == status]
    return sorted(items, key=lambda c: (-c.get("score", 0),
                                        -c.get("created_at", 0)))


def decide(cid: str, approve: bool) -> dict | None:
    items = _load()
    for c in items:
        if c["id"] == cid:
            c["status"] = "approved" if approve else "rejected"
            c["decided_at"] = time.time()
            _save(items)
            return c
    return None


def patch(cid: str, **fields) -> dict | None:
    """Aday kaydına alan ekler/günceller (installed, install_log vb.)."""
    items = _load()
    for c in items:
        if c["id"] == cid:
            c.update(fields)
            _save(items)
            return c
    return None


def fetch_readme(c: dict[str, Any]) -> dict[str, Any]:
    """Adayın README'sini getirir — GitHub raw dosyası dener."""
    if c.get("source") == "github":
        m = re.match(r"https://github\.com/([^/]+/[^/?#]+)",
                     c.get("url") or "")
        if m:
            repo = m.group(1)
            for name in ("README.md", "readme.md", "README.rst",
                         "README.txt", "README"):
                raw = _get(f"https://raw.githubusercontent.com/{repo}"
                           f"/HEAD/{name}", timeout=15)
                if raw:
                    return {"ok": True, "name": name,
                            "text": raw.decode("utf-8", "replace")[:20000]}
        return {"ok": False, "error": "README bulunamadı"}
    return {"ok": False,
            "error": "PyPI adayları için README yok — açıklama yukarıda"}


def remove(cid: str) -> bool:
    items = _load()
    new = [c for c in items if c["id"] != cid]
    if len(new) == len(items):
        return False
    _save(new)
    return True
