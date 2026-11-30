"""Ağ/git/tarayıcı araçları (ToolLayer mixin) — Faz C3."""

from __future__ import annotations

import contextvars
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from marjio.core.journal import Journal
from marjio.policy.engine import PolicyEngine
from marjio.policy.model import Action, ActionType, Decision

from . import tools as _tools_mod  # _git_exe late binding (monkeypatch uyumu)
from .tools_base import MAX_OUTPUT, MAX_READ_BYTES, ToolResult


class ToolsWebMixin:
    _GIT_ALLOWED = {"status", "diff", "log", "show", "branch", "rev-parse"}
    # B4: `extra` ile gelen keyfi flag'ler (--output=, --exec= vb.)
    # salt-okunur git komutunu dosya yazma/kod çalıştırmaya çevirebilir.
    _GIT_SAFE_FLAGS = {
        "-s", "--short", "-b", "--branch", "--porcelain", "--untracked-files",
        "--stat", "--name-only", "--name-status", "--oneline", "--graph",
        "--decorate", "--all", "--no-color", "--cached", "--staged",
        "--check", "-n", "--max-count", "--since", "--until", "--author",
        "--format", "--pretty", "--no-patch", "-a", "-v", "--verbose",
        "--list",
    }

    def fetch_url(self, url: str, *, approved: bool = False,
                  timeout: int = 30, max_chars: int = 20000) -> ToolResult:
        """WEB okuma: URL'den içerik çeker, HTML'i metne indirger.

        docs/08 ilkesi: internet 'araştır, değiştirme'. Yalnızca GET;
        form gönderimi, giriş ve etkileşimli işlem yapılmaz.
        """
        import re
        import urllib.request
        action = Action(type=ActionType.NETWORK_READ, url=url,
                        approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        if not url.lower().startswith(("http://", "https://")):
            return ToolResult(False, "fetch_url", d.to_dict(),
                              {"error": "Yalnızca http/https desteklenir."})
        try:
            from marjio.policy.ssrf import check_url_public, SSRFError
            check_url_public(url)
        except SSRFError as e:
            return ToolResult(False, "fetch_url", d.to_dict(),
                              {"error": str(e)})
        try:
            import ssl
            try:
                import certifi
                ctx = ssl.create_default_context(cafile=certifi.where())
            except ImportError:
                ctx = ssl.create_default_context()
            req = urllib.request.Request(
                url, headers={"User-Agent": "Marjio/0.1 (research)"})
            # S29/F1 — yönlendirme hedefleri de aynı politikadan geçer;
            # aksi halde finans engeli ilk URL'i temiz gösterip aşılır.
            from marjio.policy.redirect import guarded_opener
            opener = guarded_opener(
                self.engine, approved=approved,
                handlers=(urllib.request.HTTPSHandler(context=ctx),))
            with opener.open(req, timeout=timeout) as r:
                ctype = r.headers.get("Content-Type", "")
                raw = r.read(MAX_READ_BYTES)
            charset = "utf-8"
            m = re.search(r"charset=([\w\-]+)", ctype, re.I)
            if m:
                charset = m.group(1)
            html = raw.decode(charset, errors="replace")
            title = ""
            tm = re.search(r"<title[^>]*>(.*?)</title>", html,
                           re.I | re.S)
            if tm:
                title = re.sub(r"\s+", " ", tm.group(1)).strip()[:200]
            # script/style/nav temizle, etiketleri at
            body = re.sub(r"(?is)<(script|style|noscript|svg|header|footer|nav)[^>]*>.*?</\1>",
                          " ", html)
            body = re.sub(r"(?s)<[^>]+>", " ", body)
            body = re.sub(r"&nbsp;?", " ", body)
            body = re.sub(r"&amp;", "&", body)
            body = re.sub(r"&lt;", "<", body)
            body = re.sub(r"&gt;", ">", body)
            body = re.sub(r"&quot;", '"', body)
            body = re.sub(r"&#39;|&apos;", "'", body)
            body = re.sub(r"\s+", " ", body).strip()
            truncated = len(body) > max_chars
            self.journal.append("tool", f"Web okundu: {url[:120]}",
                                data={"url": url, "title": title,
                                      "chars": len(body)})
            return ToolResult(True, "fetch_url", d.to_dict(), {
                "url": url, "title": title, "content": body[:max_chars],
                "truncated": truncated, "content_type": ctype,
            })
        except Exception as e:
            return ToolResult(False, "fetch_url", d.to_dict(),
                              {"error": str(e)})


    @classmethod
    def _git_extra_args(cls, extra: str) -> tuple[list[str], str | None]:
        """Beyaz listedeki read-only flag'leri ayır; reddedilenleri bildir."""
        out: list[str] = []
        for tok in (extra or "").split():
            if tok.startswith("--") and "=" in tok:
                key = tok.split("=", 1)[0]
                if key not in cls._GIT_SAFE_FLAGS:
                    return [], f"İzin verilmeyen git seçeneği: {key}"
            elif tok.startswith("-"):
                if tok not in cls._GIT_SAFE_FLAGS \
                        and not (tok.startswith("--max-count=")
                                 and tok[12:].isdigit()) \
                        and not (tok.startswith("-n") and tok[2:].isdigit()):
                    return [], f"İzin verilmeyen git seçeneği: {tok}"
            elif len(tok) > 500 or "\x00" in tok:
                return [], "Geçersiz git argümanı"
            out.append(tok)
        return out, None


    def git(self, repo: str, sub: str = "status", *,
            extra: str = "", approved: bool = False) -> ToolResult:
        """Salt-okunur git komutları: status/diff/log/show/branch.

        Yalnızca beyaz listedeki alt komutlar çalışır; yazma yapan
        git komutları (commit/push/reset) bu araçla yapılamaz.
        """
        p = self._resolve(repo or ".")
        action = Action(type=ActionType.READ_LOCAL, path=str(p),
                        approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        if sub not in self._GIT_ALLOWED:
            return ToolResult(False, "git", d.to_dict(), {
                "error": f"İzin verilmeyen git komutu: {sub}. "
                         f"Seçenekler: {sorted(self._GIT_ALLOWED)}"})
        git_exe = _tools_mod._git_exe()
        if not git_exe:
            return ToolResult(False, "git", d.to_dict(), {
                "error": "git bulunamadı (PATH'te yok)"})
        extra_args, err = self._git_extra_args(extra)
        if err:
            return ToolResult(False, "git", d.to_dict(), {"error": err})
        cmd = [git_exe, "-C", str(p)] + ([sub] if sub != "rev-parse"
                                     else ["rev-parse", "--abbrev-ref", "HEAD"])
        if extra_args:
            cmd += extra_args
        try:
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=30,
                encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = (proc.stdout or "") + (
                ("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
            self.journal.append("tool", f"git {sub} @ {p.name}",
                                data={"repo": str(p), "sub": sub,
                                      "rc": proc.returncode})
            return ToolResult(proc.returncode == 0, "git", d.to_dict(), {
                "repo": str(p), "sub": sub, "returncode": proc.returncode,
                "output": out[:MAX_OUTPUT],
            })
        except (OSError, subprocess.TimeoutExpired) as e:
            return ToolResult(False, "git", d.to_dict(), {"error": str(e)})


    def browser_observe(self, url: str, *, approved: bool = False,
                        timeout: int = 30,
                        arguments: dict | None = None) -> ToolResult:
        """Headless tarayıcı ile sayfa gözlemi (JS'li sayfalar için).

        fetch_url statik HTML okur; bu araç Playwright+Edge ile sayfayı
        gerçekten render eder ve metin + etkileşimli elementleri döner.
        arguments.shot=true → PNG data/browser_shots/'a kaydedilir.
        Yalnızca gözlem — tıklama/form gönderimi YAPILMAZ.
        """
        from marjio.core import browser
        action = Action(type=ActionType.NETWORK_READ, url=url,
                        approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        shot = bool((arguments or {}).get("shot"))
        res = browser.observe(url, timeout_ms=min(timeout, 60) * 1000,
                              engine=self.engine, approved=approved,
                              shot=shot)
        self.journal.append("tool", f"Tarayıcı gözlemi: {url[:120]}",
                            data={"url": url, "ok": res.get("ok"),
                                  "title": res.get("title", "")[:120]})
        return ToolResult(bool(res.get("ok")), "browser_observe",
                          d.to_dict(), res)

    # browser_act eylem → politika tipi. click/type hesap-eylemi
    # (ACCOUNT_ACTION — her modda onay), submit form gönderimi
    # (EXTERNAL_SEND — her modda onay), scroll salt-okuma
    # (NETWORK_READ — YASAK modda zaten kapalı).
    _BROWSER_ACT_TYPES = {
        "click": ActionType.ACCOUNT_ACTION,
        "type": ActionType.ACCOUNT_ACTION,
        "submit": ActionType.EXTERNAL_SEND,
        "scroll": ActionType.NETWORK_READ,
    }

    def browser_act(self, url: str, *, approved: bool = False,
                    timeout: int = 60,
                    arguments: dict | None = None) -> ToolResult:
        """Headless tarayıcıda TEK eylem — Faz 5 tam-otomasyon.

        arguments: {"action": "click|type|submit|scroll",
                    "selector": "css", "text": "görünen metin",
                    "value": "yazılacak", "direction": "down|up|left|right",
                    "amount": px}
        Her çağrı bağımsız oturumdur — model önce browser_observe ile
        elementleri görür, sonra act ile tek adım atar. Mutasyonlar
        (click/type/submit) her modda onay ister; onay kartı
        selector/metin önizlemesini gösterir.
        """
        from marjio.core import browser
        args = dict(arguments or {})
        # flat-arg toleransı — model url'yi arguments içine de koyabilir
        url = str(url or args.get("url") or "").strip()
        act_name = str(args.get("action") or args.get("op")
                       or "").strip().lower()
        atype = self._BROWSER_ACT_TYPES.get(act_name)
        if atype is None:
            return ToolResult(False, "browser_act", {}, {
                "error": f"Bilinmeyen action: {act_name!r} — "
                         "click|type|submit|scroll kullan."})
        # Onay önizlemesi — hangi elemente/ne yazılacağı karta düşer
        sel = str(args.get("selector") or "")[:120]
        txt = str(args.get("text") or "")[:80]
        val = str(args.get("value") or "")[:40]
        if act_name in ("click", "submit"):
            preview = f"{act_name} → {sel or txt or '?'}"
        elif act_name == "type":
            preview = f"type {sel or '?'} ← {val!r}"
        else:
            preview = (f"scroll {args.get('direction') or 'down'} "
                       f"{args.get('amount') or 600}px")
        action = Action(type=atype, url=url, detail=preview,
                        approved=approved)
        d, early = self._gate(action)
        if early:
            # Onay kartı önizlemesi result data'sına da düşsün
            if isinstance(early.data, dict):
                early.data["preview"] = preview
            return early
        res = browser.act(
            url, action=act_name,
            selector=sel, text=txt, value=val,
            direction=str(args.get("direction") or "down"),
            amount=int(args.get("amount") or 0),
            timeout_ms=min(timeout, 60) * 1000,
            engine=self.engine, approved=approved,
            session=str(args.get("session") or "") or None,
            shot=bool(args.get("shot")))
        self.journal.append(
            "tool", f"Tarayıcı eylemi: {act_name} {url[:100]}",
            data={"action": act_name, "url": url,
                  "preview": preview, "ok": res.get("ok"),
                  "final_url": str(res.get("url") or "")[:200],
                  "elapsed_ms": res.get("elapsed_ms"),
                  "navigated": res.get("navigated"),
                  "site_changed": res.get("site_changed"),
                  "error": str(res.get("error") or "")[:200]})
        return ToolResult(bool(res.get("ok")), "browser_act",
                          d.to_dict(), {**res, "preview": preview})


    def web_search(self, query: str, *, approved: bool = False,
                   max_results: int = 8) -> ToolResult:
        """DuckDuckGo HTML araması → başlık+URL listesi.

        Derin araştırmanın ilk adımı: sonuç URL'leri fetch_url ile
        tek tek okunur. Yalnızca GET, oturum/giriş yok.
        """
        import re
        import urllib.parse
        import urllib.request
        q = (query or "").strip()
        if not q:
            return ToolResult(False, "web_search", {"allowed": False},
                              {"error": "Sorgu boş"})
        url = ("https://lite.duckduckgo.com/lite/?q="
               + urllib.parse.quote(q))
        action = Action(type=ActionType.NETWORK_READ, url=url,
                        approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        try:
            import ssl
            try:
                import certifi
                ctx = ssl.create_default_context(cafile=certifi.where())
            except ImportError:
                ctx = ssl.create_default_context()
            req = urllib.request.Request(
                url, headers={"User-Agent": "Marjio/0.1 (research)"})
            opener = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=ctx))
            with opener.open(req, timeout=30) as r:
                html = r.read(MAX_READ_BYTES).decode("utf-8", "replace")
            # lite.duckduckgo.com: <a rel="nofollow" href="..."
            #   class='result-link'>başlık</a>
            results = []
            for m in re.finditer(
                    r"<a[^>]+class=['\"]result-link['\"][^>]*>"
                    r"(.*?)</a>", html, re.S | re.I):
                block = m.group(0)
                hm = re.search(r'href="([^"]+)"', block)
                if not hm:
                    continue
                href, title = hm.group(1), m.group(1)
                title = re.sub(r"<[^>]+>", "", title).strip()
                um = re.search(r"uddg=([^&]+)", href)
                if um:
                    href = urllib.parse.unquote(um.group(1))
                if title and href.startswith("http"):
                    results.append({"title": title[:200], "url": href})
                if len(results) >= max_results:
                    break
            # result-link bulunamazsa bing b_algo'ya düş
            if not results:
                for m in re.finditer(
                        r'<li class="b_algo".*?<h2><a href="([^"]+)"[^>]*>'
                        r'(.*?)</a>', html, re.S):
                    href = m.group(1)
                    title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
                    if title and href.startswith("http"):
                        results.append({"title": title[:200],
                                        "url": href})
                    if len(results) >= max_results:
                        break
            # lite.duckduckgo.com: sonuç başına result-snippet hücresi —
            # kaynak kartlarında özet göstermek için eşleştir
            snippets = []
            for m in re.finditer(
                    r"<td[^>]+class=['\"]result-snippet['\"][^>]*>"
                    r"(.*?)</td>", html, re.S | re.I):
                sn = re.sub(r"<[^>]+>", "", m.group(1))
                sn = re.sub(r"\s+", " ", sn).strip()
                if sn:
                    snippets.append(sn[:300])
            for i, r in enumerate(results):
                if i < len(snippets):
                    r["snippet"] = snippets[i]
            self.journal.append("tool", f"Web arama: {q[:80]}",
                                data={"query": q, "count": len(results)})
            return ToolResult(True, "web_search", d.to_dict(), {
                "query": q, "results": results,
            })
        except Exception as e:
            return ToolResult(False, "web_search", d.to_dict(),
                              {"error": str(e)})


    def gmail(self, arguments: dict | None = None, *,
              approved: bool = False) -> ToolResult:
        """Gmail okuma/gönderme — Google OAuth ile bağlı hesap.

        arguments: {"action": "list"|"read"|"send"|"search",
                    "to","subject","body","cc","bcc","message_id",
                    "query","max_results","label_ids"}
        list/search/read → NETWORK_READ; send → EXTERNAL_SEND
        (yüksek risk — onay akışından geçer).
        """
        from marjio.core import gmail as _gmail
        args = dict(arguments or {})
        action = str(args.get("action") or args.get("op")
                     or "").strip().lower()
        if action in ("send", "gonder", "yaz"):
            atype = ActionType.EXTERNAL_SEND
        else:
            atype = ActionType.NETWORK_READ
        act = Action(type=atype,
                     url=f"gmail:{action or 'list'}",
                     approved=approved)
        d, early = self._gate(act)
        if early:
            return early
        try:
            if action in ("", "list", "inbox", "okut", "oku"):
                res = _gmail.list_messages(
                    query=str(args.get("query") or ""),
                    max_results=int(args.get("max_results") or 10),
                    label_ids=str(args.get("label_ids") or "INBOX"))
                kind = "list"
            elif action == "search":
                res = _gmail.list_messages(
                    query=str(args.get("query") or args.get("q") or ""),
                    max_results=int(args.get("max_results") or 10),
                    label_ids=str(args.get("label_ids") or ""))
                kind = "search"
            elif action == "read":
                res = _gmail.read_message(
                    str(args.get("message_id") or args.get("id") or ""))
                kind = "read"
            elif action in ("send", "gonder", "yaz"):
                res = _gmail.send_message(
                    to=str(args.get("to") or ""),
                    subject=str(args.get("subject") or ""),
                    body=str(args.get("body") or args.get("content") or ""),
                    cc=str(args.get("cc") or ""),
                    bcc=str(args.get("bcc") or ""))
                kind = "send"
            else:
                return ToolResult(
                    False, "gmail", d.to_dict(),
                    {"error": f"Bilinmeyen gmail action: {action!r} — "
                              "list|read|search|send kullan."})
            self.journal.append("tool", f"Gmail {kind}",
                                data={"action": kind})
            return ToolResult(True, "gmail", d.to_dict(),
                              {"action": kind, **(res if isinstance(res, dict)
                                                  else {"result": res})})
        except _gmail.GmailError as e:
            return ToolResult(False, "gmail", d.to_dict(),
                              {"error": str(e)})
        except Exception as e:
            return ToolResult(False, "gmail", d.to_dict(),
                              {"error": str(e)})

