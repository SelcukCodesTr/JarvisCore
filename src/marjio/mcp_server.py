"""Marjio MCP sunucusu — dış araçların Marjio'e erişmesi.

stdio transport ile çalışır; başka MCP istemcilerine (Claude Desktop,
Cursor, başka ajanlar) Marjio'in sohbet/hafıza/hatırlatma
yeteneklerini açar. Marjio backend'inin :8765'te çalışıyor
olması gerekir — bu sunucu sadece HTTP istemcisidir.

Ortam değişkenleri:
  MARJIO_API_URL    — varsayılan http://127.0.0.1:8765
  MARJIO_API_TOKEN  — MARJIO_API_TOKEN tanımlıysa gönderilir

MCP istemci yapılandırması (ör. Claude Desktop):
  "mcpServers": {
    "marjio": {
      "command": "py",
      "args": ["-3.12", "-m", "marjio.mcp_server"],
      "env": {"PYTHONPATH": "C:\\\\Marjio\\\\src"}
    }
  }
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

# Paket src/ altında — herhangi bir cwd'den import çalışsın
_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "src"))

_BASE = (os.environ.get("MARJIO_API_URL")
         or os.environ.get("JARVIS_API_URL")
         or "http://127.0.0.1:8765").rstrip("/")
_TOKEN = (os.environ.get("MARJIO_API_TOKEN")
          or os.environ.get("JARVIS_API_TOKEN", ""))


def _req(method: str, path: str, body: Any = None,
         timeout: float = 30.0) -> Any:
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if _TOKEN:
        headers["X-Marjio-Token"] = _TOKEN
    req = urllib.request.Request(_BASE + path, data=data,
                                 headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _err(e: Exception) -> str:
    return f"Marjio'a ulaşılamadı ({_BASE}): {e}"


def main() -> None:
    try:
        from mcp.server.mcpserver import MCPServer  # noqa: PLC0415
    except ImportError:
        print("mcp paketi gerekli: py -3.12 -m pip install mcp",
              file=sys.stderr)
        raise SystemExit(2)

    mcp = MCPServer("marjio")

    @mcp.tool()
    def marjio_chat(message: str,
                    conversation_id: str = "") -> str:
        """Marjio ile sohbet et — mesajı gönderir, yanıtı döndürür.
        Uzun sürebilir (model yüklüyorsa); timeout cömert tutulmalı."""
        try:
            body: dict[str, Any] = {"message": message}
            if conversation_id:
                body["conversation_id"] = conversation_id
            res = _req("POST", "/api/chat", body, timeout=600)
            reply = res.get("reply") or "(boş yanıt)"
            cid = res.get("conversation_id")
            out = reply
            if cid:
                out += f"\n\n[conversation_id: {cid}]"
            return out
        except Exception as e:  # noqa: BLE001
            return _err(e)

    @mcp.tool()
    def marjio_status() -> str:
        """Marjio durum özeti — aktif model, mod, kaynaklar."""
        try:
            st = _req("GET", "/api/status")
            sm = _req("GET", "/api/smoke")
            slim = {k: st.get(k) for k in
                    ("name", "version", "mode", "active_model", "llm")}
            slim["smoke_ok"] = sm.get("ok")
            slim["smoke"] = {k: v.get("detail")
                             for k, v in (sm.get("checks") or {}).items()}
            return json.dumps(slim, ensure_ascii=False, indent=1)
        except Exception as e:  # noqa: BLE001
            return _err(e)

    @mcp.tool()
    def marjio_memory_search(query: str, k: int = 5) -> str:
        """Marjio'in vektör hafızasında benzer anı/sohbet/araç çıktısı
        arar — 'daha önce ne konuşmuştuk' soruları için."""
        try:
            res = _req("POST", "/api/vectormem/search",
                       {"query": query, "k": max(1, min(int(k), 20))})
            hits = res.get("results") or []
            if not hits:
                return "Eşleşen anı bulunamadı."
            return "\n".join(
                f"[{h.get('score', 0):.2f}] ({h.get('kind', '?')}) "
                f"{str(h.get('text') or h.get('content') or '')[:300]}"
                for h in hits)
        except Exception as e:  # noqa: BLE001
            return _err(e)

    @mcp.tool()
    def marjio_reminders() -> str:
        """Kurulu hatırlatıcıları listeler (metin + sonraki tetik)."""
        try:
            res = _req("GET", "/api/reminders")
            items = res.get("reminders") or []
            if not items:
                return "Hatırlatıcı yok."
            return "\n".join(
                f"- {r.get('text')} | sonraki: {r.get('next_fire') or '-'}"
                f" | {'açık' if r.get('enabled', True) else 'kapalı'}"
                for r in items)
        except Exception as e:  # noqa: BLE001
            return _err(e)

    @mcp.tool()
    def marjio_reminder_add(text: str, rtype: str = "daily",
                            time_hm: str = "09:00") -> str:
        """Yeni hatırlatıcı kurar.
        rtype: once|daily|weekly|yearly|special — weekly için
        days listesi API'de desteklenir ama bu araç basit tipleri
        destekler (once: tarih 'YYYY-AA-GG' rtype='once' + time)."""
        try:
            res = _req("POST", "/api/reminders",
                       {"text": text, "type": rtype, "time": time_hm})
            if res.get("ok"):
                return f"Hatırlatıcı kuruldu: {text}"
            return "Eklenemedi: " + json.dumps(res, ensure_ascii=False)
        except Exception as e:  # noqa: BLE001
            return _err(e)

    @mcp.tool()
    def marjio_agent_run(task: str, project_id: str = "") -> str:
        """Çok adımlı görevi swarm orkestrasyonuyla çalıştırır —
        planlayıcı böler, alt ajanlar sırayla icra eder, sentezlenir.
        Uzun sürebilir (dakikalar); tek seferlik sohbet için
        marjio_chat kullan."""
        try:
            body: dict[str, Any] = {"task": task}
            if project_id:
                body["project_id"] = project_id
            res = _req("POST", "/api/swarm", body, timeout=1800)
            reply = res.get("reply") or "(boş yanıt)"
            passes = res.get("passes") or []
            head = (f"[{res.get('used', 'swarm')}] "
                    f"{len(passes)} alt görev")
            return f"{head}\n\n{reply}"
        except Exception as e:  # noqa: BLE001
            return _err(e)

    @mcp.tool()
    def marjio_jobs() -> str:
        """Arka plan işlerini listeler (indirme/üretim/kuyruk)."""
        try:
            res = _req("GET", "/api/jobs")
            jobs = res.get("jobs") or []
            if not jobs:
                return "Arka plan işi yok."
            return "\n".join(
                f"- [{j.get('status', '?')}] {j.get('kind') or j.get('type') or ''}: "
                f"{(j.get('title') or '')[:80]}"
                for j in jobs[:30])
        except Exception as e:  # noqa: BLE001
            return _err(e)

    @mcp.tool()
    def marjio_projects() -> str:
        """Kayıtlı projeleri listeler (id + ad + klasör)."""
        try:
            res = _req("GET", "/api/projects")
            items = res.get("projects") or res.get("items") or []
            if not items:
                return "Proje yok."
            return "\n".join(
                f"- {p.get('name', '?')} | id={p.get('id')} | "
                f"{p.get('root_path', '')}"
                for p in items[:30])
        except Exception as e:  # noqa: BLE001
            return _err(e)

    @mcp.tool()
    def marjio_pending() -> str:
        """Onay bekleyen tehlikeli işlemleri listeler."""
        try:
            res = _req("GET", "/api/pending")
            items = res.get("pending") or []
            if not items:
                return "Onay bekleyen işlem yok."
            return "\n".join(
                f"- [{i}] {str(x)[:120]}" for i, x in
                enumerate(items[:20])) + \
                "\n\nOnay için Marjio'e '/onay' yazdır veya " \
                "UI'dan onaylayın."
        except Exception as e:  # noqa: BLE001
            return _err(e)

    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
