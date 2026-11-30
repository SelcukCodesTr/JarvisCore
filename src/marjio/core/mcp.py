"""MCP (Model Context Protocol) istemcisi — stdio JSON-RPC.

Yapılandırılmış MCP sunucularını (data/mcp_servers.json) yönetir:
  - initialize + tools/list keşfi
  - tools/call ile araç çalıştırma
  - süreç yaşam döngüsü (lazy başlat, hata olursa yeniden dene)

Her MCP çağrısı Marjio tarafında PolicyEngine kapısından geçer
(_dispatch_mcp → ActionType.RUN_COMMAND) — MCP sunucusu güvenilse bile
araç bazlı onay/risk kuralları uygulanır.
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
FILE = DATA / "mcp_servers.json"
PROTOCOL_VERSION = "2024-11-05"
CALL_TIMEOUT = 60


class MCPError(Exception):
    pass


class MCPConnection:
    """Tek bir MCP sunucusuyla stdio üzerinden JSON-RPC oturumu."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.cfg = cfg
        self.proc: subprocess.Popen | None = None
        self._id = 0
        self._lock = threading.Lock()
        self._rx: "queue.Queue[dict]" = queue.Queue()
        self._reader: threading.Thread | None = None
        self.tools: list[dict] = []
        self.tools_ts = 0.0

    # ---------- süreç ----------

    def _spawn(self) -> None:
        self.close()
        cmd = [str(self.cfg["command"])] + [str(a) for a in
                                            self.cfg.get("args", [])]
        env = dict(**__import__("os").environ)
        env.update({k: str(v) for k, v in
                    (self.cfg.get("env") or {}).items()})
        si = None
        _si_cls = getattr(subprocess, "STARTUPINFO", None)
        if _si_cls is not None:
            si = _si_cls()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 0  # SW_HIDE
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            startupinfo=si)
        self._reader = threading.Thread(target=self._read_loop,
                                        daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        proc = self.proc
        if proc is None or proc.stdout is None:
            return
        for raw in proc.stdout:
            try:
                msg = json.loads(raw.decode("utf-8", "replace").strip())
                if isinstance(msg, dict):
                    self._rx.put(msg)
            except Exception:
                continue

    def close(self) -> None:
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except Exception:
                    self.proc.kill()
        except Exception:
            pass
        self.proc = None

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # ---------- JSON-RPC ----------

    def _request(self, method: str, params: dict | None = None,
                 timeout: int = CALL_TIMEOUT) -> dict:
        if not self.alive():
            self._spawn()
        with self._lock:
            self._id += 1
            rid = self._id
            msg = {"jsonrpc": "2.0", "id": rid, "method": method}
            if params is not None:
                msg["params"] = params
            try:
                self.proc.stdin.write(
                    (json.dumps(msg) + "\n").encode("utf-8"))
                self.proc.stdin.flush()
            except (OSError, ValueError) as e:
                raise MCPError(f"İstek yazılamadı: {e}")
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                resp = self._rx.get(timeout=max(0.1, deadline
                                               - time.time()))
            except queue.Empty:
                break
            if resp.get("id") == rid:
                if "error" in resp:
                    err = resp["error"]
                    raise MCPError(err.get("message", str(err)))
                return resp.get("result") or {}
        raise MCPError(f"'{method}' zaman aşımı")

    def _notify(self, method: str) -> None:
        if not self.alive():
            return
        try:
            self.proc.stdin.write(
                (json.dumps({"jsonrpc": "2.0", "method": method})
                 + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except Exception:
            pass

    # ---------- MCP metotları ----------

    def ensure_ready(self) -> None:
        """initialize + initialized bildirimi (idempotent değil —
        her _spawn sonrası bir kez çağrılmalı)."""
        if self.tools:
            return
        self._request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "marjio", "version": "0.1.0"},
        }, timeout=30)
        self._notify("notifications/initialized")

    def refresh_tools(self) -> list[dict]:
        self.ensure_ready()
        res = self._request("tools/list", timeout=30)
        self.tools = res.get("tools") or []
        self.tools_ts = time.time()
        return self.tools

    def call(self, tool: str, arguments: dict | None = None,
             timeout: int = CALL_TIMEOUT) -> dict:
        self.ensure_ready()
        return self._request("tools/call",
                             {"name": tool,
                              "arguments": arguments or {}},
                             timeout=timeout)


