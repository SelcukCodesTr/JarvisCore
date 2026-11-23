"""Ortak araç sabitleri, sonuç tipi ve unified-diff yardımcıları.

Faz C3 kapsamında tools.py'den ayrıldı.
"""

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

from jarviscore.core.journal import Journal
from jarviscore.policy.engine import PolicyEngine
from jarviscore.policy.model import Action, ActionType, Decision


MAX_READ_BYTES = 512 * 1024
MAX_WRITE_BYTES = 2 * 1024 * 1024
MAX_OUTPUT = 20_000


@dataclass
class ToolResult:
    ok: bool
    tool: str
    decision: dict[str, Any]
    data: dict[str, Any] = None    # type: ignore[assignment]

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "tool": self.tool,
                "decision": self.decision, "data": self.data or {}}


def _parse_unified(patch: str) -> list[dict[str, Any]]:
    """Unified diff metnini dosya başına hunk listesine ayırır.

    `--- a/x` / `+++ b/x` başlık çiftleri ve `@@ -a,b +c,d @@` hunks
    beklenir; `diff --git`/`index` gibi meta satırlar atlanır.
    """
    files: list[dict[str, Any]] = []
    lines = patch.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].startswith("--- "):
            old_name = lines[i][4:].strip().split("\t")[0]
            new_name = ""
            if i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
                new_name = lines[i + 1][4:].strip().split("\t")[0]
                i += 2
            else:
                i += 1
            path = (new_name or old_name)
            for pre in ("b/", "a/"):
                if path.startswith(pre):
                    path = path[2:]
            path = path.strip('"')
            if not path:
                continue
            hunks: list[dict[str, Any]] = []
            cur: dict[str, Any] | None = None
            while i < len(lines):
                ln = lines[i]
                if ln.startswith("--- ") and cur is not None:
                    break
                m = _HUNK_RE.match(ln)
                if m:
                    cur = {"old_start": int(m.group(1)),
                           "new_start": int(m.group(2)), "lines": []}
                    hunks.append(cur)
                    i += 1
                    continue
                if cur is not None and ln[:1] in (" ", "-", "+", "\\"):
                    cur["lines"].append(ln)
                    i += 1
                    continue
                if ln.startswith(("diff --git", "index ", "new file",
                                  "deleted file", "similarity", "rename")):
                    i += 1
                    continue
                if ln.strip() == "" :
                    i += 1
                    continue
                break
            if hunks:
                files.append({"path": path, "hunks": hunks})
            continue
        i += 1
    return files


def _apply_hunks(file_lines: list[str], hunks: list[dict]) -> tuple[list[str] | None, str]:
    """Hunk'ları satır listesine uygular; (yeni_satırlar, hata) döner."""
    lines = list(file_lines)
    offset = 0
    for h in hunks:
        hlines = h["lines"]
        old_block = [l[1:] for l in hlines if l[:1] in (" ", "-")]
        new_block = [l[1:] for l in hlines if l[:1] in (" ", "+")]
        start = max(0, h["old_start"] - 1 + offset)
        found = -1
        # önce beklenen konumdan ileriye, sonra biraz geriye ara
        for i in range(start, min(len(lines) + 1, start + 60)):
            if lines[i:i + len(old_block)] == old_block:
                found = i
                break
        if found < 0:
            for i in range(start - 1, max(-1, start - 60), -1):
                if lines[i:i + len(old_block)] == old_block:
                    found = i
                    break
        if found < 0:
            return None, f"Hunk uygulanamadı (~satır {h['old_start']}): bağlam eşleşmedi"
        lines[found:found + len(old_block)] = new_block
        offset += len(new_block) - len(old_block)
    return lines, ""
