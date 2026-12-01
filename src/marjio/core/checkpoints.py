"""Run checkpoint'leri — dosya değişiklikleri öncesi snapshot (v2.4.0).

Cline shadow-git / Aider checkpoint karşılığı: write_file/edit_file/
multi_edit/apply_patch çalışmadan ÖNCE orijinal içerik
`data/checkpoints/<run_id>/` altına kopyalanır. Git'siz çalışır —
proje repo olmak zorunda değil; binary-safe (bayt kopyası).

Ayrıca `run_command` için git-dirty kaydı: repo ise komut öncesi/
sonrası `git status --porcelain` farkı manifest'e yazılır — "komut
neyi kirletti" sorusunun cevabı. Repo değilse sessizce atlanır.

Manifest: `data/checkpoints/<run_id>/manifest.json`
  {"files": [{path, backup, tool, ts}],
   "shell": [{cmd, pre_dirty, post_dirty}]}
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
CKPT_ROOT = DATA / "checkpoints"

_FILE_TOOLS = {"write_file", "edit_file", "multi_edit", "apply_patch",
               "create_file", "delete_file"}
_MAX_FILE_BYTES = 2 * 1024 * 1024      # 2MB üstü dosya snapshot'lanmaz
_GIT_TIMEOUT = 10


def _run_dir(run_key: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(run_key or "misc"))[:80]
    return CKPT_ROOT / safe


def _manifest_path(run_dir: Path) -> Path:
    return run_dir / "manifest.json"


def _load_manifest(run_dir: Path) -> dict[str, Any]:
    try:
        f = _manifest_path(run_dir)
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    return {"files": [], "shell": []}


def _save_manifest(run_dir: Path, man: dict[str, Any]) -> None:
    try:
        run_dir.mkdir(parents=True, exist_ok=True)
        _manifest_path(run_dir).write_text(
            json.dumps(man, ensure_ascii=False, indent=1),
            encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _resolve(path: str, fs_root: str) -> Path:
    p = Path(str(path).strip().strip("'\""))
    if not p.is_absolute() and fs_root:
        p = Path(fs_root) / p
    return p


def snapshot(run_key: str, path: str, tool: str,
             fs_root: str = "") -> dict[str, Any] | None:
    """Dosya değişikliğinden ÖNCE çağrılır — orijinali run dizinine
    kopyalar. Aynı run'da aynı path ikinci kez snapshot'lanmaz
    (restore run-öncesi haline döner, ara hallere değil).

    Dosya yoksa (yeni dosya oluşturma) yine de manifest'e 'new'
    kaydı düşer — restore'da silme olarak yorumlanır.
    Dönen: manifest entry veya None."""
    try:
        if not run_key:
            return None
        p = _resolve(path, fs_root)
        run_dir = _run_dir(run_key)
        man = _load_manifest(run_dir)
        # Aynı path zaten snapshot'lıysa tekrar kopyalama
        for e in man.get("files", []):
            if e.get("path") == str(p):
                return e
        entry: dict[str, Any] = {
            "path": str(p), "tool": tool,
            "ts": time.time(), "is_new": not p.exists()}
        if p.exists():
            if p.is_file() and p.stat().st_size <= _MAX_FILE_BYTES:
                bdir = run_dir / "orig"
                bdir.mkdir(parents=True, exist_ok=True)
                # path'i güvenli dosya adına çevir
                safe = re.sub(r"[^A-Za-z0-9_.-]", "_",
                              str(p).lstrip("\\/")[:180])
                backup = bdir / f"{len(man['files']):03d}_{safe}"
                shutil.copy2(p, backup)
                entry["backup"] = str(backup)
            elif p.is_dir():
                entry["is_dir"] = True
        man.setdefault("files", []).append(entry)
        _save_manifest(run_dir, man)
        return entry
    except Exception:  # noqa: BLE001 — checkpoint asla ajanı düşürmez
        return None


def _git_dirty(root: str) -> list[str]:
    """git status --porcelain çıktısı — repo değilse boş liste."""
    try:
        r = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain"],
            capture_output=True, text=True, timeout=_GIT_TIMEOUT)
        if r.returncode != 0:
            return []
        return [ln for ln in r.stdout.splitlines() if ln.strip()]
    except Exception:  # noqa: BLE001
        return []


def shell_pre(run_key: str, cmd: str, fs_root: str) -> None:
    """run_command ÖNCESİ: repo ise dirty-state'i manifest'e düşer.
    shell_post ile eşleşir (aynı run'daki son 'pre' kaydı)."""
    try:
        if not run_key or not fs_root:
            return
        dirty = _git_dirty(fs_root)
        if not dirty and not _is_git_repo(fs_root):
            return
        run_dir = _run_dir(run_key)
        man = _load_manifest(run_dir)
        man.setdefault("shell", []).append({
            "cmd": str(cmd)[:200], "ts": time.time(),
            "pre_dirty": dirty[:200]})
        _save_manifest(run_dir, man)
    except Exception:  # noqa: BLE001
        pass


def shell_post(run_key: str, fs_root: str) -> None:
    """run_command SONRASI: son shell kaydına post_dirty farkını
    ekler — 'komut ne kirletti' listesi."""
    try:
        if not run_key or not fs_root:
            return
        run_dir = _run_dir(run_key)
        man = _load_manifest(run_dir)
        shell = man.get("shell") or []
        if not shell:
            return
        post = _git_dirty(fs_root)
        pre = set(shell[-1].get("pre_dirty") or [])
        shell[-1]["post_dirty"] = [d for d in post
                                   if d not in pre][:200]
        _save_manifest(run_dir, man)
    except Exception:  # noqa: BLE001
        pass


def _is_git_repo(root: str) -> bool:
    try:
        r = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
            capture_output=True, text=True, timeout=_GIT_TIMEOUT)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def list_run(run_key: str) -> dict[str, Any]:
    """Run'ın checkpoint manifest'ini döner (UI restore listesi)."""
    run_dir = _run_dir(run_key)
    man = _load_manifest(run_dir)
    man["run_key"] = str(run_key)
    man["exists"] = run_dir.exists()
    return man


def restore(run_key: str, index: int | None = None) -> dict[str, Any]:
    """Checkpoint'leri geri yükler. index=None → tüm dosya
    snapshot'larını run-öncesi haline döndürür; index verilirse
    yalnız o dosya. Yeni oluşturulmuş dosyalar (is_new) silinir.

    Dönen: {"restored": [...], "deleted": [...], "errors": [...]}."""
    run_dir = _run_dir(run_key)
    man = _load_manifest(run_dir)
    files = man.get("files") or []
    idxs = [index] if index is not None else range(len(files))
    out: dict[str, Any] = {"restored": [], "deleted": [], "errors": []}
    for i in idxs:
        if i < 0 or i >= len(files):
            out["errors"].append(f"geçersiz index: {i}")
            continue
        e = files[i]
        p = Path(e.get("path") or "")
        try:
            if e.get("is_dir"):
                out["errors"].append(f"dizin snapshot'ı yok: {p}")
                continue
            if e.get("is_new") or not e.get("backup"):
                # Run'da oluşturulmuş dosya → sil
                if p.exists() and p.is_file():
                    p.unlink()
                    out["deleted"].append(str(p))
                else:
                    out["errors"].append(
                        f"dosya zaten yok veya yedek yok: {p}")
                continue
            b = Path(e["backup"])
            if not b.exists():
                out["errors"].append(f"yedek dosyası yok: {b}")
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(b, p)
            out["restored"].append(str(p))
        except Exception as ex:  # noqa: BLE001
            out["errors"].append(f"{p}: {ex}")
    return out