class MCPManager:
    """Kayıtlı MCP sunucularının koleksiyonu (data/mcp_servers.json)."""

    def __init__(self, path: Path | str = FILE) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conns: dict[str, MCPConnection] = {}
        self._probes: dict[str, dict] = {}

    # ---------- kayıt defteri ----------

    def _load(self) -> list[dict]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, list) else []
        except Exception:
            return []

    def _save(self, items: list[dict]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    def list_servers(self) -> list[dict]:
        return self._load()

    # v2.2.8 — argüman hijyeni: Popen shell'siz çalıştığı için enjeksiyon
    # yüzeyi dar, ama interpreter/launcher "inline çalıştır" flag'leri
    # (npx -c, python -c, node -e, uv --with vb.) keyfi kod demektir.
    # install_hint parse'ı serbest metinden geldiği için add_server
    # tek huni olarak doğrular.
    _INLINE_EXEC = {"-c", "--eval", "-e", "--command", "--call"}
    _INTERPRETERS = {"python", "python3", "node", "uv", "npx", "npm",
                     "pnpm", "yarn", "bun", "deno"}

    @staticmethod
    def _bin_name(command: str) -> str:
        return Path(str(command)).name.lower().removesuffix(".exe")

    @classmethod
    def _check_args(cls, command: str, args: list | None) -> None:
        bin_name = cls._bin_name(command)
        for a in args or []:
            s = str(a)
            if not s or any(ord(c) < 32 for c in s):
                raise ValueError(f"Geçersiz MCP argümanı: {s!r}")
            if bin_name in cls._INTERPRETERS and s in cls._INLINE_EXEC:
                raise ValueError(
                    f"'{bin_name} {s}' inline kod çalıştırır — "
                    "MCP argümanı olarak kabul edilmez")

    def add_server(self, *, name: str, command: str,
                   args: list | None = None,
                   env: dict | None = None) -> dict:
        self._check_args(command, args)
        items = self._load()
        sid = "".join(c if c.isalnum() or c in "-_"
                      else "-" for c in name.lower()).strip("-")[:30] \
            or "srv"
        base, n = sid, 2
        while any(s.get("id") == sid for s in items):
            sid = f"{base}-{n}"
            n += 1
        rec = {"id": sid, "name": name, "command": command,
               "args": args or [], "env": env or {}, "enabled": True}
        items.append(rec)
        self._save(items)
        return rec

    def remove_server(self, sid: str) -> bool:
        conn = self._conns.pop(sid, None)
        if conn:
            conn.close()
        items = self._load()
        new = [s for s in items if s.get("id") != sid]
        if len(new) == len(items):
            return False
        self._save(new)
        return True

    def _set_fail_ts(self, sid: str, ts: float | None,
                     count: int = 0) -> None:
        """Sunucu kaydına fail_ts/fail_count yaz (ts=None → temizle)."""
        items = self._load()
        changed = False
        for s in items:
            if s.get("id") == sid:
                if ts is None:
                    changed = (s.pop("fail_ts", None) is not None
                               or s.pop("fail_count", None) is not None)
                else:
                    changed = (s.get("fail_ts") != ts
                               or s.get("fail_count") != count)
                    s["fail_ts"], s["fail_count"] = ts, count
        if changed:
            self._save(items)

    def _set_tool_count(self, sid: str, n: int,
                        ts: float | None = None) -> None:
        """Son bilinen araç sayısını + tarama zamanını kayda yazar —
        envanter ucu (capabilities) spawn/refresh ödemeden sayıyı ve
        'son tarama' bilgisini gösterebilsin."""
        items = self._load()
        changed = False
        for s in items:
            if s.get("id") == sid:
                if s.get("tool_count") != n:
                    s["tool_count"] = n
                    changed = True
                t = ts if ts is not None else time.time()
                if s.get("tools_ts") != t:
                    s["tools_ts"] = t
                    changed = True
        if changed:
            self._save(items)

    def set_enabled(self, sid: str, enabled: bool) -> bool:
        items = self._load()
        for s in items:
            if s.get("id") == sid:
                s["enabled"] = bool(enabled)
                if enabled:
                    s.pop("fail_ts", None)
                    s.pop("fail_count", None)
                self._save(items)
                if not enabled:
                    conn = self._conns.pop(sid, None)
                    if conn:
                        conn.close()
                return True
        return False

    # ---------- bağlantı + araçlar ----------

    def _server(self, sid: str) -> MCPConnection | None:
        cfg = next((s for s in self._load()
                    if s.get("id") == sid and s.get("enabled")), None)
        if not cfg:
            return None
        conn = self._conns.get(sid)
        if conn is None:
            conn = MCPConnection(cfg)
            self._conns[sid] = conn
        return conn

    # Ardışık başarısız bağlanma denemeleri için üstel geri-çekilme —
    # ölü bir sunucu her /api/capabilities çağrısında ~30sn
    # initialize timeout'u ödetiyordu (2026-11-27: Memory sunucusu).
    # 120sn'den başlar, her başarısızlıkta ikiye katlanır, 30dk'da durur.
    _FAIL_COOLDOWN = 120.0
    _FAIL_COOLDOWN_MAX = 1800.0

    def all_tools(self, *, refresh: bool = False) -> list[dict]:
        """[{server, name, description, inputSchema}] tüm sunucular."""
        out = []
        now = time.time()
        for cfg in self._load():
            if not cfg.get("enabled"):
                continue
            conn = self._server(cfg["id"])
            if conn is None:
                continue
            fail_ts = getattr(conn, "fail_ts", 0.0) \
                or float(cfg.get("fail_ts") or 0)
            fail_n = int(getattr(conn, "fail_count", 0)
                         or cfg.get("fail_count") or 0)
            cooldown = min(self._FAIL_COOLDOWN * (2 ** max(0, fail_n - 1)),
                           self._FAIL_COOLDOWN_MAX)
            if (not refresh and fail_ts
                    and now - fail_ts < cooldown):
                tools = conn.tools or []
            else:
                try:
                    if refresh or now - conn.tools_ts > 300:
                        tools = conn.refresh_tools()
                    else:
                        tools = conn.tools or conn.refresh_tools()
                except Exception:
                    # Bağlantıyı atma — fail_ts koyup bekle;
                    # soğuma bitince bir kez daha denenir.
                    # Kayıt defterine de yazılır: backend
                    # restart'ı soğumayı sıfırlamasın.
                    conn.fail_ts = now
                    conn.fail_count = fail_n + 1
                    self._set_fail_ts(cfg["id"], now,
                                      conn.fail_count)
                    conn.close()
                    tools = []
                else:
                    if cfg.get("fail_ts"):
                        self._set_fail_ts(cfg["id"], None, 0)
                        conn.fail_ts = 0.0
                        conn.fail_count = 0
                    self._set_tool_count(cfg["id"], len(tools),
                                         conn.tools_ts or time.time())
            for t in tools:
                out.append({"server": cfg["id"],
                            "server_name": cfg.get("name", cfg["id"]),
                            "name": t.get("name", ""),
                            "description": t.get("description", ""),
                            "inputSchema": t.get("inputSchema") or {}})
        return out

    def call(self, sid: str, tool: str,
             arguments: dict | None = None) -> dict:
        conn = self._server(sid)
        if conn is None:
            return {"ok": False, "error": f"MCP sunucusu yok/kapalı: {sid}"}
        try:
            res = conn.call(tool, arguments)
            return {"ok": True, "result": res}
        except Exception as e:
            # süreç ölmüş olabilir — bağlantıyı sıfırla, bir kez dene
            self._conns.pop(sid, None)
            conn2 = self._server(sid)
            try:
                if conn2 is None:
                    return {"ok": False, "error": str(e)}
                res = conn2.call(tool, arguments)
                return {"ok": True, "result": res}
            except Exception as e2:
                return {"ok": False, "error": str(e2)}

    @staticmethod
    def _tool_score(t: dict, query: str) -> int:
        """Sorgu ile araç adı/açıklaması arasındaki basit kelime
        örtüşmesi — MCP envanteri 70+ araca çıkınca ilk-N listeleme
        alakasız araçları öne çıkarıyordu; ilgisizler prompt'a
        girmesin diye alaka sıralaması."""
        import re as _re
        text = (f"{t.get('server_name', '')} {t.get('name', '')} "
                f"{(t.get('description') or '').splitlines()[0]}").lower()
        score = 0
        for tok in set(_re.findall(r"[a-zA-ZçğıöşüÇĞİÖŞÜ]{3,}",
                                   query.lower())):
            if tok in text:
                score += 2 if tok in (t.get("name", "").lower()
                                      + " " + t.get("server", "")
                                      .lower()) else 1
        return score

    def describe_for_prompt(self, query: str | None = None,
                            limit: int = 20) -> str:
        """Modele gösterilecek MCP araç listesi (sistem promptu eki).

        query verilirse araçlar alaka sırasına dizilir — 70+ MCP
        aracı varken limit ilk-N kesmesi Context7 gibi yeni
        sunucuları görünmez kılıyordu."""
        tools = self.all_tools()
        if not tools:
            return ""
        if query:
            tools = sorted(
                tools,
                key=lambda t: (-self._tool_score(t, query),
                               t.get("server", ""), t.get("name", "")))
        lines = ["MCP araçları (harici sunucular — "
                 "`mcp:<sunucu>:<araç>` adlarıyla çağrılır; "
                 "\"arguments\" alanına JSON argümanları koy):"]
        for t in tools[:limit]:
            desc = (t["description"] or "").split("\n")[0][:90]
            lines.append(f"- mcp:{t['server']}:{t['name']} — {desc}")
        if len(tools) > limit:
            lines.append(f"- … +{len(tools) - limit} araç daha "
                         "(liste sınırlı — ihtiyaç duyulan sunucunun "
                         "araçları üstte)")
        return "\n".join(lines)

    def probe(self, sid: str, timeout: float = 15.0) -> dict:
        """Sunucuyu gerçekten başlatıp initialize + tools/list dener.

        Kayıt ≠ bağlantı: bozuk komut 'eklendi' gibi görünmesin diye
        sağlık kontrolü ayrı süreçte yapılır; sonuç _probes'ta tutulur
        ve status() üzerinden UI'a yansır."""
        cfg = next((s for s in self._load() if s.get("id") == sid), None)
        if cfg is None:
            return {"ok": False, "missing": True,
                    "error": "sunucu bulunamadı"}
        if not cfg.get("enabled", True):
            res = {"ok": False, "error": "sunucu kapalı"}
        else:
            conn = MCPConnection(cfg)
            try:
                conn._request("initialize", {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "marjio-probe",
                                   "version": "0.1.0"},
                }, timeout=timeout)
                conn._notify("notifications/initialized")
                out = conn._request("tools/list", timeout=timeout)
                tools = out.get("tools") or []
                res = {"ok": True, "tools": len(tools),
                       "tool_names": [t.get("name", "") for t in tools][:25]}
                self._set_tool_count(sid, len(tools))
            except Exception as e:
                res = {"ok": False, "error": str(e)[:300]}
            finally:
                conn.close()
        res["ts"] = time.time()
        self._probes[sid] = res
        return res

    def cached_tools(self) -> list[dict]:
        """all_tools() ile aynı şekil ama SÜREÇ BAŞLATMAZ/refresh
        tetiklemez — yalnızca bellekteki conn.tools'tan okur.
        Sık endpoint'ler (GET /api/mcp) için; ilk tarama 🔄 ile yapılır."""
        out = []
        for cfg in self._load():
            if not cfg.get("enabled"):
                continue
            conn = self._conns.get(cfg["id"])
            for t in (conn.tools if conn else []):
                out.append({"server": cfg["id"],
                            "server_name": cfg.get("name", cfg["id"]),
                            "name": t.get("name", ""),
                            "description": t.get("description", ""),
                            "inputSchema": t.get("inputSchema") or {}})
        return out

    def tool_count_cached(self) -> int:
        """Son bilinen MCP araç sayısı — süreç spawn ETMEZ, araç
        listesi çekmez. /api/capabilities gibi sık endpoint'ler
        için; canlı conn varsa onun tools'u, yoksa kayıttaki
        tool_count kullanılır."""
        total = 0
        for cfg in self._load():
            if not cfg.get("enabled"):
                continue
            conn = self._conns.get(cfg["id"])
            n = len(conn.tools) if conn and conn.tools \
                else int(cfg.get("tool_count") or 0)
            total += n
        return total

    def status(self) -> list[dict]:
        out = []
        for cfg in self._load():
            conn = self._conns.get(cfg["id"])
            out.append({"id": cfg["id"], "name": cfg.get("name"),
                        "command": cfg.get("command"),
                        "args": cfg.get("args") or [],
                        "enabled": cfg.get("enabled", True),
                        "connected": bool(conn and conn.alive()),
                        "tools": (len(conn.tools) if conn and conn.tools
                                  else int(cfg.get("tool_count") or 0)),
                        "tools_ts": cfg.get("tools_ts"),
                        "fail_count": int(cfg.get("fail_count") or 0),
                        "probe": self._probes.get(cfg["id"])})
        return out

    def shutdown(self) -> None:
        for conn in self._conns.values():
            conn.close()
        self._conns.clear()


