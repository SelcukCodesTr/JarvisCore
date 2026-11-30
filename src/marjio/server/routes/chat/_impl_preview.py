"""Araç-önizleme üretici — onay/akış şeridinde 'ne yapılacak' gösterimi.

`_dispatch_intent` araç çalıştırmadan hemen önce `on_preview(tool,
intent)` çağırır; bu modül o intent'ten SSE'ye taşınacak küçük bir
payload üretir. Amaç: kullanıcının onay vermeden/akış devam ederken
neyin değişeceğini görmesi — diff, komut, tarayıcı eylemi.

Güvenlik: yalnızca kullanıcıya gösterilecek veri üretir; araç
çıktısından farklı olarak model bağlamına girmez. Dosya okumaları
savunmacı (try/except → None) ve boyut-sınırlıdır.
"""
from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

_MAX_OLD = 512 * 1024      # diff için okunacak en büyük eski dosya
_MAX_DIFF_CHARS = 6000     # SSE payload sınırı
_MAX_SNIP = 800            # eski/yeni metin parçası sınırı


def _args(intent: dict) -> dict:
    a = intent.get("arguments")
    if isinstance(a, str):
        try:
            a = json.loads(a)
        except Exception:
            a = {}
    return a if isinstance(a, dict) else {}


def _g(intent: dict, a: dict, *keys: str) -> Any:
    """Önce intent'in tepe seviyesi, sonra arguments içinden ilk
    dolu değeri döndürür (flat ve nested araç çağrılarını kapsar)."""
    for k in keys:
        for src in (intent, a):
            v = src.get(k)
            if v not in (None, ""):
                return v
    return ""


def _resolve(path: str) -> Path | None:
    try:
        from marjio.core.tools import ToolLayer  # noqa: PLC0415
        return ToolLayer._resolve(str(path))
    except Exception:
        return None


def _read_old(path: str) -> tuple[str | None, bool]:
    """(içerik, okunamadı_bilgisi) — dosya yoksa (None, False)."""
    p = _resolve(path)
    if p is None:
        return None, True
    try:
        if not p.is_file():
            return None, False
        if p.stat().st_size > _MAX_OLD:
            return None, True
        return p.read_text(encoding="utf-8", errors="replace"), False
    except Exception:
        return None, True


def _unified(path: str, old: str | None, new: str) -> tuple[str, bool]:
    old_lines = (old or "").splitlines(keepends=True)
    new_lines = str(new or "").splitlines(keepends=True)
    diff = "".join(difflib.unified_diff(
        old_lines, new_lines,
        fromfile=f"a/{path}", tofile=f"b/{path}", n=3))
    truncated = len(diff) > _MAX_DIFF_CHARS
    return diff[:_MAX_DIFF_CHARS], truncated


def _diff_preview(tool: str, intent: dict, a: dict) -> dict | None:
    path = str(_g(intent, a, "path", "file") or "")
    if not path:
        return None
    content = _g(intent, a, "content", "text", "new")
    if tool == "write_file":
        if content == "":
            return None
        old, unread = _read_old(path)
        diff, trunc = _unified(path, old, str(content))
        return {"kind": "diff", "tool": tool, "path": path,
                "diff": diff, "is_new": old is None,
                "old_unreadable": unread, "truncated": trunc}
    # edit_file / multi_edit / apply_patch — uygulama öncesi gerçek
    # diff hesaplamak için dosyayı patch'lemek gerekir; onun yerine
    # modele verilen değişiklik metnini gösteriyoruz.
    parts: list[str] = []
    edits = _g(intent, a, "edits")
    if isinstance(edits, list):
        for e in edits[:6]:
            if isinstance(e, dict):
                parts.append(
                    f"- {str(e.get('old') or e.get('search') or '')[:300]}\n"
                    f"+ {str(e.get('new') or e.get('replace') or '')[:300]}")
    old_s = str(_g(intent, a, "old", "search") or "")[:_MAX_SNIP]
    new_s = str(_g(intent, a, "new", "replace", "content") or "")[:_MAX_SNIP]
    if old_s or new_s:
        parts.append(f"- {old_s}\n+ {new_s}")
    patch = str(_g(intent, a, "patch", "code") or "")[:2000]
    if patch:
        parts.append(patch)
    if not parts:
        return {"kind": "file", "tool": tool, "path": path,
                "note": "içerik özeti yok"}
    body = "\n…\n".join(parts)[:_MAX_DIFF_CHARS]
    return {"kind": "diff", "tool": tool, "path": path,
            "diff": body, "pseudo": True, "truncated": len(body) >= _MAX_DIFF_CHARS}


def tool_preview(tool: str, intent: dict) -> dict | None:
    """intent → SSE preview payload'ı. Tanınmayan araç/eksik alan → None."""
    try:
        t = str(tool or "")
        a = _args(intent)
        if t == "write_file" or t in ("edit_file", "multi_edit",
                                      "apply_patch"):
            return _diff_preview(t, intent, a)
        if t == "run_command":
            cmd = str(_g(intent, a, "command", "cmd") or "")
            if not cmd:
                return None
            return {"kind": "cmd", "tool": t, "command": cmd[:2000],
                    "cwd": str(_g(intent, a, "cwd") or "")[:300]}
        if t in ("browser_act", "browser_observe"):
            return {"kind": "browser", "tool": t,
                    "url": str(intent.get("url") or a.get("url") or "")[:500],
                    "action": str(_g(intent, a, "action", "op") or "")[:60],
                    "selector": str(_g(intent, a, "selector") or "")[:200],
                    "text": str(_g(intent, a, "text", "value") or "")[:200]}
        if t in ("delete_path", "delete_file", "create_dir"):
            path = _g(intent, a, "path", "paths", "file")
            return {"kind": "file", "tool": t,
                    "path": str(path)[:500] if path else "",
                    "note": ("silinecek" if "delete" in t
                             else "oluşturulacak")}
        if t == "gmail":
            act = str(_g(intent, a, "action", "op") or "").lower()
            if "send" in act or act in ("", "gönder", "send"):
                return {"kind": "send", "tool": t,
                        "to": str(_g(intent, a, "to") or "")[:300],
                        "subject": str(_g(intent, a, "subject") or "")[:300]}
            return {"kind": "file", "tool": t, "note": f"gmail:{act or '?'}"}
        return None
    except Exception:
        return None
