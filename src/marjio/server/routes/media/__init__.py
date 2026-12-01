"""Medya endpoint'leri — ses (STT/TTS), video üretimi, kare çıkarma,
dosya servisi, HTML önizleme. app.py'den ayrıştırıldı."""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from marjio.policy.model import Action, ActionType
from marjio.server.schemas import ImageIn, TranscribeIn, TtsIn, VideoIn  # noqa: F401 — C16: app import'u tetiklemez

router = APIRouter()


def _explicit_user_approval() -> bool:
    """S34/F11 — medya üretimi kullanıcının doğrudan tıkladığı işlemdir.

    Yerel (tokensız) ve admin kapsamında bu kullanıcı eylemi zaten onay
    sayılır; `write` kapsamındaki API istemcisi için ise
    `require_approval_*` ayarları gerçekten uygulanır (sabit `True` değil).
    """
    from marjio.core import tools as _tools
    return _tools.REQUEST_SCOPE.get() in (None, "admin")


@router.get("/api/media/status")
def media_status():
    # Sık çağrılan salt-okur endpoint — journal'a YAZMA (panel her
    # açılışta/refresh'te çağırır; "durum sorgulandı" spam'i journal'ı
    # ve anomali sayaçlarını kirletiyordu).
    return _srv.media.status()


@router.post("/api/media/comfy-start")
def media_comfy_start():
    """ComfyUI'yi (gerekirse) başlatır — görsel üretimi öncesi
    tek tıkla hazırlık."""
    res = _srv.media.comfyui_ensure_started(timeout=120)
    _srv.journal.append("media", "ComfyUI başlatma isteği",
                        data={"ok": res.get("ok"),
                              "status": res.get("status"),
                              "error": res.get("error")})
    if not res.get("ok") and res.get("status") not in (
            "reachable", "already_checked"):
        raise HTTPException(502, res.get("error")
                            or res.get("status") or "Başlatılamadı")
    return res


@router.post("/api/media/comfy-free")
def media_comfy_free():
    """ComfyUI VRAM'ini manuel boşaltır (model unload + cache free)."""
    res = _srv.media.comfyui_free()
    _srv.journal.append("media", "ComfyUI VRAM boşaltma",
                        data={"ok": res.get("ok"),
                              "error": res.get("error")})
    if not res.get("ok"):
        raise HTTPException(502, res.get("error", "ComfyUI'ye ulaşılamadı"))
    return res


@router.post("/api/media/transcribe")
def media_transcribe(body: TranscribeIn):
    """Ses dosyasını metne çevirir (faster-whisper, media-venv)."""
    p = Path(body.path)
    if not p.exists():
        raise HTTPException(404, f"Ses dosyası bulunamadı: {body.path}")
    result = _srv.media.transcribe(
        str(p), language=body.language or _srv._stt_lang(),
        **({"model": body.model} if body.model else {}))
    _srv.journal.append("media", f"Transkripsiyon: {p.name}",
                        data={"path": str(p), "ok": result.get("ok"),
                              "language": result.get("language")})
    if not result.get("ok"):
        raise HTTPException(500,
                            result.get("error", "Transkripsiyon başarısız"))
    return result


@router.post("/api/media/upload_image")
async def media_upload_image(file: UploadFile):
    """Görsel yükler; dönen path /api/chat image_path olarak kullanılır."""
    suffix = Path(file.filename or "gorsel.png").suffix.lower()
    if suffix not in (".png", ".jpg", ".jpeg", ".webp", ".gif"):
        raise HTTPException(400, "Desteklenen biçimler: png/jpg/webp/gif")
    cl = int(file.headers.get("content-length") or 0)
    if cl and cl > 20 * 1024 * 1024:
        raise HTTPException(400, "Görsel 20 MB sınırını aşıyor")
    out_dir = Path(r"E:\JarvisCoreModels\uploads")
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"img_{int(time.time()*1000)}{suffix}"
    data = await file.read()
    if len(data) > 20 * 1024 * 1024:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "Görsel 20 MB sınırını aşıyor")
    dest.write_bytes(data)
    _srv.journal.append("media", f"Görsel yüklendi: {file.filename}",
                        data={"path": str(dest), "bytes": len(data)})
    return {"ok": True, "path": str(dest)}


