"""Örnek MCP sunucusu — JarvisCore ile gerçek stdio JSON-RPC e2e.

Kullanım (JarvisCore → Yetenekler → MCP Sunucuları):
  Komut: python
  Argümanlar: C:\\JarvisCore\\tools\\mcp\\jarvis_mcp_server.py

Veya API ile:
  POST /api/mcp/servers {"name":"ornek","command":"python",
    "args":["C:\\JarvisCore\\tools\\mcp\\jarvis_mcp_server.py"]}
  POST /api/mcp/refresh
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from datetime import datetime, timezone

PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {"name": "echo",
     "description": "Metni geri döndürür (bağlantı testi)",
     "inputSchema": {"type": "object",
                     "properties": {"text": {"type": "string"}},
                     "required": ["text"]}},
    {"name": "current_time",
     "description": "Şu anki UTC zamanını ISO formatında döndürür",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "word_count",
     "description": "Metindeki kelime sayısını döndürür",
     "inputSchema": {"type": "object",
                     "properties": {"text": {"type": "string"}},
                     "required": ["text"]}},
    {"name": "new_uuid",
     "description": "Rastgele UUID4 üretir",
     "inputSchema": {"type": "object", "properties": {}}},
]


def _text_result(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}]}


def _call(name: str, args: dict) -> dict:
    if name == "echo":
        return _text_result(str(args.get("text", "")))
    if name == "current_time":
        return _text_result(datetime.now(timezone.utc).isoformat())
    if name == "word_count":
        return _text_result(str(len(str(args.get("text", "")).split())))
    if name == "new_uuid":
        return _text_result(str(uuid.uuid4()))
    return {"content": [{"type": "text",
                         "text": f"Bilinmeyen araç: {name}"}],
            "isError": True}


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = msg.get("method", "")
        mid = msg.get("id")
        if method.startswith("notifications/") or mid is None:
            continue
        if method == "initialize":
            res = {"protocolVersion": PROTOCOL_VERSION,
                   "capabilities": {"tools": {}},
                   "serverInfo": {"name": "jarvis-ornek",
                                  "version": "1.0.0"}}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            p = msg.get("params") or {}
            res = _call(p.get("name", ""), p.get("arguments") or {})
        else:
            resp = {"jsonrpc": "2.0", "id": mid,
                    "error": {"code": -32601,
                              "message": f"Metot yok: {method}"}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue
        # ensure_ascii=True (varsayılan): Windows stdout kodlamasından
        # bağımsız güvenli aktarım — istemci utf-8 decode eder.
        sys.stdout.write(json.dumps(
            {"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
