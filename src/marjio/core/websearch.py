"""Web research engine — Tavily/Exa + DuckDuckGo built-in."""
from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
SEARCH_FILE = ROOT / "data" / "websearch.json"
LOG_FILE = ROOT / "data" / "websearch_log.jsonl"
CONFIG_FILE = ROOT / "data" / "websearch_config.json"
TTL_SEC = 2 * 3600


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str = ""
    score: float = 0.0
    provider: str = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {"title": self.title, "url": self.url,
                "snippet": self.snippet, "score": round(self.score, 3),
                "provider": self.provider}


def _get_bytes(req: urllib.request.Request, timeout: int = 15) -> bytes | None:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(1_000_000)
    except Exception:
        return None


def _unescape(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s)


class WebSearchEngine:
    def __init__(self) -> None:
        self._cache: dict[str, Any] = {}
        self._cache_ts = 0.0

    # -- config ----------------------------------------------------------

    @staticmethod
    def get_config() -> dict[str, Any]:
        try:
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def set_config(self, key: str, value: Any) -> bool:
        d = self.get_config()
        d[key] = value
        try:
            CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
            return True
        except Exception:
            return False

    @staticmethod
    def provider_list() -> list[dict[str, Any]]:
        return [
            {"id": "tavily", "name": "Tavily", "env": "TAVILY_API_KEY"},
            {"id": "exa", "name": "Exa", "env": "EXA_API_KEY"},
            {"id": "duckduckgo", "name": "DuckDuckGo (built-in)", "env": ""},
        ]

    # -- cache -----------------------------------------------------------

    def _cache_load(self) -> None:
        if time.time() - self._cache_ts > 60:
            try:
                d = json.loads(SEARCH_FILE.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    self._cache = d
            except Exception:
                pass
            self._cache_ts = time.time()

    def _cache_save(self) -> None:
        try:
            SEARCH_FILE.parent.mkdir(parents=True, exist_ok=True)
            SEARCH_FILE.write_text(json.dumps(self._cache, ensure_ascii=False,
                                              indent=1), encoding="utf-8")
        except Exception:
            pass

    # -- logging ---------------------------------------------------------

    @staticmethod
    def _log(rec: dict[str, Any]) -> None:
        try:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            rec.setdefault("ts", time.time())
            from marjio.core.rotate import rotate_if_big
            rotate_if_big(LOG_FILE, 5 * 1024 * 1024, keep=3)
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    # -- env + providers --------------------------------------------------

    @staticmethod
    def _env_key(env: str) -> str:
        v = os.environ.get(env, "").strip()
        if not v and env.lower() in WebSearchEngine.get_config():
            v = str(WebSearchEngine.get_config()[env.lower()]).strip()
        return v

    @classmethod
    def providers(cls) -> list[str]:
        out = []
        for p in cls.provider_list():
            if p["env"] and not cls._env_key(p["env"]):
                continue
            out.append(p["id"])
        if "duckduckgo" not in out:
            out.append("duckduckgo")
        return out

    # -- provider impls ---------------------------------------------------

    def _ddg_search(self, query: str, limit: int) -> list[SearchResult]:
        url = ("https://html.duckduckgo.com/html/?q="
               + urllib.parse.quote_plus(query))
        ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
        req = urllib.request.Request(url, headers={"User-Agent": ua})
        body = _get_bytes(req)
        if not body:
            return []
        text = body.decode("utf-8", "replace")
        results = []
        for m in re.finditer(
                r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)<\/a>'
                r'(?:.*?)<a[^>]+class="result__snippet"[^>]+>(.*?)<\/a>',
                text, re.S):
            link, title_h, snippet_h = m.groups()
            link = html.unescape(link)
            if link.startswith("//duckduckgo.com/l/?uddg="):
                q = urllib.parse.parse_qs(
                    urllib.parse.urlparse(link).query).get("uddg", [""])[0]
                link = urllib.parse.unquote(q)
            title = re.sub(r"\s+", " ",
                           _unescape(title_h)).strip()
            snippet = re.sub(r"\s+", " ",
                             _unescape(snippet_h)).strip()
            if link and title and not any(r.url == link for r in results):
                results.append(SearchResult(title=title, url=link,
                                            snippet=snippet[:300],
                                            provider="duckduckgo"))
            if len(results) >= limit:
                break
        return results

    def _tavily_search(self, query: str, limit: int) -> list[SearchResult]:
        key = self._env_key("TAVILY_API_KEY")
        if not key:
            return []
        req = urllib.request.Request(
            "https://api.tavily.com/search",
            data=json.dumps({"api_key": key, "query": query,
                             "max_results": limit,
                             "search_depth": "basic"}).encode(),
            headers={"Content-Type": "application/json"})
        data = json.loads(_get_bytes(req) or b"{}")
        return [SearchResult(title=r.get("title", ""), url=r.get("url", ""),
                             snippet=r.get("content", "")[:300],
                             provider="tavily")
                for r in data.get("results", [])[:limit]]

    def _exa_search(self, query: str, limit: int) -> list[SearchResult]:
        key = self._env_key("EXA_API_KEY")
        if not key:
            return []
        req = urllib.request.Request(
            "https://api.exa.ai/search",
            data=json.dumps({"apiKey": key, "query": query,
                             "numResults": limit, "text": True,
                             "type": "keyword"}).encode(),
            headers={"Content-Type": "application/json"})
        data = json.loads(_get_bytes(req) or b"{}")
        return [SearchResult(title=r.get("title", ""), url=r.get("url", ""),
                             snippet=(r.get("text") or "")[:300],
                             provider="exa")
                for r in data.get("results", [])[:limit]]

    # -- API -----------------------------------------------------------------

    def search(self, query: str, limit: int = 5, *,
               force: bool = False) -> list[dict[str, Any]]:
        q = query.strip()
        if not q:
            return []
        self._cache_load()
        ckey = q.lower()
        cached = self._cache.get(ckey)
        if not force and cached and \
                cached.get("ts", 0) > time.time() - TTL_SEC:
            return cached["results"]
        self._log({"event": "search", "query": q})
        for prov in self.providers():
            fn = {"tavily": self._tavily_search,
                  "exa": self._exa_search,
                  "duckduckgo": self._ddg_search}.get(prov)
            try:
                results = fn(q, limit)
            except Exception as e:
                self._log({"event": "error", "provider": prov, "query": q,
                           "error": str(e)})
                continue
            if results:
                for r in results:
                    r.provider = prov
                self._cache[ckey] = {
                    "ts": time.time(),
                    "results": [r.to_dict() for r in results]}
                self._cache_save()
                return [r.to_dict() for r in results]
        self._log({"event": "no_results", "query": q})
        return []

    def fetch_url(self, url: str, max_chars: int = 4000,
                  timeout: int = 20) -> dict[str, Any]:
        # /api/webfetch keyfi URL alır — file:// gibi şemalarla yerel
        # dosya okunmasını engelle (tools_web.fetch_url ile aynı kural).
        if not str(url or "").lower().startswith(("http://", "https://")):
            return {"title": "", "text": "",
                    "error": "Yalnızca http/https desteklenir."}
        try:
            from marjio.policy.ssrf import check_url_public, SSRFError
            check_url_public(url)
        except SSRFError as e:
            return {"title": "", "text": "", "error": str(e)}
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                               "AppleWebKit/537.36")})
            data = _get_bytes(req, timeout=timeout)
            if not data:
                return {"title": "", "text": "", "error": "gecis bilinmiyor"}
            text = re.sub(r"(?s)<script[^>]*>.*?<\/script>", " ",
                          data.decode("utf-8", "replace"))
            text = re.sub(r"(?s)<style[^>]*>.*?<\/style>", " ", text)
            m = re.search(r"(?s)<title[^>]*>(.*?)<\/title>", text)
            title = html.unescape(re.sub(r"\s+", " ", _unescape(m.group(1))).strip())[:300] if m else ""
            body = re.sub(r"(?s)<[^>]+>", " ", text)
            body = re.sub(r"[ \t]+", " ", body)
            body = re.sub(r"\n\s*\n+", "\n\n", body)
            return {"title": title, "text": body[:max_chars].strip(), "url": url}
        except Exception as e:
            self._log({"event": "fetch_error", "url": url, "error": str(e)})
            return {"title": "", "text": "", "error": str(e)}


websearch = WebSearchEngine()