mcp = MCPManager()


# ---------- tıkanma analizi + onaylı kurulum (v2.2.20) ----------
#
# PLAN-2.3.5: journal + mcp_servers.json üzerinden tekrarlayan
# tıkanmaları kümeler, katalogdaki vetted MCP sunucularını eşler.
# Kurulum yalnızca açık POST ile (kullanıcı onayı) yapılır; argüman
# hijyeni add_server → _check_args (v2.2.8) hunısından geçer.

import re as _re
import shutil as _shutil
import sys as _sys

MCP_CATALOG: list[dict[str, Any]] = [
    {"id": "fetch", "name": "Fetch — web sayfası çekme",
     "desc": "URL'den sayfa içeriği çeker (PyPI: mcp-server-fetch).",
     "command": _sys.executable, "args": ["-m", "mcp_server_fetch"],
     "pip_pkg": "mcp-server-fetch",
     "keywords": ["web", "internet", "site", "sayfa", "fetch",
                  "araştır", "haber", "fiyat", "içerik çek"]},
    {"id": "sqlite", "name": "SQLite — veritabanı",
     "desc": "SQLite dosyasında sorgu/şema araçları (mcp-server-sqlite).",
     "command": _sys.executable,
     "args": ["-m", "mcp_server_sqlite", "--db-path", "{db}"],
     "pip_pkg": "mcp-server-sqlite", "requires": ["db"],
     "keywords": ["sqlite", "veritabanı", "database", "db", "sql"]},
    {"id": "git-mcp", "name": "Git — repo araçları",
     "desc": "Commit/diff/log gibi git işlemleri (mcp-server-git).",
     "command": _sys.executable,
     "args": ["-m", "mcp_server_git", "--repository", "{repo}"],
     "pip_pkg": "mcp-server-git", "requires": ["repo"],
     "keywords": ["git", "repo", "depo", "commit", "branch"]},
    {"id": "time", "name": "Time — saat/tarih dönüşümleri",
     "desc": "Zaman dilimi ve format dönüşümleri (mcp-server-time).",
     "command": _sys.executable, "args": ["-m", "mcp_server_time"],
     "pip_pkg": "mcp-server-time",
     "keywords": ["saat", "zaman", "tarih", "time", "timezone"]},
    {"id": "filesystem", "name": "Filesystem — dosya yöneticisi",
     "desc": "Klasör/dosya listeleme-okuma-yazma (Node gerekli).",
     "command": "npx", "args": ["-y",
        "@modelcontextprotocol/server-filesystem", "{path}"],
     "runtime": "node", "requires": ["path"],
     "keywords": ["dosya", "file", "klasör", "directory", "klasorde"]},
    {"id": "memory", "name": "Memory — kalıcı hafıza",
     "desc": "Bilgi grafiği tabanlı uzun vadeli bellek (Node gerekli).",
     "command": "npx", "args": ["-y",
        "@modelcontextprotocol/server-memory"],
     "runtime": "node",
     "keywords": ["bellek", "memory", "hatırla", "unutma", "hafıza"]},
    {"id": "github", "name": "GitHub — repo/issue/pr",
     "desc": "GitHub API araçları; GITHUB_TOKEN env gerekir (Node gerekli).",
     "command": "npx", "args": ["-y",
        "@modelcontextprotocol/server-github"],
     "runtime": "node", "env": {"GITHUB_TOKEN": ""},
     "keywords": ["github", "issue", "pull request", "repo"]},
]

