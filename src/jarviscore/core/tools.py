"""Araç katmanı: dosya, dizin ve terminal eylemleri.

Her araç çağrısı önce PolicyEngine'den geçer; karar günlük'e yazılır.
Onay gerektiren eylemler `approved=False` ile çağrıldığında çalıştırılmaz,
çağırana onay kartı verisi döndürülür. Onay sonrası aynı çağrı
`approved=True` ile tekrarlanır.
"""

from __future__ import annotations

import contextvars
import difflib
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from jarviscore.core.journal import Journal
from jarviscore.policy.engine import PolicyEngine
from jarviscore.policy.model import Action, ActionType, Decision

MAX_READ_BYTES = 512 * 1024        # 512 KB üzeri dosya okunmaz
MAX_WRITE_BYTES = 2 * 1024 * 1024  # 2 MB üzeri yazma reddedilir
MAX_OUTPUT = 20_000                # terminal çıktısı sınırı

_GIT_EXE_CACHE: str | None = None


def _git_exe() -> str | None:
    """git binary yolunu çözer — PATH'te yoksa bilinen kurulum
    yollarına bakar (Git for Windows varsayılanı)."""
    global _GIT_EXE_CACHE
    if _GIT_EXE_CACHE is not None:
        return _GIT_EXE_CACHE or None
    exe = shutil.which("git")
    if not exe:
        for c in (r"C:\Program Files\Git\cmd\git.exe",
                  r"C:\Program Files (x86)\Git\cmd\git.exe"):
            if Path(c).exists():
                exe = c
                break
    _GIT_EXE_CACHE = exe or ""
    return exe or None


@dataclass
class ToolResult:
    ok: bool
    tool: str
    decision: dict[str, Any]
    data: dict[str, Any] = None    # type: ignore[assignment]

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "tool": self.tool,
                "decision": self.decision, "data": self.data or {}}


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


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


# İstek-bazlı yetki modu — /api/chat body'sindeki mode global motoru
# değiştirmesin; yalnızca bu isteğin araç kapıları onu görsün.
REQUEST_MODE: contextvars.ContextVar = contextvars.ContextVar(
    "jarvis_request_mode", default=None)