def _ffmpeg_exe() -> str | None:
    """ffmpeg binary'sini çözer — PATH, sonra imageio_ffmpeg paketinin
    kendi binary'si (medya venv'i)."""
    import shutil
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    import glob
    hits = glob.glob(
        r"E:\JarvisCoreModels\runtime\*\Lib\site-packages"
        r"\imageio_ffmpeg\binaries\ffmpeg*.exe")
    return hits[0] if hits else None


def _probe_duration(ff: str, src: Path) -> float | None:
    """ffmpeg -i stderr'inden Duration alanını saniyeye çevirir."""
    import subprocess as _sp
    try:
        r = _sp.run([ff, "-i", str(src)], capture_output=True, text=True,
                    timeout=30)
        m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 \
                + float(m.group(3))
    except Exception:
        pass
    return None


class VideoFramesIn(BaseModel):
    path: str
    count: int = 4


def _extract_video_frames(src: Path, count: int = 4) -> list[Path]:
    """Video'dan eşit aralıklı kareler çıkarır (ffmpeg). Boş liste = hata."""
    ff = _ffmpeg_exe()
    if not ff:
        return []
    dur = _probe_duration(ff, src)
    fps = (count / dur) if dur and dur > 0 else 0.5
    fps = max(0.01, min(2.0, fps))
    tag = hashlib.sha1(str(src).encode()).hexdigest()[:10]
    out_dir = _srv.DATA / "video_frames" / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("f*.jpg"):
        old.unlink(missing_ok=True)
    import subprocess as _sp
    cmd = [ff, "-y", "-i", str(src), "-vf",
           f"fps={fps:.4f},scale=768:-2", "-frames:v", str(count),
           str(out_dir / "f%02d.jpg")]
    try:
        _sp.run(cmd, capture_output=True, timeout=180)
    except _sp.TimeoutExpired:
        return []
    frames = sorted(out_dir.glob("f*.jpg"))
    if not frames:
        return []
    _srv.journal.append("media",
                        f"Video kareleri: {src.name} → {len(frames)}",
                        data={"path": str(src), "frames": len(frames)})
    return frames