_ERR_RE = _re.compile(
    r"hata|error|fail|exception|traceback|başarısız|timeout|"
    r"time.?out|reddedildi|not found|bulunamadı", _re.I)
_PATH_RE = _re.compile(r"[A-Za-z]:\\[^\s\"']+|/[\w./-]+")
_NUM_RE = _re.compile(r"\d+")


_TOKDIGIT_RE = _re.compile(r"\b\w*\d\w*\b")


def _sig(text: str) -> str:
    """Kümeleme için normalize imza: yol/token maskeli, 80 kr."""
    s = _PATH_RE.sub("<yol>", text.lower())
    s = _TOKDIGIT_RE.sub("<t>", s)
    s = _NUM_RE.sub("N", s)
    return _re.sub(r"\s+", " ", s).strip()[:80]


def _find_node() -> dict[str, str] | None:
    """node.exe + npx-cli.js çözer.

    shutil.which yetmez: backend eski PATH env'iyle açılmış olabilir
    (node sonradan kurulduysa). Bilinen kurulum köklerine de bakar:
    Program Files, nvm, volta, fnm."""
    import glob as _glob
    import os as _os
    from pathlib import Path as _P
    cands: list[str] = []
    for exe in ("node.exe", "node"):
        w = _shutil.which(exe)
        if w:
            cands.append(w)
    pf = _os.environ.get("ProgramFiles", r"C:\Program Files")
    local = _os.environ.get("LOCALAPPDATA", "")
    appdata = _os.environ.get("APPDATA", "")
    roots = [
        _os.path.join(pf, "nodejs"),
        _os.path.join(local, "Programs", "nodejs"),
        _os.path.join(appdata, "nvm"),          # nvm-windows
        _os.path.join(local, "Volta", "tools", "image", "node"),
        _os.path.join(local, "fnm_multishells"),
    ]
    for r in roots:
        cands.append(_os.path.join(r, "node.exe"))
        cands.extend(_glob.glob(_os.path.join(r, "*", "node.exe")))
        cands.extend(_glob.glob(_os.path.join(r, "*", "*", "node.exe")))
    seen = set()
    for c in cands:
        if not c or c in seen or not _P(c).exists():
            continue
        seen.add(c)
        npx = _P(c).parent / "node_modules" / "npm" / "bin" / "npx-cli.js"
        if npx.exists():
            return {"node": c, "npx": str(npx)}
    return None