class ToolLayer:
    """Politika-kapılı dosya/sistem araçları."""

    def __init__(self, engine: PolicyEngine, journal: Journal) -> None:
        self.engine = engine
        self.journal = journal
        # Kod satırı istatistiği için geri çağrı: (yazılan, silinen)
        self.on_code_delta = None

    @staticmethod
    def _nlines(text: str | None) -> int:
        return len(text.splitlines()) if text else 0

    def _emit_code_delta(self, added: int, removed: int) -> None:
        cb = self.on_code_delta
        if cb and (added or removed):
            try:
                cb(added, removed)
            except Exception:
                pass

    # -- iç yardımcılar --------------------------------------------------------

    def _gate(self, action: Action) -> tuple[Decision, ToolResult | None]:
        # İstek-bazlı mod override'ı — Action frozen; kopya üzerinde uygula
        if action.mode_override is None and REQUEST_MODE.get() is not None:
            action = replace(action, mode_override=REQUEST_MODE.get())
        d = self.engine.evaluate(action)
        self.journal.append("policy_decision", action.describe(), data={
            "tool": action.type.value,
            "target": action.path or action.url or action.command,
            "decision": d.to_dict(),
        })
        if d.requires_approval and not action.approved:
            return d, ToolResult(False, action.type.value, d.to_dict(), {
                "pending_approval": True,
                "reason": d.reason,
                "risk": d.risk.value,
                "location_class": d.location_class.value if d.location_class else None,
                "hint": "Onay için aynı çağrıyı approved=true ile tekrarlayın.",
            })
        if not d.allowed:
            return d, ToolResult(False, action.type.value, d.to_dict(),
                                 {"error": d.reason})
        return d, None

    @staticmethod
    def _resolve(path: str) -> Path:
        s = str(path).strip().strip("\"'")
        # "C\Klasor" → "C:\Klasor" (eksik sürücü iki noktası)
        if len(s) >= 2 and s[0].isalpha() and s[1] == "\\":
            s = s[0] + ":" + s[1:]
        # "C:Klasor" → "C:\Klasor" (sürücüye göreli yolu köke sabitle)
        elif len(s) >= 3 and s[0].isalpha() and s[1] == ":" \
                and s[2] not in "\\/":
            s = s[:2] + "\\" + s[2:]
        return Path(s).expanduser().resolve()

    # -- araçlar -----------------------------------------------------------------

    def check_read(self, path: str, *, approved: bool = False
                   ) -> ToolResult | None:
        """Dosya okuma için politika kapısı; izin verilirse None döner.

        İkili dosya (görsel/PDF/video) servis eden endpoint'ler içerik
        okumadan bu kapıdan geçmelidir — aksi halde ToolLayer bypass
        edilmiş olur. Finans engeli, mod yasakları ve journal burada da
        uygulanır.
        """
        p = self._resolve(path)
        _, early = self._gate(Action(type=ActionType.READ_LOCAL,
                                     path=str(p), approved=approved))
        return early

    def read_file(self, path: str, *, approved: bool = False) -> ToolResult:
        p = self._resolve(path)
        action = Action(type=ActionType.READ_LOCAL, path=str(p), approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        try:
            if not p.is_file():
                return ToolResult(False, "read_file", d.to_dict(),
                                  {"error": f"Dosya değil veya yok: {p}"})
            size = p.stat().st_size
            if size > MAX_READ_BYTES:
                return ToolResult(False, "read_file", d.to_dict(), {
                    "error": f"Dosya çok büyük ({size} bayt > {MAX_READ_BYTES})."})
            text = p.read_text(encoding="utf-8", errors="replace")
            self.journal.append("tool", f"Dosya okundu: {p}",
                                data={"path": str(p), "size": size})
            return ToolResult(True, "read_file", d.to_dict(), {
                "path": str(p), "size": size, "content": text,
            })
        except OSError as e:
            return ToolResult(False, "read_file", d.to_dict(), {"error": str(e)})

    def list_dir(self, path: str = ".", *, approved: bool = False) -> ToolResult:
        p = self._resolve(path)
        action = Action(type=ActionType.READ_LOCAL, path=str(p), approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        try:
            if not p.is_dir():
                return ToolResult(False, "list_dir", d.to_dict(),
                                  {"error": f"Klasör değil: {p}"})
            entries = []
            for child in sorted(p.iterdir(), key=lambda c: (c.is_file(), c.name))[:500]:
                entries.append({
                    "name": child.name,
                    "type": "dir" if child.is_dir() else "file",
                    "size": child.stat().st_size if child.is_file() else None,
                })
            self.journal.append("tool", f"Klasör listelendi: {p}",
                                data={"path": str(p), "count": len(entries)})
            return ToolResult(True, "list_dir", d.to_dict(), {
                "path": str(p), "entries": entries,
            })
        except OSError as e:
            return ToolResult(False, "list_dir", d.to_dict(), {"error": str(e)})

    def create_dir(self, path: str, *, approved: bool = False) -> ToolResult:
        """Klasör oluşturur; iç içe yolları da kurar (mkdir -p)."""
        p = self._resolve(path)
        action = Action(type=ActionType.WRITE_LOCAL, path=str(p),
                        approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        try:
            existed = p.exists()
            p.mkdir(parents=True, exist_ok=True)
            self.journal.append("file_change", f"Klasör oluşturuldu: {p}",
                                data={"path": str(p), "existed": existed,
                                      "kind": "dir"})
            return ToolResult(True, "create_dir", d.to_dict(), {
                "path": str(p), "existed": existed,
            })
        except OSError as e:
            return ToolResult(False, "create_dir", d.to_dict(),
                              {"error": str(e)})

    def delete_path(self, path: str, *, approved: bool = False) -> ToolResult:
        """Dosya veya klasörü kalıcı siler (DELETE_LOCAL — yüksek risk,
        politika onayı ister). Klasörler özyinelemeli silinir."""
        p = self._resolve(path)
        if p == p.anchor or p.parent == p:
            return ToolResult(False, "delete_path", {},
                              {"error": "Kök dizin silinemez."})
        action = Action(type=ActionType.DELETE_LOCAL, path=str(p),
                        approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        try:
            if not p.exists():
                return ToolResult(False, "delete_path", d.to_dict(),
                                  {"error": f"Yol yok: {p}"})
            is_dir = p.is_dir()
            if is_dir:
                shutil.rmtree(p)
            else:
                p.unlink()
            self.journal.append("file_change",
                                f"{'Klasör' if is_dir else 'Dosya'} silindi: {p}",
                                data={"path": str(p), "kind": "dir" if is_dir else "file"})
            return ToolResult(True, "delete_path", d.to_dict(), {
                "path": str(p), "kind": "dir" if is_dir else "file",
            })
        except OSError as e:
            return ToolResult(False, "delete_path", d.to_dict(),
                              {"error": str(e)})

    def write_file(self, path: str, content: str, *,
                   approved: bool = False) -> ToolResult:
        p = self._resolve(path)
        action = Action(type=ActionType.WRITE_LOCAL, path=str(p), approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        try:
            data = content.encode("utf-8")
            if len(data) > MAX_WRITE_BYTES:
                return ToolResult(False, "write_file", d.to_dict(), {
                    "error": f"İçerik çok büyük ({len(data)} bayt)."})
            existed = p.exists()
            old = p.read_text(encoding="utf-8", errors="replace") if existed and p.is_file() else None
            diff = self._make_diff(str(p), old, content)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            self._emit_code_delta(self._nlines(content),
                                  self._nlines(old))
            self.journal.append("file_change", f"Dosya yazıldı: {p}",
                                data={"path": str(p), "existed": existed,
                                      "bytes": len(data),
                                      "diff": diff[:4000]})
            return ToolResult(True, "write_file", d.to_dict(), {
                "path": str(p), "existed": existed, "bytes": len(data),
                "diff": diff,
            })
        except OSError as e:
            return ToolResult(False, "write_file", d.to_dict(), {"error": str(e)})

    def edit_file(self, path: str, old: str, new: str, *,
                  replace_all: bool = False,
                  approved: bool = False) -> ToolResult:
        """Hassas düzenleme: `old` metnini `new` ile değiştirir.

        `old` dosyada tam olarak bir kez geçmeli (replace_all=False);
        bulunamazsa ya da birden çok geçerse hata döner — modelin yanlış
        yeri ezmesini engeller. Değişiklik diff ile günlük'e yazılır.
        """
        p = self._resolve(path)
        action = Action(type=ActionType.WRITE_LOCAL, path=str(p),
                        approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        try:
            if not p.is_file():
                return ToolResult(False, "edit_file", d.to_dict(),
                                  {"error": f"Dosya yok: {p}"})
            text = p.read_text(encoding="utf-8", errors="replace")
            count = text.count(old)
            if count == 0:
                return ToolResult(False, "edit_file", d.to_dict(), {
                    "error": "Eski metin dosyada bulunamadı.",
                    "hint": "Önce read_file ile güncel içeriği okuyun."})
            if count > 1 and not replace_all:
                return ToolResult(False, "edit_file", d.to_dict(), {
                    "error": f"Eski metin {count} kez geçiyor; "
                             "daha uzun/birleşik bir parça seçin ya da "
                             "replace_all=true verin."})
            updated = (text.replace(old, new) if replace_all
                       else text.replace(old, new, 1))
            existed_diff = self._make_diff(str(p), text, updated)
            data = updated.encode("utf-8")
            if len(data) > MAX_WRITE_BYTES:
                return ToolResult(False, "edit_file", d.to_dict(), {
                    "error": f"Sonuç çok büyük ({len(data)} bayt)."})
            p.write_text(updated, encoding="utf-8")
            reps = count if replace_all else 1
            self._emit_code_delta(self._nlines(new) * reps,
                                  self._nlines(old) * reps)
            self.journal.append("file_change",
                                f"Dosya düzenlendi: {p}",
                                data={"path": str(p), "occurrences": count,
                                      "replace_all": replace_all,
                                      "diff": existed_diff[:4000]})
            return ToolResult(True, "edit_file", d.to_dict(), {
                "path": str(p), "replaced": count if replace_all else 1,
                "diff": existed_diff,
            })
        except OSError as e:
            return ToolResult(False, "edit_file", d.to_dict(),
                              {"error": str(e)})

    @staticmethod
    def _make_diff(path: str, old: str | None, new: str) -> str:
        old_lines = (old or "").splitlines(keepends=True)
        new_lines = new.splitlines(keepends=True)
        return "".join(difflib.unified_diff(
            old_lines, new_lines,
            fromfile=f"a/{path}", tofile=f"b/{path}", n=3))

    def run_command(self, command: str, *, cwd: str | None = None,
                    timeout: int = 60, approved: bool = False) -> ToolResult:
        action = Action(type=ActionType.RUN_COMMAND, command=command,
                        path=cwd, approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        # Silme komutları delete_path'e yönlendirilir — DELETE_LOCAL
        # onay kapısından kaçamak ve yanlış-yol riski taşımasın.
        # Komut zinciri başlangıcında veya &&/||/;/| sonrası "del",
        # "erase", "rmdir", "rd", "rm -", "Remove-Item" yakalanır.
        if re.search(r"(?i)(^|&&|\|\||[;|\n])\s*(del|erase|rmdir|rd)\b|"
                     r"\brm\s+-|Remove-Item\b", command):
            return ToolResult(False, "run_command", {}, {
                "error": "Silme komutları run_command ile yapılamaz. "
                         "delete_path aracını kullan (politika onayından "
                         "geçer, journal'a yazılır)."})
        workdir = self._resolve(cwd) if cwd else None
        if workdir and not workdir.is_dir():
            return ToolResult(False, "run_command", d.to_dict(),
                              {"error": f"Çalışma klasörü yok: {workdir}"})
        try:
            proc = subprocess.run(
                command, shell=True, cwd=str(workdir) if workdir else None,
                capture_output=True, text=True, timeout=timeout,
                encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
            truncated = len(out) > MAX_OUTPUT
            self.journal.append("tool", f"Komut çalıştı: {command[:120]}",
                                data={"command": command, "cwd": str(workdir) if workdir else None,
                                      "returncode": proc.returncode,
                                      "truncated": truncated})
            return ToolResult(proc.returncode == 0, "run_command", d.to_dict(), {
                "command": command, "returncode": proc.returncode,
                "output": out[:MAX_OUTPUT], "truncated": truncated,
            })
        except subprocess.TimeoutExpired:
            self.journal.append("tool", f"Komut zaman aşımı: {command[:120]}",
                                data={"command": command, "timeout": timeout})
            return ToolResult(False, "run_command", d.to_dict(), {
                "error": f"Komut {timeout} sn içinde bitmedi."})
        except OSError as e:
            return ToolResult(False, "run_command", d.to_dict(), {"error": str(e)})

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
            import ssl
            try:
                import certifi
                ctx = ssl.create_default_context(cafile=certifi.where())
            except ImportError:
                ctx = ssl.create_default_context()
            req = urllib.request.Request(
                url, headers={"User-Agent": "JarvisCore/0.1 (research)"})
            opener = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=ctx))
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
        git_exe = _git_exe()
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
                        timeout: int = 30) -> ToolResult:
        """Headless tarayıcı ile sayfa gözlemi (JS'li sayfalar için).

        fetch_url statik HTML okur; bu araç Playwright+Edge ile sayfayı
        gerçekten render eder ve metin + etkileşimli elementleri döner.
        Yalnızca gözlem — tıklama/form gönderimi YAPILMAZ.
        """
        from jarviscore.core import browser
        action = Action(type=ActionType.NETWORK_READ, url=url,
                        approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        res = browser.observe(url, timeout_ms=min(timeout, 60) * 1000)
        self.journal.append("tool", f"Tarayıcı gözlemi: {url[:120]}",
                            data={"url": url, "ok": res.get("ok"),
                                  "title": res.get("title", "")[:120]})
        return ToolResult(bool(res.get("ok")), "browser_observe",
                          d.to_dict(), res)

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
                url, headers={"User-Agent": "JarvisCore/0.1 (research)"})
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

    def multi_edit(self, path: str, edits: list[dict], *,
                   approved: bool = False) -> ToolResult:
        """Tek dosyada birden çok edit_file — hepsi ya da hiçbiri.

        Herhangi biri başarısız olursa dosya değiştirilmez (önce
        tüm eşleşmeler doğrulanır, sonra tek seferde yazılır).
        """
        p = self._resolve(path)
        action = Action(type=ActionType.WRITE_LOCAL, path=str(p),
                        approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        try:
            if not p.is_file():
                return ToolResult(False, "multi_edit", d.to_dict(),
                                  {"error": f"Dosya yok: {p}"})
            text = p.read_text(encoding="utf-8", errors="replace")
            # 1) tüm değişimleri bellekte doğrula
            new_text = text
            applied = 0
            for i, e in enumerate(edits or []):
                old, new = str(e.get("old", "")), str(e.get("new", ""))
                if not old:
                    return ToolResult(False, "multi_edit", d.to_dict(), {
                        "error": f"edit #{i}: 'old' boş"})
                cnt = new_text.count(old)
                if cnt == 0:
                    return ToolResult(False, "multi_edit", d.to_dict(), {
                        "error": f"edit #{i}: metin bulunamadı"})
                if cnt > 1 and not e.get("replace_all"):
                    return ToolResult(False, "multi_edit", d.to_dict(), {
                        "error": f"edit #{i}: {cnt} eşleşme — "
                                 "daha özgül metin seçin"})
                new_text = (new_text.replace(old, new)
                            if e.get("replace_all")
                            else new_text.replace(old, new, 1))
                applied += 1
            if not applied:
                return ToolResult(False, "multi_edit", d.to_dict(),
                                  {"error": "edit listesi boş"})
            diff = self._make_diff(str(p), text, new_text)
            p.write_text(new_text, encoding="utf-8")
            add_n = sum(self._nlines(str(e.get("new", "")))
                        * (text.count(str(e.get("old", "")))
                           if e.get("replace_all") else 1)
                        for e in (edits or []) if e.get("old"))
            rem_n = sum(self._nlines(str(e.get("old", "")))
                        * (text.count(str(e.get("old", "")))
                           if e.get("replace_all") else 1)
                        for e in (edits or []) if e.get("old"))
            self._emit_code_delta(add_n, rem_n)
            self.journal.append("file_change",
                                f"Çoklu düzenleme: {p} ({applied} edit)",
                                data={"path": str(p), "edits": applied,
                                      "diff": diff[:4000]})
            return ToolResult(True, "multi_edit", d.to_dict(), {
                "path": str(p), "applied": applied, "diff": diff})
        except OSError as e:
            return ToolResult(False, "multi_edit", d.to_dict(),
                              {"error": str(e)})

    def apply_patch(self, patch: str, *, approved: bool = False) -> ToolResult:
        """Unified diff uygular — birden çok dosyada çoklu hunk.

        Önce tüm dosyalar doğrulanır (politika + hunk eşleşmesi),
        hepsi uygunsa yazılır; biri bile başarısızsa hiçbir şey
        değişmez. Yeni dosya oluşturma desteklenmez — write_file kullan.
        """
        files = _parse_unified(patch or "")
        if not files:
            return ToolResult(False, "apply_patch", {}, {
                "error": "Diff ayrıştırılamadı — unified diff biçimi bekleniyor "
                         "(--- a/dosya +++ b/dosya ve @@ hunks)."})
        # 1) tüm dosyalar için politika kapısı + içerik doğrulaması
        staged: list[tuple[Path, str, str, str]] = []
        last_decision: dict = {}
        for f in files:
            p = self._resolve(f["path"])
            action = Action(type=ActionType.WRITE_LOCAL, path=str(p),
                            approved=approved)
            d, early = self._gate(action)
            if early:
                return early
            last_decision = d.to_dict()
            if not p.is_file():
                return ToolResult(False, "apply_patch", last_decision, {
                    "error": f"Dosya yok: {p} "
                             "(yeni dosya için write_file kullanın)"})
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                return ToolResult(False, "apply_patch", last_decision,
                                  {"error": str(e)})
            had_nl = text.endswith("\n")
            flines = text.split("\n")
            if had_nl and flines and flines[-1] == "":
                flines.pop()
            new_lines, err = _apply_hunks(flines, f["hunks"])
            if new_lines is None:
                return ToolResult(False, "apply_patch", last_decision,
                                  {"error": f"{p.name}: {err}"})
            new_text = "\n".join(new_lines) + ("\n" if had_nl else "")
            if len(new_text.encode("utf-8")) > MAX_WRITE_BYTES:
                return ToolResult(False, "apply_patch", last_decision,
                                  {"error": f"{p} sonucu çok büyük"})
            diff = self._make_diff(str(p), text, new_text)
            staged.append((p, text, new_text, diff))
        # 2) hepsi uygunsa yaz
        for p, _old, new_text, diff in staged:
            p.write_text(new_text, encoding="utf-8")
            self._emit_code_delta(self._nlines(new_text),
                                  self._nlines(_old))
            self.journal.append("file_change",
                                f"Yama uygulandı: {p}",
                                data={"path": str(p), "tool": "apply_patch",
                                      "diff": diff[:4000]})
        return ToolResult(True, "apply_patch", last_decision, {
            "files": [str(s[0]) for s in staged],
            "diffs": {str(s[0]): s[3][:3000] for s in staged},
        })

    def grep_code(self, root: str, pattern: str, *,
                  file_glob: str = "*", approved: bool = False,
                  max_results: int = 100) -> ToolResult:
        """Dosya İÇERİĞİNDE regex araması — 'hangi dosyada X var'."""
        import re as _re
        p = self._resolve(root)
        action = Action(type=ActionType.READ_LOCAL, path=str(p),
                        approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        try:
            rx = _re.compile(pattern, _re.IGNORECASE)
            matches = []
            for f in p.rglob(file_glob):
                if not f.is_file() or f.stat().st_size > MAX_READ_BYTES:
                    continue
                try:
                    for i, line in enumerate(
                            f.read_text(encoding="utf-8",
                                        errors="replace").splitlines(), 1):
                        if rx.search(line):
                            matches.append({
                                "file": str(f), "line": i,
                                "text": line.strip()[:200]})
                            if len(matches) >= max_results:
                                break
                except OSError:
                    continue
                if len(matches) >= max_results:
                    break
            self.journal.append("tool",
                                f"İçerik araması: /{pattern}/ @ {p.name}",
                                data={"root": str(p), "count": len(matches)})
            return ToolResult(True, "grep_code", d.to_dict(), {
                "root": str(p), "pattern": pattern, "matches": matches})
        except _re.error as e:
            return ToolResult(False, "grep_code", d.to_dict(),
                              {"error": f"Geçersiz regex: {e}"})
        except OSError as e:
            return ToolResult(False, "grep_code", d.to_dict(),
                              {"error": str(e)})

    def python_exec(self, code: str, *, timeout: int = 30,
                    approved: bool = False) -> ToolResult:
        """Kısa Python snippet'i çalıştırır — test/doğrulama için.

        Kod data/_snippets altına yazılır ve sistem python'ıyla
        çalıştırılır; çıktı 20KB ile sınırlı, süre aşımında öldürülür.
        """
        code = (code or "").strip()
        if not code:
            return ToolResult(False, "python_exec", {"allowed": False},
                              {"error": "Kod boş"})
        if len(code) > 50_000:
            return ToolResult(False, "python_exec", {"allowed": False},
                              {"error": "Kod çok büyük (50KB sınırı)"})
        # B3: kodu komut alanına da koy — politika motoru tehlike/finans
        # taramasını gerçek içerik üzerinde yapsın. `python_exec:` öneki
        # ayrıca override edilemez onay kuralını tetikler.
        action = Action(type=ActionType.RUN_COMMAND,
                        command=f"python_exec:{len(code)} karakter\n"
                                f"{code[:4000]}",
                        detail="Python snippet", approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        snip_dir = Path(__file__).resolve().parents[3] / "data" / "_snippets"
        snip_dir.mkdir(parents=True, exist_ok=True)
        f = snip_dir / f"s_{int(time.time()*1000)}.py"
        try:
            f.write_text(code, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(f)], capture_output=True, text=True,
                timeout=timeout, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = (proc.stdout or "") + (
                ("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
            self.journal.append("tool", "Python snippet çalıştı",
                                data={"bytes": len(code),
                                      "rc": proc.returncode})
            return ToolResult(proc.returncode == 0, "python_exec",
                              d.to_dict(), {
                "returncode": proc.returncode,
                "output": out[:MAX_OUTPUT],
            })
        except subprocess.TimeoutExpired:
            return ToolResult(False, "python_exec", d.to_dict(),
                              {"error": f"{timeout} sn zaman aşımı"})
        finally:
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass

    def search_files(self, root: str, pattern: str, *,
                     approved: bool = False) -> ToolResult:
        """Basit glob araması (okuma sınıfı)."""
        p = self._resolve(root)
        action = Action(type=ActionType.READ_LOCAL, path=str(p), approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        try:
            matches = [str(m) for m in p.rglob(pattern)][:500]
            self.journal.append("tool", f"Dosya araması: {pattern} @ {p}",
                                data={"root": str(p), "pattern": pattern,
                                      "count": len(matches)})
            return ToolResult(True, "search_files", d.to_dict(), {
                "root": str(p), "pattern": pattern, "matches": matches,
            })
        except OSError as e:
            return ToolResult(False, "search_files", d.to_dict(), {"error": str(e)})

    def memory_search(self, query: str, *, limit: int = 8,
                      semantic: bool = False,
                      approved: bool = False) -> ToolResult:
        """Sohbet arşivinde arama — FTS5 tam metin; semantic=True ise
        bge-m3 vektör benzerliği (anlam bazlı). Salt-okunur."""
        # B4: hardcoded approved=True kaldırıldı — diğer okuma araçları
        # gibi aynı politika kapısından geçer (ve journal'a yazılır).
        d, early = self._gate(Action(type=ActionType.READ_LOCAL,
                                     approved=approved))
        if early:
            return early
        try:
            from .archive import archive as _arch
            if semantic:
                from .embeddings import embedder
                if not embedder.available():
                    return ToolResult(True, "memory_search", d.to_dict(), {
                        "query": query, "items": [],
                        "note": "semantic unavailable — embedding yok"})
                vecs = embedder.embed([query])
                if not vecs:
                    return ToolResult(True, "memory_search", d.to_dict(), {
                        "query": query, "items": [],
                        "note": "embedding servisi yanıt vermedi"})
                items = _arch.semantic_search(vecs[0], limit=limit)
            else:
                items = _arch.search(query, limit=limit)
            slim = [{"role": i.get("role"), "ts": i.get("ts"),
                     "conversation_id": i.get("conversation_id"),
                     "content": (i.get("content") or "")[:300]}
                    for i in items]
            self.journal.append("tool", f"Arşiv araması: {query[:60]}",
                                data={"query": query, "semantic": semantic,
                                      "count": len(slim)})
            return ToolResult(True, "memory_search", d.to_dict(), {
                "query": query, "items": slim})
        except Exception as e:
            return ToolResult(False, "memory_search", d.to_dict(),
                              {"error": str(e)})

    def forge_tool(self, name: str, code: str, *,
                   description: str = "",
                   approved: bool = False) -> ToolResult:
        """Self-forging: modelin önerdiği Python aracı karantinadan
        geçirilip özel araç (custom:) olarak kaydedilir.

        Güvenlik: dosya WRITE_LOCAL kapısından geçer, statik tarama
        (quarantine) bulgu verirse KAYDEDİLMEZ; çalışma zamanı her
        çağrı run_command politika kapısından geçmeye devam eder."""
        from . import customtools, quarantine
        slug = re.sub(r"[^a-zA-Z0-9_-]", "-",
                      (name or "").strip()).strip("-_")
        if len(slug) < 2:
            return ToolResult(False, "forge_tool", {}, {
                "error": "Araç adı geçersiz (2+ harf/rakam/-/_)"})
        if not code or not code.strip():
            return ToolResult(False, "forge_tool", {}, {"error": "Kod boş"})
        if len(code.encode("utf-8", "ignore")) > 64 * 1024:
            return ToolResult(False, "forge_tool", {}, {
                "error": "Kod 64KB sınırını aşıyor"})
        fdir = Path(quarantine.QUAR_DIR).parent / "forged_tools"
        fdir.mkdir(parents=True, exist_ok=True)
        fpath = fdir / f"{slug}.py"
        action = Action(type=ActionType.WRITE_LOCAL, path=str(fpath),
                        approved=approved)
        d, err = self._gate(action)
        if err:
            return err
        try:
            fpath.write_text(code, encoding="utf-8")
        except OSError as e:
            return ToolResult(False, "forge_tool", d.to_dict(),
                              {"error": str(e)})
        q = quarantine.quarantine.submit(fpath, name=f"forge:{slug}",
                                         origin="self-forge")
        rec = q.get("record") or {}
        if rec.get("verdict") != "approved":
            return ToolResult(False, "forge_tool", d.to_dict(), {
                "error": "Karantina onaylanmadı — araç kaydedilmedi",
                "findings": rec.get("findings") or ["bilinmeyen"],
                "quarantine_id": rec.get("id"),
                "pending_human": rec.get("verdict") == "pending"})
        cmd = f'"{sys.executable}" "{fpath}" {{args}}'
        added = customtools.add(
            slug, cmd,
            description=description or f"Forge edilmiş araç: {slug}")
        if not added.get("ok"):
            return ToolResult(False, "forge_tool", d.to_dict(), {
                "error": added.get("error")})
        self.journal.append(
            "tool", f"Self-forge: '{slug}' kaydedildi "
                    f"(karantina {rec.get('id')})",
            data={"tool": slug, "quarantine": rec.get("id")})
        return ToolResult(True, "forge_tool", d.to_dict(), {
            "name": slug, "path": str(fpath), "command": cmd,
            "quarantine_id": rec.get("id"),
            "hint": f"Çalıştırmak için custom:{slug} <argümanlar> "
                    "(run_command politika kapısından geçer)"})