_VIDEO_EXTS = (".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".wmv")
_VIDEO_INTENT_KEYS = ("analiz", "incele", "izle", "çözümle", "cozümle",
                      "özetle", "ozetle", "ne anlat", "neyi göster",
                      "video", "kare")


def _video_intent_path(message: str) -> Path | None:
    """'X.mp4 analiz et' gibi mesajlardan var olan video yolunu bulur."""
    low = message.lower()
    if not any(k in low for k in _VIDEO_INTENT_KEYS):
        return None
    pats = [r'"([^"]+\.(?:' + "|".join(e[1:] for e in _VIDEO_EXTS) + r'))"',
            r"'([^']+\.(?:" + "|".join(e[1:] for e in _VIDEO_EXTS) + r"))'",
            r"([A-Za-z]:[\\/][^\s\"']+\.(?:"
            + "|".join(e[1:] for e in _VIDEO_EXTS) + r"))"]
    for pat in pats:
        for m in re.finditer(pat, message, re.IGNORECASE):
            p = Path(m.group(1).rstrip(".,;:)"))
            if p.is_file():
                return p
    return None


@router.post("/api/media/video_frames")
def media_video_frames(body: VideoFramesIn):
    """Video dosyasından eşit aralıklı kareler çıkarır — kareler
    /api/chat image_paths olarak vision modeline gönderilebilir."""
    src = Path(body.path)
    action = Action(type=ActionType.READ_LOCAL,
                    path=str(src.expanduser().resolve()), approved=True)
    d = _srv.engine.evaluate(action)
    if not d.allowed:
        raise HTTPException(403, d.reason)
    if not src.exists() or not src.is_file():
        raise HTTPException(404, f"Video bulunamadı: {body.path}")
    if src.suffix.lower() not in (".mp4", ".mkv", ".avi", ".mov",
                                  ".webm", ".m4v", ".wmv"):
        raise HTTPException(400, "Desteklenmeyen video biçimi")
    ff = _ffmpeg_exe()
    if not ff:
        raise HTTPException(503, "ffmpeg bulunamadı")
    count = max(1, min(8, int(body.count or 4)))
    frames = _extract_video_frames(src, count)
    if not frames:
        raise HTTPException(500, "Kare üretilemedi")
    dur = _probe_duration(ff, src)
    return {"ok": True, "frames": [str(f) for f in frames],
            "duration_s": dur}


_AUDIO_UPLOAD_EXTS = (".wav", ".mp3", ".m4a", ".ogg", ".oga", ".webm",
                      ".flac", ".opus", ".aac", ".wma")
_AUDIO_UPLOAD_MAX = 300 * 1024 * 1024   # whisper girdisi ~birkaç saatlik ses


@router.post("/api/media/transcribe_upload")
async def media_transcribe_upload(file: UploadFile, language: str | None = None,
                                  model: str | None = None):
    """Yüklenen ses dosyasını (webm/wav/mp3) metne çevirir."""
    suffix = Path(file.filename or "kayit.webm").suffix.lower() or ".webm"
    if suffix not in _AUDIO_UPLOAD_EXTS:
        raise HTTPException(400, "Desteklenen ses biçimleri: "
                                 + ", ".join(_AUDIO_UPLOAD_EXTS))
    out_dir = Path(r"E:\JarvisCoreModels\audio\uploads")
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"up_{int(time.time()*1000)}{suffix}"
    data = await file.read()
    if len(data) > _AUDIO_UPLOAD_MAX:
        raise HTTPException(400, "Ses dosyası 300 MB sınırını aşıyor")
    dest.write_bytes(data)
    res = _srv.media.transcribe(
        str(dest), language=language or _srv._stt_lang(),
        **({"model": model} if model else {}))
    _srv.journal.append("media", f"STT yükleme: {file.filename}",
                        data={"ok": res.get("ok"),
                              "bytes": dest.stat().st_size})
    try:
        dest.unlink(missing_ok=True)
    except OSError:
        pass
    if not res.get("ok"):
        raise HTTPException(500,
                            res.get("error", "Transkripsiyon başarısız"))
    return res


@router.post("/api/media/tts")
def media_tts(body: TtsIn):
    """Metni Türkçe sesle WAV dosyasına sentezler (Piper)."""
    action = Action(type=ActionType.RUN_COMMAND,
                    command=f"tts:{len(body.text)} karakter",
                    detail="Ses sentezi", approved=_explicit_user_approval())
    decision = _srv.engine.evaluate(action)
    if not decision.allowed:
        _srv._journal_decision(action, decision)
        raise HTTPException(403, decision.reason)
    out = body.out_path or str(
        Path(r"E:\JarvisCoreModels\out") / f"tts_{int(time.time())}.wav")
    result = _srv.media.synthesize(body.text, out_path=out,
                                   voice=body.voice or _srv._tts_voice())
    _srv.journal.append("media", f"Ses sentezi: {len(body.text)} karakter",
                        data={"out": out, "ok": result.get("ok")})
    if not result.get("ok"):
        raise HTTPException(500, result.get("error", "Sentez başarısız"))
    return result


@router.post("/api/media/video")
def media_video(body: VideoIn):
    """Metinden video üretimini arka planda başlatır (Wan2.2 TI2V-5B).
    Prompt eki `media.video_prompt_suffix` ayarından MediaService
    içinde eklenir (sohbet yolları dahil tüm çağıranlar yararlanır)."""
    action = Action(type=ActionType.RUN_COMMAND,
                    command=f"video:{body.prompt[:80]}",
                    detail="Video üretimi", approved=_explicit_user_approval())
    decision = _srv.engine.evaluate(action)
    if not decision.allowed:
        _srv._journal_decision(action, decision)
        raise HTTPException(403, decision.reason)
    gate = _srv._gpu_busy_reply(force=bool(getattr(body, "force", False)))
    if gate:
        raise HTTPException(409, gate["reply"])
    result = _srv.media.generate_video(
        body.prompt, out_path=body.out_path, frames=body.frames,
        steps=body.steps, height=body.height, width=body.width,
        guidance=body.guidance, image=body.image, series=body.series)
    if not result.get("ok"):
        raise HTTPException(409,
                            result.get("error", "Video başlatılamadı"))
    _srv.journal.append("media",
                        f"Video üretimi başlatıldı: {body.prompt[:80]}",
                        data={"job_id": result.get("job_id"),
                              "frames": body.frames})
    return result


@router.post("/api/media/image")
def media_image(body: ImageIn):
    """Metinden görsel üretimini arka planda başlatır (ComfyUI +
    Z-Image-Turbo). `count` 1-8 arası seri varyasyon üretir —
    her varyasyonda seed farklılaşır."""
    count = max(1, min(8, int(getattr(body, "count", 1) or 1)))
    action = Action(type=ActionType.RUN_COMMAND,
                    command=f"image:{body.prompt[:80]}",
                    detail="Görsel üretimi", approved=_explicit_user_approval())
    decision = _srv.engine.evaluate(action)
    if not decision.allowed:
        _srv._journal_decision(action, decision)
        raise HTTPException(403, decision.reason)
    gate = _srv._gpu_busy_reply(force=bool(getattr(body, "force", False)))
    if gate:
        raise HTTPException(409, gate["reply"])
    jobs_out = []
    last_err = None
    retried = False
    for i in range(count):
        kw = {}
        if body.seed is not None:
            kw["seed"] = int(body.seed) + i * 1000
        elif count > 1:
            import random as _rnd
            kw["seed"] = _rnd.randint(1, 2**31 - 1) + i
        result = _srv.media.generate_image(
            body.prompt, out_path=body.out_path, width=body.width,
            height=body.height, steps=body.steps,
            series=body.series, ref=body.ref, denoise=body.denoise,
            **kw)
        # VRAM hatası → ComfyUI cache'ini boşaltıp bir kez retry
        # (VRAM'i llama modeli tutuyorsa retry da başarısız olur —
        # hata yine dürüstçe döner)
        if not result.get("ok") and "VRAM" in str(
                result.get("error") or "") and not retried:
            retried = True
            try:
                _srv.media.comfyui_free()
            except Exception:  # noqa: BLE001
                pass
            result = _srv.media.generate_image(
                body.prompt, out_path=body.out_path, width=body.width,
                height=body.height, steps=body.steps,
                series=body.series, ref=body.ref, denoise=body.denoise,
                **kw)
        if result.get("ok"):
            jobs_out.append({"job_id": result.get("job_id"),
                             "status": "running",
                             "seed": kw.get("seed")})
        else:
            last_err = result.get("error", "Görsel başlatılamadı")
            break
    if not jobs_out:
        raise HTTPException(409, last_err or "Görsel başlatılamadı")
    _srv.journal.append("media",
                        f"Görsel üretimi başlatıldı: {body.prompt[:80]}"
                        + (f" ×{count}" if count > 1 else ""),
                        data={"job_ids": [j["job_id"] for j in jobs_out],
                              "kind": "image", "count": count})
    return {"ok": True, "jobs": jobs_out, "count": len(jobs_out)}


@router.get("/api/media/video/{job_id}")
def media_video_status(job_id: str):
    job = _srv.media.job_status(job_id)
    if not job:
        raise HTTPException(404, "İş bulunamadı")
    return job


@router.get("/api/media/jobs")
def media_jobs():
    return _srv.media.video_status()


@router.post("/api/media/jobs/{jid}/cancel")
def media_job_cancel(jid: str):
    return _srv.media.cancel_video(jid)


@router.post("/api/media/prune")
def media_prune(days: int | None = None):
    """Eski medya çıktılarını `_arsiv/` altına taşır (silmez).
    Gece vardiyasının manuel tetikleyicisi."""
    from marjio.core import media_janitor as mj  # noqa: PLC0415
    d = int(days or _srv.settings.get("media", "prune_days", 30))
    res = mj.prune(d)
    _srv.journal.append("media", "Medya arşivleme",
                        data=res)
    return {"ok": True, **res}


@router.get("/api/media/history")
def media_history(limit: int = 20):
    """Üretim hafızası — son işler + parametreleri (öneri/bkz için)."""
    from marjio.core import media_janitor as mj  # noqa: PLC0415
    return {"items": mj.recent(min(max(limit, 1), 100))}


_OUT_CACHE: dict = {"t": 0.0, "items": []}
_OUT_TTL = 15.0      # sn — rglob taraması pahalı, panel sık açılır
_OUT_KEEP = 200


@router.get("/api/media/outputs")
def media_outputs(limit: int = 30):
    """Üretilen medya dosyalarını listeler (galeri/önizleme için).

    Üç çıktı kökünü tarar (uploads hariç — o girdi sayılır);
    sonuç 15sn önbelleklenir. Video dosyalarında `<ad>.thumb.jpg`
    varsa `thumb` alanı döner."""
    from marjio.core import media_janitor as mj  # noqa: PLC0415
    now = time.time()
    if now - _OUT_CACHE["t"] < _OUT_TTL and _OUT_CACHE["items"]:
        items = _OUT_CACHE["items"]
        return {"items": items[:limit],
                "stats": _OUT_CACHE.get("stats") or {}}
    items = []
    for root in mj.OUT_ROOTS:
        if not root.exists():
            continue
        try:
            files = [f for f in mj._iter_files(root)
                     if mj.ARCHIVE_DIRNAME not in f.parts]
        except OSError:
            continue
        for f in files:
            try:
                st = f.stat()
            except OSError:
                continue
            items.append({"path": str(f), "name": f.name,
                          "size": st.st_size, "mtime": st.st_mtime,
                          "kind": f.suffix.lstrip(".").lower()})
    items.sort(key=lambda p: -p["mtime"])
    for it in items:
        if it["kind"] in ("mp4", "webm", "mov", "mkv", "avi", "m4v"):
            tp = Path(it["path"]).with_name(
                Path(it["path"]).stem + ".thumb.jpg")
            if tp.is_file():
                it["thumb"] = str(tp)
    stats = {"files": len(items),
             "bytes": sum(i["size"] for i in items)}
    _OUT_CACHE["t"] = now
    _OUT_CACHE["items"] = items[:_OUT_KEEP]
    _OUT_CACHE["stats"] = stats
    return {"items": _OUT_CACHE["items"][:limit], "stats": stats}


_MEDIA_SERVE_ROOTS = [Path(r"E:\JarvisCoreModels\out"),
                      Path(r"E:\JarvisCoreModels\audio\out"),
                      Path(r"E:\JarvisCoreModels\video\out"),
                      Path(r"E:\JarvisCoreModels\uploads")]


@router.get("/api/media/file")
def media_file(path: str):
    """Üretilen medya dosyalarını servis eder (yalnızca medya çıktı kökleri)."""
    p = Path(path).resolve()
    if not any(p.is_relative_to(r.resolve())
               for r in _MEDIA_SERVE_ROOTS):
        raise HTTPException(403,
                            "Yalnızca medya çıktı dizinleri servis edilir")
    if not p.exists() or not p.is_file():
        raise HTTPException(404, "Dosya bulunamadı")
    return FileResponse(p)


@router.get("/api/preview")
def preview_file(path: str):
    """HTML önizleme — agent'ın yazdığı sayfayı iframe'de gösterir.

    Yalnızca .html/.htm dosyaları; READ_LOCAL politika kapısından geçer.
    v2.4.0: göreli asset yolları (css/js/img) kırılmasın diye HTML'e
    <base> enjekte edilir — asset'ler /api/previewfs üzerinden aynı
    politika kapısından servis edilir.
    """
    p = Path(path).resolve()
    if p.suffix.lower() not in (".html", ".htm"):
        raise HTTPException(400, "Yalnızca .html/.htm önizlenebilir")
    action = Action(type=ActionType.READ_LOCAL, path=str(p))
    d = _srv.engine.evaluate(action)
    if not d.allowed:
        _srv._journal_decision(action, d)
        raise HTTPException(403, d.reason)
    if not p.exists() or not p.is_file():
        raise HTTPException(404, "Dosya bulunamadı")
    try:
        html = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return FileResponse(p)
    if "<base" in html.lower():
        return HTMLResponse(html)
    # Dizin hex kodlanır — path param'da '/' ve ':' gibi karakterler
    # route'u bozmasın (tek segment, decode güvenli).
    base = ("/api/previewfs/"
            + str(p.parent).encode("utf-8").hex() + "/")
    tag = f'<base href="{base}">'
    if re.search(r"<head[^>]*>", html, re.I):
        html = re.sub(r"(<head[^>]*>)", r"\1" + tag, html,
                      count=1, flags=re.I)
    else:
        html = tag + html
    return HTMLResponse(html)


@router.get("/api/previewfs/{dir_enc}/{asset_path:path}")
def preview_fs(dir_enc: str, asset_path: str):
    """Önizleme HTML'inin göreli asset'leri — /api/preview'in
    <base>'i buraya işaret eder. Yol traversal korumalı + aynı
    READ_LOCAL politika kapısı."""
    # dir_enc: <base> üretirken hex kodlanan mutlak dizin.
    try:
        d = Path(bytes.fromhex(dir_enc).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "Geçersiz dizin")
    target = (d / asset_path).resolve()
    try:
        target.relative_to(d.resolve())
    except ValueError:
        raise HTTPException(403, "Dizin dışına çıkılamaz")
    if not target.exists() or not target.is_file():
        raise HTTPException(404, "Dosya bulunamadı")
    action = Action(type=ActionType.READ_LOCAL, path=str(target))
    dec = _srv.engine.evaluate(action)
    if not dec.allowed:
        _srv._journal_decision(action, dec)
        raise HTTPException(403, dec.reason)
    return FileResponse(target)

# --- Medya serileri (karakter sürekliliği) ---------------------------------

class SeriesIn(BaseModel):
    name: str
    character: str = ""        # prompt parçası — EN önerilir
    ref_image: str = ""        # ilk kare / img2img referansı
    image_seed: int | None = None
    image_denoise: float | None = None  # img2img gücü (varsayılan 0.72)


@router.get("/api/series")
def series_list():
    from marjio.core import series as _sr  # noqa: PLC0415
    return {"series": _sr.list_series()}


@router.post("/api/series")
def series_create(body: SeriesIn):
    from marjio.core import series as _sr  # noqa: PLC0415
    try:
        rec = _sr.create(body.name, body.character,
                         ref_image=body.ref_image,
                         image_seed=body.image_seed,
                         image_denoise=body.image_denoise)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _srv.journal.append("media",
                        f"Medya serisi kaydedildi: {rec['name']}",
                        data={"series_id": rec["id"]})
    return {"ok": True, "series": rec}


@router.delete("/api/series/{sid}")
def series_delete(sid: str):
    from marjio.core import series as _sr  # noqa: PLC0415
    if not _sr.delete(sid):
        raise HTTPException(404, "seri bulunamadı")
    _srv.journal.append("media", f"Medya serisi silindi: {sid}")
    return {"ok": True}


from marjio.server import app as _srv  # noqa: E402 — C16: tembel import (import-sırası güvenliği)