def catalog() -> list[dict[str, Any]]:
    """Katalog + kurulum durumu. Node tabanlılar runtime yoksa
    'runtime_missing' işaretlenir."""
    installed_ids = {s.get("name", "").lower() for s in mcp.list_servers()}
    node = _find_node()
    out = []
    for c in MCP_CATALOG:
        item = {k: v for k, v in c.items() if k != "keywords"}
        item["keywords"] = list(c["keywords"])
        # S7 — 'git-mcp' gibi id'ler add_server adında geçmeyebilir;
        # id, görünen ad ve anahtar kelimelerin normalize edilmiş
        # biçimlerini karşılaştır.
        cid = str(c["id"]).lower().replace("_", "-")
        aliases = {cid, str(c.get("name", "")).lower().replace("_", "-")}
        aliases.update(str(k).lower().replace("_", "-")
                       for k in c.get("keywords", []))
        item["installed"] = any(
            alias == n or alias in n.replace("_", "-") or
            n.replace("_", "-") in alias
            for alias in aliases for n in installed_ids
        )
        if c.get("runtime") == "node" and not node:
            item["runtime_missing"] = "node"
        out.append(item)
    return out


def _catalog_entry(cid: str) -> dict[str, Any]:
    for c in MCP_CATALOG:
        if c["id"] == cid:
            return c
    raise KeyError(cid)


