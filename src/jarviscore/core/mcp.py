"""MCP (Model Context Protocol) istemcisi — stdio JSON-RPC.

Yapılandırılmış MCP sunucularını (data/mcp_servers.json) yönetir:
  - initialize + tools/list keşfi
  - tools/call ile araç çalıştırma
  - süreç yaşam döngüsü (lazy başlat, hata olursa yeniden dene)

Her MCP çağrısı JarvisCore tarafında PolicyEngine kapısından geçer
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
            "clientInfo": {"name": "jarviscore", "version": "0.1.0"},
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

    def set_enabled(self, sid: str, enabled: bool) -> bool:
        items = self._load()
        for s in items:
            if s.get("id") == sid:
                s["enabled"] = bool(enabled)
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

    def all_tools(self, *, refresh: bool = False) -> list[dict]:
        """[{server, name, description, inputSchema}] tüm sunucular."""
        out = []
        for cfg in self._load():
            if not cfg.get("enabled"):
                continue
            conn = self._server(cfg["id"])
            if conn is None:
                continue
            try:
                if refresh or time.time() - conn.tools_ts > 300:
                    tools = conn.refresh_tools()
                else:
                    tools = conn.tools or conn.refresh_tools()
            except Exception:
                conn.close()
                self._conns.pop(cfg["id"], None)
                continue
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

    def describe_for_prompt(self, limit: int = 20) -> str:
        """Modele gösterilecek MCP araç listesi (sistem promptu eki)."""
        tools = self.all_tools()
        if not tools:
            return ""
        lines = ["MCP araçları (harici sunucular — "
                 "`mcp:<sunucu>:<araç>` adlarıyla çağrılır; "
                 "\"arguments\" alanına JSON argümanları koy):"]
        for t in tools[:limit]:
            desc = (t["description"] or "").split("\n")[0][:90]
            lines.append(f"- mcp:{t['server']}:{t['name']} — {desc}")
        if len(tools) > limit:
            lines.append(f"- … +{len(tools) - limit} araç daha")
        return "\n".join(lines)

    def status(self) -> list[dict]:
        out = []
        for cfg in self._load():
            conn = self._conns.get(cfg["id"])
            out.append({"id": cfg["id"], "name": cfg.get("name"),
                        "command": cfg.get("command"),
                        "args": cfg.get("args") or [],
                        "enabled": cfg.get("enabled", True),
                        "connected": bool(conn and conn.alive()),
                        "tools": len(conn.tools) if conn else 0})
        return out

    def shutdown(self) -> None:
        for conn in self._conns.values():
            conn.close()
        self._conns.clear()


mcp = MCPManager()
