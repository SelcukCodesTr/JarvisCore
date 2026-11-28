"""Sürüm notları ve güncelleme kontrolü endpoint'leri (Q2 / Q8).

Tamamen yerel: ağ isteği yapılmaz; "son sürüm" önce ``data/latest_version``
dosyasından, yoksa kısa süreli ``git tag`` çağrısından okunur.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from marjio import __version__ as APP_VERSION
from marjio.core.migrations import Migrator

router = APIRouter()

ROOT = Path(__file__).resolve().parents[5]
DATA = ROOT / "data"
DOCS_DIR = ROOT / "docs" / "releases"
LATEST_VERSION_NAME = "latest_version"
SEEN_RELEASE_NAME = "seen_release"
CHANGELOG = "/api/releases/v2.0"
_VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_GIT_TIMEOUT = 2  # sn — uzun süren süreç asla başlatılmaz


def _data_dir() -> Path:
    """Veri dizini — testler modül DATA'sını, uygulama _srv.DATA'yı yamayabilir."""
    data = DATA if DATA != ROOT / "data" else getattr(_srv, "DATA", DATA)
    path = Path(data)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _verify_version(version: str) -> str:
    """Dosya adı olarak güvenli sürüm etiketi (path traversal engelli)."""
    value = str(version).strip()
    if not value or len(value) > 40 or not _VERSION_RE.fullmatch(value) \
            or ".." in value:
        raise HTTPException(400, "Geçersiz sürüm etiketi")
    return value


def _meta(text: str, fallback: str) -> tuple[str, str]:
    """Markdown başlığından başlık/tarih çıkar (hafif ayrıştırıcı)."""
    title = fallback
    date = ""
    for line in text.splitlines()[:20]:
        stripped = line.strip()
        if title == fallback and stripped.startswith("# "):
            title = stripped[2:].strip().lstrip("#").strip()
        found = re.search(r"\d{4}-\d{2}-\d{2}", stripped)
        if found and not date:
            date = found.group(0)
    return title, date


def _version_tuple(value: str) -> tuple[int, int, int]:
    parts = [int(n) for n in re.findall(r"\d+", str(value))][:3]
    return tuple((parts + [0, 0, 0])[:3])  # type: ignore[return-value]


def _git_latest() -> str | None:
    """Yerel git tag'lerinden en yeni sürüm etiketi (network yok)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.run(
            ["git", "tag", "--sort=-v:refname"],
            cwd=str(ROOT), capture_output=True, text=True,
            timeout=_GIT_TIMEOUT, creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return None     # git yok / timeout — sessizce yerel sürüme düş
    for line in (proc.stdout or "").splitlines():
        tag = line.strip()
        if tag and re.search(r"\d", tag):
            return tag
    return None


def _latest_version() -> str:
    """Öncelik: data/latest_version → git tag → çalışan uygulama sürümü."""
    try:
        value = (_data_dir() / LATEST_VERSION_NAME).read_text(
            encoding="utf-8").strip().splitlines()[0].strip()
        if value and len(value) <= 40:
            return value
    except (OSError, IndexError):
        pass
    try:
        return _git_latest() or APP_VERSION
    except Exception:
        return APP_VERSION


@router.get("/api/releases")
def list_releases() -> list[dict]:
    """docs/releases/*.md — sürüm notlarının listesi (tarih sıralı)."""
    items: list[dict] = []
    try:
        files = sorted(DOCS_DIR.glob("*.md"), reverse=True)
    except OSError:
        files = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        version = path.stem
        title, date = _meta(text, version)
        items.append({"version": version, "title": title, "date": date,
                      "path": f"/api/releases/{version}"})
    return items


@router.get("/api/releases/seen")
def release_seen() -> dict:
    """S4 — 'görüldü' bayrağını sunucudan oku (cihaz bağımsız).

    Dinamik ``{version}`` rotasından ÖNCE kayıtlı olmalı.
    """
    value = ""
    try:
        value = (_data_dir() / SEEN_RELEASE_NAME).read_text(
            encoding="utf-8").strip().splitlines()[0].strip()
    except (OSError, IndexError):
        pass
    return {"seen": bool(value), "version": value}


@router.get("/api/releases/{version}")
def get_release(version: str):
    """Tek sürüm notunu markdown olarak döner; yol traversal engelli."""
    value = _verify_version(version)
    path = DOCS_DIR / f"{value}.md"
    try:
        path.resolve().relative_to(DOCS_DIR.resolve())
    except ValueError:
        raise HTTPException(404, "Sürüm notu yok")
    if not path.is_file():
        raise HTTPException(404, "Sürüm notu yok")
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        raise HTTPException(404, "Sürüm notu yok")
    return PlainTextResponse(text, media_type="text/markdown")


@router.get("/api/update/check")
def update_check() -> dict:
    """Yerel güncelleme kontrolü — ağ erişimi yok, süreçler kısa ömürlü."""
    latest = _latest_version()
    compat = Migrator(_data_dir()).check_compatible()
    return {
        "version": APP_VERSION,
        "latest": latest,
        "update_available": _version_tuple(latest) > _version_tuple(APP_VERSION),
        "changelog": CHANGELOG,
        "schema_ok": bool(compat["ok"]),
        "schema": compat,
    }


class SeenIn(BaseModel):
    version: str


@router.post("/api/releases/seen")
def mark_release_seen(body: SeenIn) -> dict:
    """İlk açılış kartı için 'görüldü' bayrağını yazar (Q2)."""
    value = _verify_version(body.version)
    try:
        _write_seen(_data_dir() / SEEN_RELEASE_NAME, value)
    except OSError as exc:
        raise HTTPException(500, f"Bayrak yazılamadı: {exc}") from exc
    return {"ok": True, "version": value}


def _write_seen(path: Path, value: str) -> None:
    """Küçük, atomik bayrak yazımı."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(value + "\n", encoding="utf-8")
    tmp.replace(path)

from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