def install_catalog(cid: str, *,
                    vars: dict[str, str] | None = None) -> dict[str, Any]:
    """Katalog adayını onayla → MCPManager.add_server.

    `{db}`/`{repo}`/`{path}` placeholder'ları vars ile doldurulur;
    eksik zorunlu değişken ValueError fırlatır. Node tabanlılarda
    node yoksa OSError yerine ValueError + kurulum ipucu döner.
    """
    c = _catalog_entry(cid)
    vars = vars or {}
    # requires kontrolü: placeholder doldu mu?
    missing = [k for k in c.get("requires", [])
               if not any("{" + k + "}" in orig and
                          str(vars.get(k) or "").strip()
                          for orig in c["args"])]
    if missing:
        raise ValueError(f"Zorunlu değişken eksik: {', '.join(missing)}")
    args = []
    for a in c["args"]:
        for key in c.get("requires", []):
            a = a.replace("{" + key + "}", str(vars.get(key)))
        args.append(a)
    if any(not a.strip() for a in args):
        raise ValueError("Argümanlar boş kaldı — değişkenleri kontrol et")
    command = c["command"]
    if c.get("runtime") == "node":
        nd = _find_node()
        if not nd:
            raise ValueError(
                "Node.js bulunamadı — kurulum köklerinde de yok. "
                "Önce Node.js kur veya bu adayı atla")
        # npx .cmd dosyası shell'siz Popen'da çalışmaz — node.exe +
        # npx-cli.js ile aynı iş yapılır.
        command = nd["node"]
        args = [nd["npx"], *args]
    env = {k: str(v) for k, v in (c.get("env") or {}).items()}
    env.update({k: str(v) for k, v in vars.items()
                if k not in ("db", "repo", "path")})
    # pip paketi önce kurulur — sunucu kaydı sağlıklı olsun diye
    # add_server'dan önce; hata olsa bile kayıt yine de eklenir.
    pkg = c.get("pip_pkg")
    installed_pkg = _pip_install(pkg) if pkg else None
    rec = mcp.add_server(name=c["name"], command=command,
                         args=args, env=env)
    return {"ok": True, "server": rec, "pip_pkg": pkg,
            "pip_installed": installed_pkg}


