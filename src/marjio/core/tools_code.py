"""Kod düzenleme/arama araçları (ToolLayer mixin) — Faz C3."""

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

from .coherence import not_found_payload
from .tools_base import (  # noqa: F401
    MAX_OUTPUT, MAX_READ_BYTES, MAX_WRITE_BYTES,
    ToolResult, _parse_unified, _apply_hunks)


def _kill_tree(proc: subprocess.Popen) -> None:
    """Süreç + tüm torunlarını öldürür.

    Windows'ta `taskkill /T /F` tüm ağacı süpürür; POSIX'te process
    group kill denenir, olmazsa doğrudan kill'e düşer.
    """
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
        try:
            os.killpg(os.getpgid(proc.pid), 9)  # noqa: PLR2004
        except Exception:  # noqa: BLE001 — group yoksa tek süreç
            proc.kill()
    except Exception:  # noqa: BLE001
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


class ToolsCodeMixin:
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
                    # Faz 1 — coherence triage (edit_file ile aynı)
                    pay = not_found_payload(
                        p, self._coherence.status(p), text, old,
                        what=f"edit #{i} eski metni")
                    pay["error"] = (f"edit #{i}: " + pay["error"])
                    return ToolResult(False, "multi_edit", d.to_dict(),
                                      pay)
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
            self._coherence.note_write(p)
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
                # Faz 1 — hunk tutmazsa dosyanın modelce bilinip
                # bilinmediğini ekle: unread/stale ise yeniden okuma
                # gerektiği nettir.
                coh = self._coherence.status(p)
                pay = {"error": f"{p.name}: {err}",
                       "coherence": coh}
                if coh in ("unread", "stale"):
                    pay["hint"] = (
                        "Dosya bu oturumda okunmamış veya son okumadan "
                        "sonra değişmiş — apply_patch'ten önce "
                        "read_file ile güncel içeriği alın.")
                return ToolResult(False, "apply_patch", last_decision,
                                  pay)
            new_text = "\n".join(new_lines) + ("\n" if had_nl else "")
            if len(new_text.encode("utf-8")) > MAX_WRITE_BYTES:
                return ToolResult(False, "apply_patch", last_decision,
                                  {"error": f"{p} sonucu çok büyük"})
            diff = self._make_diff(str(p), text, new_text)
            staged.append((p, text, new_text, diff))
        # 2) hepsi uygunsa yaz
        for p, _old, new_text, diff in staged:
            p.write_text(new_text, encoding="utf-8")
            self._coherence.note_write(p)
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
            proc = subprocess.Popen(
                [sys.executable, str(f)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                so, se = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                # subprocess.run'un aksine torun süreçleri de ölür —
                # snippet'in spawn ettiği alt süreçler yetim kalmasın.
                _kill_tree(proc)
                return ToolResult(False, "python_exec", d.to_dict(), {
                    "error": f"{timeout} sn zaman aşımı — "
                             "süreç ağacı sonlandırıldı"})
            out = (so or "") + (
                ("\n[stderr]\n" + se) if se else "")
            self.journal.append("tool", "Python snippet çalıştı",
                                data={"bytes": len(code),
                                      "rc": proc.returncode})
            return ToolResult(proc.returncode == 0, "python_exec",
                              d.to_dict(), {
                "returncode": proc.returncode,
                "output": out[:MAX_OUTPUT],
            })
        except OSError as e:
            return ToolResult(False, "python_exec", d.to_dict(),
                              {"error": str(e)})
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


    def forget_memory(self, query: str, *,
                      approved: bool = False) -> ToolResult:
        """Persona + proje hafızasından eşleşen kayıtları siler (K2).

        Model "sildim/unuttum" demeden önce bunu çağırmalıdır —
        onay kapısından geçer, sonuçta silinen kayıtlar döner."""
        d, early = self._gate(Action(type=ActionType.DELETE_LOCAL,
                                     path="hafiza:" + (query or "")[:80],
                                     approved=approved))
        if early:
            return early
        fn = getattr(self, "forget_memory_fn", None)
        if fn is None:
            return ToolResult(False, "forget_memory", d.to_dict(),
                              {"error": "hafıza deposu bağlı değil"})
        try:
            removed = fn(query or "")
        except Exception as e:
            return ToolResult(False, "forget_memory", d.to_dict(),
                              {"error": str(e)})
        self.journal.append("tool",
                            f"Hafıza silme: {(query or '')[:60]}",
                            data={"query": query, "removed": len(removed)})
        return ToolResult(True, "forget_memory", d.to_dict(), {
            "query": query, "removed": removed,
            "count": len(removed)})


    def knowledge_ingest(self, source: str = "", *,
                         title: str = "", project_id: str = "",
                         approved: bool = False) -> ToolResult:
        """Bilgi besleme hattı: dosya/klasör/URL/metin → vektör indeksi.

        `source` üç biçimden biri: mevcut dosya/klasör yolu (READ_LOCAL
        kapısı), http(s) adresi (NETWORK_READ kapısı) veya serbest
        metin (kullanıcının kendi içeriği — kapısız, hafıza yazımı
        gibi). Sonuç `kind="doc"` parçaları olarak indekslenir; sonraki
        sohbetlerde anlamsal aramayla bağlama düşer."""
        src = (source or "").strip()
        if not src:
            return ToolResult(False, "knowledge_ingest", {}, {
                "error": "source gerekli — dosya yolu, URL veya metin"})
        from . import ingest as _ing
        low = src.lower()
        is_url = low.startswith(("http://", "https://"))
        p = None if is_url else Path(src).expanduser()
        is_path = bool(p) and (
            p.is_file() or p.is_dir()
            or bool(re.match(r"^([A-Za-z]:[\\/]|\\\\)", src))
            or bool(p.suffix))
        if is_url:
            d, early = self._gate(Action(type=ActionType.NETWORK_READ,
                                         url=src, approved=approved))
            if early:
                return early
            res = _ing.ingest_url(src, project_id=project_id or "")
        elif is_path:
            d, early = self._gate(Action(type=ActionType.READ_LOCAL,
                                         path=src, approved=approved))
            if early:
                return early
            try:
                res = (_ing.ingest_dir(p, project_id=project_id or "")
                       if p.is_dir() else
                       _ing.ingest_file(p, project_id=project_id or ""))
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "error": str(e)[:200]}
        else:
            # Serbest metin — kullanıcının kendi içeriği; hafıza
            # yazımı gibi politika kapısı istemez, journal'a düşer.
            d = Decision(allowed=True,
                         matched_rule="bilgi-kaynak-metni")
            res = _ing.ingest_text(src, title=title,
                                   project_id=project_id or "")
        ok = bool(res.get("ok"))
        doc = res.get("doc") or {}
        self.journal.append(
            "tool", f"Bilgi besleme: {src[:80]}",
            data={"ok": ok, "doc_id": doc.get("id"),
                  "indexed": res.get("indexed"),
                  "ingested": res.get("ingested"),
                  "error": res.get("error")})
        return ToolResult(ok, "knowledge_ingest", d.to_dict(), {
            "ok": ok, "doc": doc or None,
            "indexed": res.get("indexed"),
            "ingested": res.get("ingested"),
            "failed": res.get("failed"),
            "error": res.get("error")})

    def knowledge_search(self, query: str, *, k: int = 8,
                         project_id: str = "",
                         approved: bool = False) -> ToolResult:
        """Yalnızca bilgi bankası (kind=doc) parçalarında anlamsal arama.

        'banka ne dedi', 'kaydettiğim belgede ne vardı' sorularında
        genel hafıza aramasından (memory_search) daha isabetli sonuç
        verir — yalnızca bilerek indekslenen belgeleri tarar."""
        d, early = self._gate(Action(type=ActionType.READ_LOCAL,
                                     approved=approved))
        if early:
            return early
        try:
            from . import vectormem as _vm
            hits = _vm.search(query or "", k=max(1, min(int(k or 8), 20)),
                              kind="doc",
                              project_id=project_id or None)
            slim = [{"score": h.get("score"), "text": h.get("text"),
                     "ref": h.get("ref"),
                     "title": (h.get("title") or "")}
                    for h in hits]
            self.journal.append("tool",
                                f"Bilgi araması: {(query or '')[:60]}",
                                data={"query": query, "count": len(slim)})
            return ToolResult(True, "knowledge_search", d.to_dict(), {
                "query": query, "items": slim})
        except Exception as e:
            return ToolResult(False, "knowledge_search", d.to_dict(),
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

