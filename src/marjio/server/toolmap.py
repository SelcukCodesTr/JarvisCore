"""Araç adı → ToolLayer metodu dispatch tablosu — app.py'den
çıkarıldı (C9).

`_TOOL_MAP`, `/api/tools/call` ve onay kuyruğu (`pending.py`)
tarafından `srv._TOOL_MAP` üzerinden çağrı anında çözülür —
app.py `from .toolmap import _TOOL_MAP` ile yeniden dışa aktarır.
"""
from __future__ import annotations

from typing import Any

from marjio.server._app_proxy import bind

bind(["journal", "quarantine"], globals())


_TOOL_MAP = {
    "read_file": lambda t, b: t.read_file(b.path or "", approved=b.approved,
                                        refresh=b.refresh),
    "list_dir": lambda t, b: t.list_dir(b.path or ".", approved=b.approved),
    "write_file": lambda t, b: t.write_file(b.path or "", b.content or "",
                                           approved=b.approved),
    "run_command": lambda t, b: t.run_command(b.command or "", cwd=b.cwd,
                                            timeout=b.timeout,
                                            approved=b.approved,
                                            refresh=b.refresh),
    "search_files": lambda t, b: t.search_files(b.path or ".", b.pattern or "*",
                                               approved=b.approved),
    "fetch_url": lambda t, b: t.fetch_url(b.url or "", approved=b.approved,
                                         timeout=b.timeout),
    "browser_observe": lambda t, b: t.browser_observe(
        b.url or "", approved=b.approved, timeout=b.timeout,
        arguments=b.arguments),
    "browser_act": lambda t, b: t.browser_act(
        b.url or "", approved=b.approved, timeout=b.timeout,
        arguments=b.arguments),
    "edit_file": lambda t, b: t.edit_file(b.path or "", b.old or "",
                                        b.new or "",
                                        replace_all=b.replace_all,
                                        approved=b.approved),
    "git": lambda t, b: t.git(b.path or ".", b.sub or "status",
                              extra=b.extra or "", approved=b.approved),
    "gmail": lambda t, b: t.gmail(
        (b.arguments or None), approved=b.approved),
    "web_search": lambda t, b: t.web_search(
        b.query or b.pattern or "", approved=b.approved),
    "multi_edit": lambda t, b: t.multi_edit(b.path or "",
                                          b.edits or [],
                                          approved=b.approved),
    "grep_code": lambda t, b: t.grep_code(
        b.path or ".", b.pattern or "", file_glob=b.file_glob or "*",
        approved=b.approved),
    "python_exec": lambda t, b: t.python_exec(b.code or "",
                                            approved=b.approved),
    "apply_patch": lambda t, b: t.apply_patch(b.patch or "",
                                              approved=b.approved),
    "create_dir": lambda t, b: t.create_dir(b.path or "",
                                            approved=b.approved),
    "delete_path": lambda t, b: t.delete_path(b.path or "",
                                              approved=b.approved),
    "memory_search": lambda t, b: t.memory_search(
        b.query or b.pattern or "", semantic=b.semantic,
        approved=b.approved),
    "forget_memory": lambda t, b: t.forget_memory(
        b.query or b.pattern or "", approved=b.approved),
    "knowledge_ingest": lambda t, b: t.knowledge_ingest(
        b.path or b.url or b.content or b.source or "",
        title=b.title or "", project_id=b.project_id or "",
        approved=b.approved),
    "knowledge_search": lambda t, b: t.knowledge_search(
        b.query or b.pattern or "", k=int(b.k or 8),
        project_id=b.project_id or "", approved=b.approved),
    "job_status": lambda t, b: t.job_status(
        b.job_id or b.path or "", approved=b.approved),
    "quarantine_file": lambda t, b: _quarantine_tool(b),
    "forge_tool": lambda t, b: t.forge_tool(
        (b.arguments or {}).get("name", ""),
        (b.arguments or {}).get("code", ""),
        description=(b.arguments or {}).get("description", ""),
        approved=b.approved),
    "artifact_create": lambda t, b: t.artifact_create(
        **_art_args(b, "title", "kind", "content", "conversation_id",
                    "project_id", "note"), approved=b.approved),
    "artifact_update": lambda t, b: t.artifact_update(
        **_art_args(b, "artifact_id", "content", "title", "note"),
        approved=b.approved),
    "artifact_list": lambda t, b: t.artifact_list(
        conversation_id=str((b.arguments or {}).get(
            "conversation_id") or ""), approved=b.approved),
    "artifact_get": lambda t, b: t.artifact_get(
        artifact_id=str((b.arguments or {}).get(
            "artifact_id") or (b.arguments or {}).get("id") or ""),
        approved=b.approved),
}


def _art_args(b, *keys: str) -> dict:
    """artifact_* araçları argümanlarını arguments nesnesinden alır;
    'id' → 'artifact_id' takma adını da destekler."""
    a = b.arguments or {}
    if not isinstance(a, dict):
        a = {}
    out = {k: a[k] for k in keys if k in a and a[k] is not None}
    if "artifact_id" in keys and "artifact_id" not in out \
            and "id" in a:
        out["artifact_id"] = a["id"]
    return out


def _quarantine_tool(b) -> Any:
    """Marjio'un kendi karantinaya alma aracı — şüpheli/üçüncü
    taraf dosyayı taramaya gönderir; temizse otomatik onaylanır,
    bulguluysa kullanıcı onayı bekler."""
    src = b.path or b.pattern or ""
    if not src:
        return {"ok": False, "error": "path gerekli"}
    res = quarantine.submit(src, origin="marjio-otomatik")
    if res.get("ok"):
        rec = res["record"]
        journal.append("security",
                       f"Otomatik karantina: {rec['name']} "
                       f"({rec['verdict']})", data={"id": rec["id"]})
    return res