def _pip_install(pkg: str) -> bool | None:
    """PyPI paketini --user kurar; sonuç None=denenmedi hata."""
    import subprocess
    try:
        r = subprocess.run(
            [_sys.executable, "-m", "pip", "install", "--user", "-q", pkg],
            capture_output=True, text=True, timeout=300,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except Exception:
        return None


def stuck_analysis(hours: float = 72,
                   entries: Any = None) -> dict[str, Any]:
    """Son N saatin journal'ını tarar: hata kümeleri, politika
    retleri, MCP sunucu hataları ve katalog eşleşmeleri.
    `entries` verilmezse server app'indeki journal kullanılır."""
    if entries is None:
        from marjio.server import app as _srv
        entries = _srv.journal.iter_all()
    cutoff = time.time() - max(1.0, hours) * 3600
    sigs: dict[str, dict] = {}
    denials: dict[str, int] = {}
    chat_kw: dict[str, int] = {}
    srv_err: dict[str, int] = {}
    kw_index = [(c["id"], c["keywords"]) for c in MCP_CATALOG]
    servers = mcp.list_servers()
    for e in entries:
        try:
            ts = float(e.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if ts < cutoff:
            continue
        kind = e.get("kind")
        summary = str(e.get("summary") or "")
        low = summary.lower()
        data = e.get("data") if isinstance(e.get("data"), dict) else {}
        if kind == "policy_decision":
            dec = data.get("decision")
            if isinstance(dec, dict) and dec.get("allowed") is False:
                act = str(data.get("action") or data.get("tool") or "?")
                denials[act] = denials.get(act, 0) + 1
            continue
        err = bool(_ERR_RE.search(summary))
        if kind in ("tool", "security", "media", "agent", "verify") \
                and err:
            s = _sig(summary)
            rec = sigs.setdefault(s, {"sig": s, "count": 0,
                                      "kind": kind, "last_ts": ts,
                                      "sample": summary[:140]})
            rec["count"] += 1
            rec["last_ts"] = max(rec["last_ts"], ts)
        if kind == "chat":
            for cid, kws in kw_index:
                if any(k in low for k in kws):
                    chat_kw[cid] = chat_kw.get(cid, 0) + 1
        if "mcp" in low and err:
            sid = next((s.get("id") for s in servers
                        if s.get("id") in low or
                        str(s.get("name", "")).lower() in low), None)
            key = sid or "mcp-genel"
            srv_err[key] = srv_err.get(key, 0) + 1
    # sinyal metinlerinde de katalog anahtar kelimesi ara
    sig_kw: dict[str, int] = {}
    for rec in sigs.values():
        low = rec["sample"].lower()
        for cid, kws in kw_index:
            if any(k in low for k in kws):
                sig_kw[cid] = sig_kw.get(cid, 0) + 1
    suggestions = []
    for item in catalog():
        if item.get("installed"):
            continue
        cid = item["id"]
        score = chat_kw.get(cid, 0) * 2 + sig_kw.get(cid, 0) * 3 \
            + srv_err.get(cid, 0)
        suggestions.append({**item, "score": score,
                            "chat_hits": chat_kw.get(cid, 0),
                            "signal_hits": sig_kw.get(cid, 0)})
    suggestions.sort(key=lambda x: -x["score"])
    top_sigs = sorted(sigs.values(), key=lambda r: -r["count"])[:10]
    top_den = sorted(denials.items(), key=lambda kv: -kv[1])[:8]
    return {
        "hours": hours,
        "signals": top_sigs,
        "denials": [{"action": a, "count": n} for a, n in top_den],
        "server_errors": [{"server": k, "errors": n}
                          for k, n in
                          sorted(srv_err.items(), key=lambda kv: -kv[1])],
        "servers": [{"id": s.get("id"), "name": s.get("name"),
                     "enabled": s.get("enabled", True)}
                    for s in servers],
        "suggestions": suggestions[:8],
    }
