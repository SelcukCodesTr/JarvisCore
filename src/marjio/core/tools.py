"""Araç katmanı: dosya, dizin ve terminal eylemleri.

Her araç çağrısı önce PolicyEngine'den geçer; karar günlük'e yazılır.
Onay gerektiren eylemler `approved=False` ile çağrıldığında çalıştırılmaz,
çağırana onay kartı verisi döndürülür. Onay sonrası aynı çağrı
`approved=True` ile tekrarlanır.

Faz C3: ağ/git ve kod düzenleme sorumlulukları mixin'lere bölündü; bu
dosya ortak giriş noktası ve `ToolLayer` sınıfıdır.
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

from marjio.core.journal import Journal
from marjio.policy.engine import PolicyEngine
from marjio.policy.model import (Action, ActionType, Decision,
                                     PermissionMode)

from .tools_base import (  # noqa: F401 — geriye dönük uyumluluk
    MAX_READ_BYTES, MAX_WRITE_BYTES, MAX_OUTPUT,
    ToolResult, _parse_unified, _apply_hunks)
from .coherence import (ReadLedger, is_probably_readonly,
                        not_found_payload)
from .tools_artifacts import ToolsArtifactsMixin
from .tools_code import ToolsCodeMixin
from .tools_web import ToolsWebMixin

_GIT_EXE_CACHE: str | None = None

REQUEST_MODE: contextvars.ContextVar = contextvars.ContextVar(
    "marjio_request_mode", default=None)
# S31/F3 — HTTP isteğini doğrulayan token scope'u (admin|write|read|None).
# None = doğrudan yerel çağrı/test (eski davranış korunur).
REQUEST_SCOPE: contextvars.ContextVar = contextvars.ContextVar(
    "marjio_request_scope", default=None)
# Worktree yönetim komutları (begin/merge/discard) ana repo'da
# çalışmalı — bu contextvar set iken _resolve remap yapmaz.
WT_BYPASS: contextvars.ContextVar = contextvars.ContextVar(
    "marjio_wt_bypass", default=False)
# Faz 2 — ajan turu içinde read/komut dedup'ı açık; diğer çağıranlar
# (UI, test, autonomous, kural-niyeti) eski davranışı görür.
READ_CACHE: contextvars.ContextVar = contextvars.ContextVar(
    "marjio_read_cache", default=False)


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



class ToolLayer(ToolsWebMixin, ToolsCodeMixin, ToolsArtifactsMixin):
    """Politika kapılı dosya/komut/araç katmanı."""

    def __init__(self, engine: PolicyEngine, journal: Journal) -> None:
        self.engine = engine
        self.journal = journal
        # Kod satırı istatistiği için geri çağrı: (yazılan, silinen)
        self.on_code_delta = None
        # forget_memory aracı için depo erişimi — app.py bağlar
        self.forget_memory_fn = None
        # Faz 1 — edit coherence ledger: dosya başına son bilinen
        # (mtime,size); edit hatalarında unread/stale/fresh triage'si.
        self._coherence = ReadLedger()
        # Faz 2 — salt-okuma komut dedup'ı: (komut,cwd) → {ts,epoch}.
        self._cmd_cache: dict = {}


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
            # PLAN-3.0 Faz 3.1 — öğrenen otonomi: aynı kalıp yeterince
            # onaylandıysa ve konum normal ise SERBEST modda otomatik
            # geç; her geçiş journal'a auto_approved olarak yazılır.
            try:
                from marjio.core import approval_patterns as _ap
                _lc = (d.location_class.value
                       if d.location_class else "")
                _path = action.path or action.command or ""
                _auto = (self.engine.mode == PermissionMode.SERBEST
                         and _ap.is_trusted(
                             action.type.value, _path, _lc))
                _why = "pattern"
                if not _auto and self.engine.mode == PermissionMode.SERBEST:
                    # 3.2 Oturum güveni / 3.3 Proje güveni — yalnızca
                    # write_local + normal konum; silme/komut/sistem
                    # asla bu yollardan açılmaz.
                    if (action.type.value == "write_local"
                            and _lc == "normal"):
                        if _ap.session_trust():
                            _auto, _why = True, "session"
                        elif _ap.project_trust(
                                action.path or "") == "high":
                            _auto, _why = True, "project"
                if _auto:
                    self.journal.append(
                        "auto_approved",
                        f"Otomatik onay ({_why}): {action.describe()}",
                        data={"action": action.type.value,
                              "target": _path,
                              "via": _why})
                    # Karar kopyası: requires_approval kapalı +
                    # metadata'da auto_approved — downstream
                    # d.to_dict() "onay bekliyor" gibi görünmesin.
                    return replace(
                        d, requires_approval=False,
                        metadata={**(d.metadata or {}),
                                  "auto_approved": _why}), None
            except Exception:
                pass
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
        p = Path(s).expanduser().resolve()
        # Aktif git worktree varsa repo-içi yollar wt köküne eşlenir
        # (worktree.py); WT_BYPASS yönetim komutlarını korur.
        if not WT_BYPASS.get():
            try:
                from marjio.core import worktree as _wt  # noqa: PLC0415
                p = _wt.map_path(p)
            except Exception:  # noqa: BLE001 — asla çözümlemeyi bozma
                pass
        return p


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


    def read_file(self, path: str, *, approved: bool = False,
                  max_bytes: int | None = None,
                  refresh: bool = False) -> ToolResult:
        p = self._resolve(path)
        action = Action(type=ActionType.READ_LOCAL, path=str(p), approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        limit = MAX_READ_BYTES if max_bytes is None else max_bytes
        try:
            if not p.is_file():
                return ToolResult(False, "read_file", d.to_dict(),
                                  {"error": f"Dosya değil veya yok: {p}"})
            size = p.stat().st_size
            if size > limit:
                return ToolResult(False, "read_file", d.to_dict(), {
                    "error": f"Dosya çok büyük ({size} bayt > {limit})."})
            # Faz 2 — read cache: ajan turunda aynı içerik ikinci kez
            # istenirse tam metin yerine stub döner (ctx israfı kesilir).
            # İçerik yazma/harici değişiklikle farklılaştıysa ya da bu
            # sürüm hiç sunulmadıysa (served=False) tam okuma yapılır.
            # refresh=true her zaman tam okuma zorlar (kompakt sonrası
            # modelin kaçış kapısı).
            if (READ_CACHE.get() and not refresh
                    and self._coherence.is_served(p)):
                return ToolResult(True, "read_file", d.to_dict(), {
                    "path": str(p), "size": size, "unchanged": True,
                    "cached": True,
                    "note": ("Dosya bu oturumda bilinen son durumla aynı "
                             "— içerik değişmedi; tamamı önceki araç "
                             "çıktısında mevcut. Gerçekten tam "
                             "içerik gerekiyorsa refresh=true ile tekrar "
                             "okuyun.")})
            text = p.read_text(encoding="utf-8", errors="replace")
            self.journal.append("tool", f"Dosya okundu: {p}",
                                data={"path": str(p), "size": size})
            self._coherence.note_read(p)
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
            # Windows'ta salt-okunur (R) öznitelikli dosya/dizinler
            # rmtree/unlink'te WinError 5 verir — OneDrive veya
            # attrib ile oluşan 'R' dizinler sahada yakalandı.
            # onexc: chmod ile yazılabilir yapıp tekrarla.
            def _chmod_retry(func, path, _exc):
                try:
                    import os as _os
                    import stat as _st
                    _os.chmod(path, _st.S_IWRITE)
                    func(path)
                except Exception:
                    raise _exc
            if is_dir:
                shutil.rmtree(p, onexc=_chmod_retry)
            else:
                try:
                    p.unlink()
                except PermissionError:
                    import os as _os
                    import stat as _st
                    _os.chmod(p, _st.S_IWRITE)
                    p.unlink()
            self.journal.append("file_change",
                                f"{'Klasör' if is_dir else 'Dosya'} silindi: {p}",
                                data={"path": str(p), "kind": "dir" if is_dir else "file"})
            self._coherence.forget(p)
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
            if p.is_dir():
                return ToolResult(False, "write_file", d.to_dict(), {
                    "error": (f"'{p}' bir klasör — dosya yolu ver "
                              "(örn. klasör\\dosya.txt).")})
            old = p.read_text(encoding="utf-8", errors="replace") if existed and p.is_file() else None
            diff = self._make_diff(str(p), old, content)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            # PLAN-3.0 Faz 2.1 — post-condition: yazılan içerik geri
            # okunup doğrulanır; uymazsa model "doğrulama başarısız"
            # görüp bir sonraki turda düzeltir.
            try:
                if p.read_text(encoding="utf-8",
                               errors="replace") != content:
                    return ToolResult(False, "write_file", d.to_dict(), {
                        "error": "DOĞRULAMA BAŞARISIZ: yazılan içerik "
                                 "diskte beklenenle uyuşmuyor — dosyayı "
                                 "yeniden yazmayı dene."})
            except OSError:
                pass
            self._emit_code_delta(self._nlines(content),
                                  self._nlines(old))
            self.journal.append("file_change", f"Dosya yazıldı: {p}",
                                data={"path": str(p), "existed": existed,
                                      "bytes": len(data),
                                      "diff": diff[:4000]})
            self._coherence.note_write(p)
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
                # Faz 1 — coherence triage: 'bulunamadı' hatası dosyanın
                # modelce bilinip bilinmediğine göre yönlendirir.
                pay = not_found_payload(
                    p, self._coherence.status(p), text, old)
                return ToolResult(False, "edit_file", d.to_dict(), pay)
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
            # PLAN-3.0 Faz 2.1 — post-condition: yeni içerik geri
            # okunur; `new` metni bulunmalı, replace_all'da `old`
            # kalmamalı.
            try:
                _rb = p.read_text(encoding="utf-8", errors="replace")
                if _rb != updated or (replace_all and old in _rb):
                    return ToolResult(False, "edit_file", d.to_dict(), {
                        "error": "DOĞRULAMA BAŞARISIZ: düzenleme diskte "
                                 "beklenen sonucu üretmedi — dosyayı "
                                 "yeniden okuyup düzeltmeyi tekrarla."})
            except OSError:
                pass
            reps = count if replace_all else 1
            self._emit_code_delta(self._nlines(new) * reps,
                                  self._nlines(old) * reps)
            self.journal.append("file_change",
                                f"Dosya düzenlendi: {p}",
                                data={"path": str(p), "occurrences": count,
                                      "replace_all": replace_all,
                                      "diff": existed_diff[:4000]})
            self._coherence.note_write(p)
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


    @staticmethod
    def _is_delete_command(command: str) -> bool:
        """S32/F4 — silme komutunu kabuk sarmalayıcıları ve zincirleri
        içinde de yakalar. Regex öneki yerine segment bazlı ilk token
        kontrolü yapılır; `cmd /c del`, `echo & rd`, `pwsh -c rm` kaçmaz."""
        text = str(command or "").lower()
        text = re.sub(
            r"\b(?:cmd(?:\.exe)?|powershell(?:\.exe)?|pwsh)\s+"
            r"(?:/c|-c|-command)\s*", "", text)
        text = re.sub(r"\bstart\s+", "", text)
        delete_cmds = {"del", "erase", "rmdir", "rd", "rm",
                       "remove-item", "remove-itemproperty", "ri"}
        for seg in re.split(r"&&|\|\||[&|;\n]", text):
            seg = seg.strip().lstrip("\"'")
            m = re.match(r"([a-z][a-z0-9._-]*)\b", seg)
            if m and m.group(1) in delete_cmds:
                return True
        return bool(re.search(r"\bremove-item(?:property)?\b", text))

    def run_command(self, command: str, *, cwd: str | None = None,
                    timeout: int = 60, approved: bool = False,
                    refresh: bool = False) -> ToolResult:
        # Model timeout parametresi önerebilir — sınırlı tut (5sn-15dk)
        try:
            timeout = max(5, min(int(timeout), 900))
        except (TypeError, ValueError):
            timeout = 60
        action = Action(type=ActionType.RUN_COMMAND, command=command,
                        path=cwd, approved=approved)
        d, early = self._gate(action)
        if early:
            return early
        # Silme komutları delete_path'e yönlendirilir — DELETE_LOCAL
        # onay kapısından kaçamak ve yanlış-yol riski taşımasın.
        # Komut zinciri başlangıcında veya &&/||/;/| sonrası "del",
        # "erase", "rmdir", "rd", "rm -", "Remove-Item" yakalanır.
        if self._is_delete_command(command):
            return ToolResult(False, "run_command", {}, {
                "error": "Silme komutları run_command ile yapılamaz. "
                         "delete_path aracını kullan (politika onayından "
                         "geçer, journal'a yazılır)."})
        workdir = self._resolve(cwd) if cwd else None
        if workdir and not workdir.is_dir():
            return ToolResult(False, "run_command", d.to_dict(),
                              {"error": f"Çalışma klasörü yok: {workdir}"})
        # Faz 2 — komut dedup'ı: salt-okuma kabuk komutu (get-content,
        # dir, findstr...) ajan turunda kısa süre önce aynı cwd'de
        # çalıştıysa ve biz o zamandan beri dosya yazmadıysak tam
        # çıktı yerine stub döner. Dürüstlük: stub "değişmedi"
        # İDDİA ETMEZ — harici değişikliği bilemeyiz; refresh=true
        # ile model gerçek çıktıyı zorla alabilir. TTL 120 sn.
        _ck = None
        if (READ_CACHE.get() and not refresh
                and is_probably_readonly(command)):
            _ck = (os.path.normcase(command.strip()),
                   os.path.normcase(str(workdir)) if workdir else "")
            ent = self._cmd_cache.get(_ck)
            if ent and ent["epoch"] == self._coherence.epoch \
                    and time.time() - ent["ts"] < 120:
                return ToolResult(True, "run_command", d.to_dict(), {
                    "command": command, "cached": True,
                    "note": (f"Bu komut {max(1, int(time.time() - ent['ts']))} "
                             "sn önce aynı durumda çalıştırıldı — çıktı "
                             "o zamanki durumdu, dışarıdan değişmiş "
                             "olabilir. Güncel çıktı için refresh=true "
                             "ile tekrar çalıştırın.")})
        try:
            # Popen + communicate: timeout'ta süreci ÖLDÜRMEYİP
            # jobs kuyruğuna devret — uzun indirme/kurulumlar
            # yarıda kesilmez, agent "sen yap" demez (S44).
            proc = subprocess.Popen(
                command, shell=True,
                cwd=str(workdir) if workdir else None,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                so, se = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                jid = self._detach_to_job(proc, command, workdir)
                self.journal.append(
                    "tool",
                    f"Komut zaman aşımı → arka plan işi: {command[:120]}",
                    data={"command": command, "timeout": timeout,
                          "job_id": jid})
                return ToolResult(False, "run_command", d.to_dict(), {
                    "command": command, "background": True,
                    "job_id": jid,
                    "error": (f"Komut {timeout} sn içinde bitmedi — "
                              f"süreç öldürülmedi, arka plan işine "
                              f"devredildi (job: {jid}). Durumu "
                              f"job_status aracıyla kontrol edebilirsin; "
                              f"kullanıcıya 'sen yap' deme.")})
            out = (so or "") + (("\n[stderr]\n" + se) if se else "")
            truncated = len(out) > MAX_OUTPUT
            if _ck is not None and proc.returncode == 0:
                self._cmd_cache[_ck] = {
                    "ts": time.time(), "epoch": self._coherence.epoch}
            self.journal.append("tool", f"Komut çalıştı: {command[:120]}",
                                data={"command": command, "cwd": str(workdir) if workdir else None,
                                      "returncode": proc.returncode,
                                      "truncated": truncated})
            return ToolResult(proc.returncode == 0, "run_command", d.to_dict(), {
                "command": command, "returncode": proc.returncode,
                "output": out[:MAX_OUTPUT], "truncated": truncated,
            })
        except OSError as e:
            return ToolResult(False, "run_command", d.to_dict(), {"error": str(e)})

    @staticmethod
    def _detach_to_job(proc: subprocess.Popen, command: str,
                       workdir: Path | None) -> str:
        """Zaman aşımına uğrayan süreci öldürmeden jobs kuyruğuna
        devreder — aynı Popen beklemeye devam eder; bitince çıkış
        kodu + çıktı kuyruğu job kaydına yazılır."""
        from marjio.core import jobs as _jobs

        def _wait() -> str:
            try:
                so, se = proc.communicate()
            except Exception as e:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:
                    pass
                raise RuntimeError(f"bekleme hatası: {e}") from e
            tail = ((so or "") + (se or ""))[-1200:]
            if proc.returncode != 0:
                raise RuntimeError(f"rc={proc.returncode} · {tail}")
            return f"rc=0 · {tail}"

        return _jobs.start("command", f"komut: {command[:120]}", _wait)

    def job_status(self, job_id: str = "", *,
                   approved: bool = False) -> ToolResult:
        """Arka plan işlerini listeler — run_command zaman aşımı
        devirleri ve diğer jobs.start kayıtları. job_id verilirse
        yalnızca o iş döner. Salt-okunur."""
        from marjio.core import jobs as _jobs
        items = _jobs.list_jobs(20)
        if job_id:
            items = [j for j in items if j.get("id") == job_id]
            if not items:
                return ToolResult(False, "job_status", {}, {
                    "error": f"İş bulunamadı: {job_id}"})
        now = time.time()
        rows = []
        for j in items:
            dur = round((j.get("ts_end") or now) - j.get("ts_start", now))
            rows.append({
                "id": j.get("id"), "kind": j.get("kind"),
                "label": j.get("label"), "status": j.get("status"),
                "attempts": j.get("attempts", 0),
                "duration_s": dur,
                "detail": str(j.get("detail") or "")[:300]})
        return ToolResult(True, "job_status", {}, {
            "jobs": rows, "count": len(rows)})

