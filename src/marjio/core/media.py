"""Medya servisi — ses (STT/TTS) ve video üretimi.

Ağır bağımlılıklar (faster-whisper, piper, torch, diffusers) ayrı bir
sanal ortamda yaşar: E:\\JarvisCoreModels\\runtime\\media-venv.
Bu servis o ortamdaki `tools/media/media_cli.py` betiğini alt süreç
olarak çalıştırır; sonuçlar JSON olarak döner. Model dosyaları ve
çıktılar E:\\JarvisCoreModels altında toplanır.

Video üretimi uzun sürdüğü için arka plan işçisiyle yürütülür;
`/api/media/jobs/{id}` ile durum izlenir.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from marjio.core.models import LlamaCppServer

ROOT = Path(__file__).resolve().parents[3]
MEDIA_CLI = ROOT / "tools" / "media" / "media_cli.py"
# Varsayılan kök — paths.media_root ayarı kayıtlıysa app.py başlangıçta
# bu üç ismi (MEDIA_ROOT/OUT_DIR/DEFAULT_PYTHON) yeni köke eşitler;
# metotlar modül sabitini çağrı anında okuduğu için yeniden başlatma
# yeterlidir. media_cli alt süreci MARJIO_MEDIA_ROOT env'iyle aynı
# kökü görür.
MEDIA_ROOT = Path(r"E:\JarvisCoreModels")
DEFAULT_PYTHON = MEDIA_ROOT / "runtime" / "media-venv" / "Scripts" / "python.exe"
OUT_DIR = MEDIA_ROOT / "out"


def _hidden_si():
    """Windows'ta  penceresini gizleyen STARTUPINFO —
    creationflags bazı ebeveyn/yol kombinasyonlarında yetmeyebiliyor."""
    if sys.platform != "win32":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    return si


def _default_python() -> str:
    """media-venv python'u — pythonw.exe varsa onu tercih et.

    pythonw GUI-alt sistemli çalışır: hiçbir flag'e ihtiyaç duymadan
    konsol penceresi AÇAMAZ. creationflags/STARTUPINFO bazı ebeveyn
    kombinasyonlarında (konsol sahibi süreç → detached çocuk) yine de
    pencere gösterme riski taşıdığından son çare olarak pythonw."""
    p = Path(DEFAULT_PYTHON)
    w = p.with_name(p.stem + "w" + p.suffix)   # pythonw.exe
    return str(w if w.exists() else p)


class MediaService:
    """Ses/video işlemlerini media-venv alt süreci üzerinden yürütür."""

    def __init__(self, python: str | Path | None = None,
                 cli: str | Path | None = None,
                 timeout: int = 900) -> None:
        self.python = str(python or _default_python())
        self.cli = str(cli or MEDIA_CLI)
        self.timeout = timeout
        # Ayarlardan gelen varsayılanlar (app.py _apply_settings doldurur)
        self.defaults: dict[str, Any] = {}
        self.vram_min_mb: int = 9 * 1024
        self.image_vram_min_mb: int = 6 * 1024
        self.ram_min_mb: int = 12 * 1024
        # ComfyUI servis ayarları (app.py _apply_settings doldurur)
        self.comfyui_autostart: bool = True
        self.comfyui_url: str = "http://127.0.0.1:8188"
        self.comfyui_port: int = 8188
        self.comfyui_extra_args: str = ""
        self.comfyui_probe_timeout: float = 1.0
        self._comfy_lock = threading.Lock()
        self._comfy_checked = False
        self._jobs: dict[str, dict[str, Any]] = {}
        self._jobs_lock = threading.Lock()
        self._procs: dict[str, subprocess.Popen] = {}
        # İş bitince çağrılır (job dict) — app.py bildirim bağlar
        self.on_job_done = None

    # -- altyapı ---------------------------------------------------------

    def available(self) -> bool:
        return Path(self.python).exists() and Path(self.cli).exists()

    # -- ComfyUI kalıcı servis --------------------------------------------

    def comfyui_configure(self, *, autostart: bool | None = None,
                          url: str | None = None,
                          port: int | None = None,
                          extra_args: str | None = None) -> dict[str, Any]:
        """Ayarlardan gelen ComfyUI yapılandırmasını uygular.

        Yapılandırma değiştiğinde tek-seferlik başlatma kilidi sıfırlanır;
        böylece yeni adres/port ile yeniden yoklama yapılabilir.
        """
        if autostart is not None:
            self.comfyui_autostart = bool(autostart)
        if url:
            cleaned = str(url).strip().rstrip("/")
            if cleaned:
                self.comfyui_url = cleaned
        if port is not None:
            try:
                self.comfyui_port = int(port)
            except (TypeError, ValueError):
                pass
        if extra_args is not None:
            self.comfyui_extra_args = str(extra_args).strip()
        with self._comfy_lock:
            self._comfy_checked = False
        return {"url": self.comfyui_url, "port": self.comfyui_port,
                "autostart": self.comfyui_autostart,
                "extra_args": self.comfyui_extra_args}

    def comfyui_status(self) -> dict[str, Any]:
        """ComfyUI sunucusunu yoklar — asla alt süreç başlatmaz.

        Kısa zaman aşımlı GET /system_stats; erişilemezse reachable=False.
        """
        url = self.comfyui_url.rstrip("/")
        reachable = False
        try:
            import urllib.request
            with urllib.request.urlopen(
                    url + "/system_stats",
                    timeout=self.comfyui_probe_timeout) as resp:
                code = getattr(resp, "status", 200) or 200
                reachable = 200 <= int(code) < 400
        except Exception:
            reachable = False
        return {"reachable": reachable, "url": url,
                "autostart": self.comfyui_autostart,
                "port": self.comfyui_port,
                "extra_args": self.comfyui_extra_args}

    def comfyui_free(self) -> dict[str, Any]:
        """ComfyUI'deki yüklü modelleri + önbelleği boşaltır (POST /free).

        Üretim sonrası VRAM'i serbest bırakmanın manuel yolu — paneldeki
        'VRAM boşalt' butonu bunu çağırır. Sunucu kapalıysa hata döner,
        asla başlatmaz."""
        url = self.comfyui_url.rstrip("/")
        try:
            import json as _json
            import urllib.request
            req = urllib.request.Request(
                url + "/free", method="POST",
                data=_json.dumps({"unload_models": True,
                                  "free_memory": True}).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                code = getattr(resp, "status", 200) or 200
            if not (200 <= int(code) < 400):
                return {"ok": False,
                        "error": f"ComfyUI /free → HTTP {code}"}
            return {"ok": True, "url": url}
        except Exception as e:
            return {"ok": False, "error": str(e)[:200], "url": url}

    def _comfy_env(self) -> dict[str, str]:
        """media_cli alt sürecine ComfyUI yapılandırmasını ortamdan verir."""
        env = os.environ.copy()
        env.update({
            "MARJIO_MEDIA_ROOT": str(MEDIA_ROOT),
            "COMFY_URL": self.comfyui_url,
            "COMFY_PORT": str(self.comfyui_port),
            "COMFY_EXTRA_ARGS": self.comfyui_extra_args,
            "COMFY_AUTOSTART": "1" if self.comfyui_autostart else "0",
            "COMFY_PROBE_TIMEOUT": str(self.comfyui_probe_timeout),
        })
        return env

    def comfyui_ensure_started(self, *, timeout: int = 180) -> dict[str, Any]:
        """ComfyUI ayaktaysa dokunmaz; yoksa media_cli ile başlatır.

        Süreç başına bir kez çalışır (ayar değişince kilit sıfırlanır).
        Hata yutulur: görsel üretimi her koşuda denenebilir.
        """
        with self._comfy_lock:
            if self._comfy_checked:
                return {"ok": True, "status": "already_checked",
                        "url": self.comfyui_url,
                        "autostart": self.comfyui_autostart}
            self._comfy_checked = True
        try:
            st = self.comfyui_status()
            if st["reachable"]:
                return {"ok": True, "status": "reachable", **st}
            if not self.comfyui_autostart:
                return {"ok": True, "status": "autostart_disabled", **st}
            res = self._run(["comfy-start"], timeout=timeout)
            return {"ok": bool(res.get("ok")),
                    "status": "started" if res.get("ok") else "failed",
                    "error": res.get("error"), **st}
        except Exception as e:  # noqa: BLE001 — servis hatası üretimi engellemez
            return {"ok": False, "status": "error", "error": str(e),
                    "url": self.comfyui_url,
                    "autostart": self.comfyui_autostart}

    def _run(self, args: list[str], timeout: int | None = None) -> dict[str, Any]:
        """media_cli.py'yi çalıştırır; __JC_RESULT__ JSON satırını ayrıştırır."""
        if not self.available():
            return {"ok": False,
                    "error": "Medya çalışma ortamı yok "
                             f"({self.python}). media-venv kurulmalı."}
        try:
            proc = subprocess.run(
                [self.python, self.cli, *args],
                capture_output=True, text=True, timeout=timeout or self.timeout,
                encoding="utf-8", errors="replace",
                env=self._comfy_env(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                startupinfo=_hidden_si())
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": "İşlem zaman aşımına uğradı."}
        except OSError as e:
            return {"ok": False, "error": str(e)}
        for line in reversed(proc.stdout.splitlines()):
            if line.startswith("__JC_RESULT__"):
                try:
                    return json.loads(line[len("__JC_RESULT__"):])
                except json.JSONDecodeError:
                    break
        return {"ok": False,
                "error": f"Çıktı ayrıştırılamadı (kod {proc.returncode}): "
                         f"{(proc.stderr or proc.stdout)[-400:]}"}

    # -- ses --------------------------------------------------------------

    # Wan2.2 indirme-tamamlık kontrolü iki özyinelemeli glob yapar —
    # model dizini on binlerce dosya içerebilir ve status() her
    # /api/status + /api/capabilities çağrısında çalışır. Sonuç
    # yalnızca indirme bitince değişir → 5 dk cache yeterli.
    _WAN_READY_TTL = 300.0
    _wan_ready_cache: dict[str, Any] = {"t": 0.0, "v": False}

    @classmethod
    def _wan_ready(cls, wan: Path) -> bool:
        ent = cls._wan_ready_cache
        if time.time() - ent["t"] < cls._WAN_READY_TTL:
            return bool(ent["v"])
        ok = ((wan / "model_index.json").exists()
              and not any(wan.rglob("*.aria2"))
              and not any(wan.rglob("*.incomplete")))
        ent["t"], ent["v"] = time.time(), ok
        return ok

    def status(self) -> dict[str, Any]:
        """Hafif durum — alt süreç başlatmadan dosya varlığını yoklar."""
        comfy = self.comfyui_status()  # salt yoklama, Popen yok
        media_root = MEDIA_ROOT
        whisper_dir = media_root / "audio" / "whisper"
        whisper = whisper_dir / "large-v3-turbo" / "model.bin"
        # Kurulu whisper varyantları (düşük gecikme için küçük model seçimi)
        stt_models = sorted(
            d.name for d in whisper_dir.iterdir()
            if d.is_dir() and (d / "model.bin").exists()) \
            if whisper_dir.exists() else []
        piper_dir = media_root / "audio" / "piper"
        piper = piper_dir / "tr_TR-dfki-medium.onnx"
        # Kurulu sesler — settings'teki tts_voice seçici bunları listeler
        piper_voices = sorted(
            v.stem for v in piper_dir.glob("*.onnx")) \
            if piper_dir.exists() else []
        wan = media_root / "video" / "Wan2.2-TI2V-5B-Diffusers"
        wan_ready = self._wan_ready(wan)
        return {
            "available": self.available(),
            "python": self.python,
            "stt": {"ready": whisper.exists(),
                    "model": "faster-whisper-large-v3-turbo",
                    "models": stt_models,
                    "path": str(whisper.parent)},
            "tts": {"ready": piper.exists() or bool(piper_voices),
                    "engine": "piper", "voice": "tr_TR-dfki-medium",
                    "voices": piper_voices,
                    "path": str(piper)},
            "video": {"ready": wan_ready,
                      "model": "Wan2.2-TI2V-5B-Diffusers",
                      "path": str(wan)},
            "image": {"ready": self._image_ready(),
                      "model": "Z-Image-Turbo (ComfyUI)",
                      "engine": "comfyui",
                      **{k: comfy[k]
                         for k in ("reachable", "url", "autostart")}},
            "vram_free_mb": self._free_vram_mb(),
            "limits": {"video_mb": self.vram_min_mb,
                       "image_mb": self.image_vram_min_mb,
                       "ram_mb": self.ram_min_mb},
        }

    @staticmethod
    def _image_ready() -> bool:
        """Z-Image-Turbo seti + ComfyUI mevcut mu (dosya varlığı)."""
        img = MEDIA_ROOT / "image"
        dm = img / "split_files" / "diffusion_models"
        te = img / "split_files" / "text_encoders"
        va = img / "split_files" / "vae"
        unet = any((dm / n).exists() for n in
                   ("z_image_turbo_int8_convrot.safetensors",
                    "z_image_turbo_bf16.safetensors"))
        clip = any((te / n).exists() for n in
                   ("qwen_3_4b_fp8_mixed.safetensors",
                    "qwen_3_4b.safetensors"))
        vae = (va / "ae.safetensors").exists()
        comfy = (MEDIA_ROOT / "runtime" / "ComfyUI"
                 / "main.py").exists()
        return bool(unet and clip and vae and comfy)

    def transcribe(self, audio_path: str, language: str | None = None,
                   model: str | None = None) -> dict[str, Any]:
        """Ses dosyasını metne çevirir (faster-whisper).

        model: whisper model dizin adı (audio/whisper/<ad>) — örn.
        "small" düşük gecikme için; boş = varsayılan large-v3-turbo.
        """
        args = ["stt", str(audio_path)]
        if language:
            args += ["--lang", language]
        if model:
            # Yerel dizin adıysa yolu ver; değilse faster-whisper'a
            # HF model adı olarak geçir ("large-v3" gibi — ilk
            # kullanımda otomatik indirilir).
            local = (MEDIA_ROOT / "audio" /
                     "whisper" / model)
            args += ["--model", str(local) if local.exists() else model]
        return self._run(args)

    def synthesize(self, text: str, out_path: str | None = None,
                   voice: str | None = None) -> dict[str, Any]:
        """Metni Türkçe sesle WAV dosyasına çevirir (Piper)."""
        args = ["tts", text]
        if out_path:
            args += ["--out", out_path]
        if voice:
            args += ["--voice", voice]
        return self._run(args)

    # -- video ------------------------------------------------------------

    def video_status(self) -> dict[str, Any]:
        with self._jobs_lock:
            jobs = {k: {kk: v for kk, v in j.items() if kk != "_proc"}
                    for k, j in self._jobs.items()}
        return {"jobs": jobs, "out_dir": str(OUT_DIR)}

    @staticmethod
    def _free_vram_mb() -> int | None:
        """nvidia-smi ile boş VRAM (MB); yoksa None."""
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.free",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return int(out.stdout.strip().splitlines()[0])
        except Exception:
            return None

    # Kullanıcının prompt içine yazdığı süre/çözünürlük talimatları —
    # "5 saniye 144p kedi" gibi istekler parametreye çevrilir, meta
    # kelimeler model prompt'undan temizlenir.
    _SEC_RE = re.compile(
        r"(\d+)\s*(?:saniye|sn|second|sec|s)\b", re.IGNORECASE)
    _RES_RE = re.compile(r"(\d{3,4})\s*p\b", re.IGNORECASE)
    # Wan2.2 TI2V-5B pratik çözünürlükleri (width x height)
    _RES_PRESETS = {144: (480, 832), 240: (480, 832), 360: (480, 832),
                    480: (480, 832), 720: (720, 1280)}
    # Prompt'tan atılacak üretim/meta kelimeleri (görsel tarif kalır)
    _META_RE = re.compile(
        r"(?i)\b(video|videosu|videolar|oluştur\w*|olustur\w*|üret\w*|"
        r"uret\w*|yap\w*|hazırla\w*|hazirla\w*|çek\w*|ce\w*k|"
        r"saniye|sn\.?|second|sec|kaliteli?|çözünürlük|cozunurluk|"
        r"düşük|dusuk|yüksek|yuksek|gif|mp4|klip|film|kısa|kisa|"
        r"bir|ve|ile|için|icin|bana|lutfen|lütfen|the)\b")

    @classmethod
    def _parse_video_request(cls, prompt: str) -> dict[str, Any]:
        """Prompt'taki süre/çözünürlük talimatlarını ayıklar.

        Dönüş: {"prompt": temiz_prompt, "seconds": float|None,
                "frames": int|None, "target_h": int|None,
                "width": int|None, "height": int|None}
        frames: 24fps × saniye, Wan2.2 TI2V pratik aralığı 17–121.
        target_h < 480 ise üretim standart boyutta yapılıp ffmpeg ile
        küçültülür (model minimum pratik çözünürlüğün altına inemez).
        """
        out: dict[str, Any] = {"prompt": prompt}
        m = cls._SEC_RE.search(prompt)
        if m:
            try:
                sec = float(m.group(1))
                if 0.5 <= sec <= 30:
                    out["seconds"] = sec
                    out["frames"] = max(17, min(121, round(sec * 24)))
                    if sec * 24 > 121:
                        # Wan2.2 TI2V tek seferde ~5sn (121 kare) üretir —
                        # sessiz kırpma yerine çağırana uyarı taşı.
                        out["duration_clamped_s"] = sec
            except ValueError:
                pass
        m = cls._RES_RE.search(prompt)
        if m:
            h = int(m.group(1))
            if h in cls._RES_PRESETS or 144 <= h <= 1080:
                out["target_h"] = h
                w, hh = cls._RES_PRESETS.get(h, (None, None))
                if w:
                    out["width"], out["height"] = w, hh
        # Meta kelimeleri temizle — model yalnızca görsel tarifi görsün.
        # Sıra önemli: süre/çözünürlük kalıpları ÖNCE silinir (rakam+
        # birim birlikte gider), sonra genel meta kelimeler.
        cleaned = cls._SEC_RE.sub(" ", prompt)
        cleaned = cls._RES_RE.sub(" ", cleaned)
        cleaned = cls._META_RE.sub(" ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-")
        if cleaned:
            out["prompt"] = cleaned
        return out

    def generate_video(self, prompt: str, *, out_path: str | None = None,
                       frames: int | None = None, steps: int | None = None,
                       height: int | None = None, width: int | None = None,
                       guidance: float | None = None,
                       image: str | None = None,
                       series: str | dict | None = None) -> dict[str, Any]:
        """Video üretimini arka planda başlatır; job_id döner.

        ``series`` verilirse karakter kilidi prompt'a eklenir ve
        serinin referans görseli ilk kare olarak kullanılır (açık
        ``image`` verilmediyse). ``image`` TI2V ilk-kare yoludur."""
        d = self.defaults
        # Prompt'taki "5 saniye 144p" gibi talimatları parametreye çevir
        parsed = self._parse_video_request(prompt)
        prompt = parsed["prompt"]
        _lock = ""
        _srec = None
        if series:
            try:
                from . import series as _sr  # noqa: PLC0415
                _srec = series if isinstance(series, dict) \
                    else _sr.get(str(series))
                _lock = _sr.lock_prompt(_srec)
            except Exception:  # noqa: BLE001
                _srec, _lock = None, ""
        if _lock:
            prompt = _lock + prompt
        _suf = str(d.get("video_prompt_suffix") or "").strip()
        if _suf:
            prompt = f"{prompt} {_suf}"
        # İlk kare: açık parametre > seri referansı
        if not image and _srec:
            image = str((_srec or {}).get("ref_image") or "") or None
            if image and not Path(image).exists():
                image = None
        frames = frames or parsed.get("frames") or int(d.get("video_frames", 49))
        target_h = parsed.get("target_h")
        steps = steps or int(d.get("video_steps", 30))
        # Çözünürlük: hedef >=480 ise doğrudan üretim boyutu; <480 ise
        # standart üretip ffmpeg ile küçült (--scale-to)
        if height is None and width is None and parsed.get("height"):
            height, width = parsed["height"], parsed["width"]
        elif height is None and parsed.get("target_h", 9999) >= 480 \
                and parsed.get("height"):
            height, width = parsed["height"], parsed["width"]
        height = height or int(d.get("video_height", 480))
        width = width or int(d.get("video_width", 832))
        scale_to = (parsed.get("target_h")
                    if parsed.get("target_h") and parsed["target_h"] < 480
                    else None)
        guidance = guidance if guidance is not None \
            else float(d.get("video_guidance", 5.0))
        free = self._free_vram_mb()
        if free is not None and free < self.vram_min_mb:
            return {"ok": False,
                    "error": f"Yetersiz VRAM: {free} MB boş "
                             f"(eşik: {self.vram_min_mb} MB). "
                             "Bellekteki modeli /model ile değiştirin "
                             "veya unload edin."}
        ram_free = LlamaCppServer._free_ram_mb()
        if ram_free is not None and ram_free < self.ram_min_mb:
            return {"ok": False,
                    "error": f"Yetersiz RAM: {ram_free} MB boş "
                             f"(eşik: {self.ram_min_mb} MB). "
                             "Bellekteki modeli unload edin veya "
                             "bellek kullanan uygulamaları kapatın."}
        job_id = uuid.uuid4().hex[:12]
        out = Path(out_path) if out_path else OUT_DIR / "video" / f"{job_id}.mp4"
        args = ["video", prompt, "--out", str(out),
                "--frames", str(frames), "--steps", str(steps),
                "--height", str(height), "--width", str(width),
                "--guidance", str(guidance)]
        if image and Path(str(image)).exists():
            args += ["--image", str(image)]
        if scale_to:
            args += ["--scale-to", str(scale_to)]
        # Kalıcı kuyruk: restart'ta iş kaydı 'interrupted' olur, argümanlar
        # saklı kalır — yeniden başlatma endpoint'i işi tekrar koşturabilir.
        task_id = None
        try:
            from .taskqueue import queue as _tq
            task = _tq.enqueue("video", {"job_id": job_id, "args": args},
                               priority=3)
            task_id = task["id"]
        except Exception:
            pass
        with self._jobs_lock:
            self._jobs[job_id] = {
                "id": job_id, "kind": "video", "status": "running",
                "prompt": prompt,
                "out": str(out), "started_at": time.time(),
                "task_id": task_id,
                "params": {"frames": frames, "steps": steps,
                           "height": height, "width": width,
                           "guidance": guidance,
                           "series": (_srec or {}).get("name")
                           if _srec else None,
                           "image": image or None},
            }
        threading.Thread(target=self._video_worker,
                         args=(job_id, args), daemon=True).start()
        res = {"ok": True, "job_id": job_id, "status": "running",
               "out": str(out)}
        if _srec:
            res["series"] = (_srec or {}).get("name")
        if parsed.get("duration_clamped_s"):
            res["warning"] = (
                f"İstenen ~{parsed['duration_clamped_s']:.0f} saniye; "
                "Wan2.2 TI2V tek seferde en fazla ~5 saniye (121 kare) "
                "üretebilir — video kısaltılmış başlatıldı.")
        return res

    @staticmethod
    def parse_batch(text: str) -> tuple[str, int]:
        """"5 varyasyon kedi" → ("kedi", 5). Sayı+varyasyon kalıbını
        prompt'tan ayıklar; yoksa (metin, 1) döner. Üst sınır 8."""
        m = re.search(
            r"(?i)\b(\d{1,2})\s*(?:farklı\s+)?"
            r"(?:varyasyon|versiyon|adet|tane|kopya)\w*\b", text)
        if not m:
            return (text or "").strip(" ,.;"), 1
        n = max(1, min(8, int(m.group(1))))
        clean = (text[:m.start()] + " " + text[m.end():]).strip(" ,.;")
        return clean, n

    def generate_image(self, prompt: str, *, out_path: str | None = None,
                       width: int | None = None,
                       height: int | None = None,
                       steps: int | None = None,
                       seed: int | None = None,
                       series: str | dict | None = None,
                       ref: str | None = None,
                       denoise: float | None = None) -> dict[str, Any]:
        """Metinden görsel üretimini arka planda başlatır (ComfyUI +
        Z-Image-Turbo); video işleriyle aynı job altyapısını kullanır.
        ``series`` verilirse karakter kilidi prompt'a eklenir; seri
        sabit seed'i tanımlıysa ve seed verilmediyse o kullanılır —
        seri içi kompozisyon tutarlılığı için."""
        d = self.defaults
        _srec = None
        if series:
            try:
                from . import series as _sr  # noqa: PLC0415
                _srec = series if isinstance(series, dict) \
                    else _sr.get(str(series))
            except Exception:  # noqa: BLE001
                _srec = None
        if _srec:
            try:
                from . import series as _sr2  # noqa: PLC0415
                _lk = _sr2.lock_prompt(_srec)
                if _lk:
                    prompt = _lk + prompt
            except Exception:  # noqa: BLE001
                pass
            if seed is None and _srec.get("image_seed") is not None:
                seed = int(_srec["image_seed"])
            # img2img referansı: açık parametre > seri ref_image.
            # denoise: açık > seri image_denoise > 0.72 varsayılan.
            if not ref and _srec.get("ref_image"):
                _rp = str(_srec["ref_image"])
                if Path(_rp).exists():
                    ref = _rp
            if ref and denoise is None:
                denoise = _srec.get("image_denoise") \
                    if _srec.get("image_denoise") is not None else 0.72
        _suf = str(d.get("image_prompt_suffix") or "").strip()
        if _suf:
            prompt = f"{prompt} {_suf}"
        # Tembel başlatma: /api/media/image yolunda ComfyUI ayaktaysa
        # dokunulmaz; yoksa ayarlar açıksa tek seferlik start tetiklenir.
        self.comfyui_ensure_started(timeout=120)
        free = self._free_vram_mb()
        if free is not None and free < self.image_vram_min_mb:
            return {"ok": False,
                    "error": f"Yetersiz VRAM: {free} MB boş "
                             f"(görsel eşiği: {self.image_vram_min_mb} MB). "
                             "Bellekteki modeli /model ile değiştirin."}
        ram_free = LlamaCppServer._free_ram_mb()
        if ram_free is not None and ram_free < self.ram_min_mb:
            return {"ok": False,
                    "error": f"Yetersiz RAM: {ram_free} MB boş "
                             f"(eşik: {self.ram_min_mb} MB)."}
        job_id = uuid.uuid4().hex[:12]
        out = Path(out_path) if out_path else \
            OUT_DIR / "image" / f"{job_id}.png"
        args = ["image", prompt, "--out", str(out)]
        if width:
            args += ["--width", str(width)]
        if height:
            args += ["--height", str(height)]
        args += ["--steps", str(steps or int(d.get("image_steps", 8)))]
        if seed is not None:
            args += ["--seed", str(seed)]
        if ref and Path(str(ref)).exists():
            args += ["--ref", str(ref)]
            args += ["--denoise", str(denoise or 0.72)]
        task_id = None
        try:
            from .taskqueue import queue as _tq
            task = _tq.enqueue("image", {"job_id": job_id, "args": args},
                               priority=3)
            task_id = task["id"]
        except Exception:
            pass
        with self._jobs_lock:
            self._jobs[job_id] = {
                "id": job_id, "kind": "image", "status": "running",
                "prompt": prompt, "out": str(out),
                "started_at": time.time(), "task_id": task_id,
                "params": {"width": width, "height": height,
                           "steps": steps or int(d.get("image_steps", 8)),
                           "seed": seed,
                           "series": (_srec or {}).get("name")
                           if _srec else None,
                           "ref": ref or None,
                           "denoise": denoise if ref else None},
            }
        threading.Thread(target=self._video_worker,
                         args=(job_id, args), daemon=True).start()
        res = {"ok": True, "job_id": job_id, "status": "running",
               "out": str(out)}
        if _srec:
            res["series"] = (_srec or {}).get("name")
        return res

    def resume_video(self, job_id: str, args: list[str],
                     task_id: str | None = None) -> dict[str, Any]:
        """Kuyruktan 'interrupted' kalan video işini aynı argümanlarla
        yeniden başlatır (restart sonrası otomatik kurtarma)."""
        with self._jobs_lock:
            if job_id in self._jobs:
                return {"ok": False, "error": "İş zaten kayıtlı"}
            self._jobs[job_id] = {
                "id": job_id, "kind": "video", "status": "running",
                "prompt": "",
                "out": args[args.index("--out") + 1]
                if "--out" in args else "",
                "started_at": time.time(), "resumed": True,
                "task_id": task_id,
            }
        threading.Thread(target=self._video_worker,
                         args=(job_id, args), daemon=True).start()
        return {"ok": True, "job_id": job_id, "status": "running"}

    def _video_worker(self, job_id: str, args: list[str]) -> None:
        """Video işini çalıştırır; __JC_PROGRESS__ satırlarını canlı okur."""
        result: dict[str, Any] | None = None
        try:
            proc = subprocess.Popen(
                [self.python, self.cli, *args],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace",
                env=self._comfy_env(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                startupinfo=_hidden_si())
            self._procs[job_id] = proc
            for line in proc.stdout or []:
                line = line.strip()
                if line.startswith("__JC_PROGRESS__"):
                    try:
                        pr = json.loads(line[len("__JC_PROGRESS__"):])
                        with self._jobs_lock:
                            self._jobs[job_id].update(
                                {"step": pr.get("step"),
                                 "total": pr.get("total")})
                    except (json.JSONDecodeError, KeyError):
                        pass
                elif line.startswith("__JC_RESULT__"):
                    try:
                        result = json.loads(line[len("__JC_RESULT__"):])
                    except json.JSONDecodeError:
                        pass
            proc.wait(timeout=30)
        except Exception as e:  # noqa: BLE001 — işçi sınırı: hatayı JSON'a çevir
            result = {"ok": False, "error": str(e)}
        finally:
            self._procs.pop(job_id, None)
        if result is None:
            result = {"ok": False, "error": "Çıktı ayrıştırılamadı."}
        with self._jobs_lock:
            job = self._jobs.get(job_id, {})
            job.update({"status": "done" if result.get("ok") else "error",
                        "finished_at": time.time(), "result": result})
        # Video çıktısına küçük kapak karesi — galeri 🎬 ikonu yerine
        # gerçek önizleme göstersin (arka plan, hata sessiz)
        if result.get("ok") and str(job.get("out") or "").lower() \
                .endswith((".mp4", ".webm", ".mov", ".mkv")):
            threading.Thread(target=self._make_thumb,
                             args=(job.get("out"),), daemon=True,
                             name="media-thumb").start()
        if self.on_job_done:
            try:
                self.on_job_done(dict(job))
            except Exception:
                pass
        # Kalıcı kuyruk durumunu senkronla
        tid = job.get("task_id")
        if tid:
            try:
                from .taskqueue import queue as _tq
                if result.get("ok"):
                    _tq.finish(tid, {"job_id": job_id, "out": job.get("out")})
                else:
                    _tq.fail(tid, result.get("error", "bilinmeyen hata"))
            except Exception:
                pass

    def cancel_video(self, job_id: str) -> dict[str, Any]:
        """Çalışan video işini sonlandırır; kalıcı kuyruk kaydını da iptal eder."""
        proc = self._procs.get(job_id)
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if not job:
                return {"ok": False, "error": "İş bulunamadı"}
            if job.get("status") == "running":
                job.update({"status": "cancelled",
                            "finished_at": time.time()})
            tid = job.get("task_id")
        if tid:
            try:
                from .taskqueue import queue as _tq
                _tq.cancel(tid)
            except Exception:
                pass
        return {"ok": True, "job_id": job_id}

    @staticmethod
    def _make_thumb(out_path: str) -> None:
        """Video dosyasının ilk karesini `<ad>.thumb.jpg` olarak üretir."""
        try:
            import imageio_ffmpeg  # noqa: PLC0415
            ff = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:  # noqa: BLE001
            return
        src = Path(out_path)
        thumb = src.with_name(src.stem + ".thumb.jpg")
        import subprocess as _sp  # noqa: PLC0415
        try:
            _sp.run([ff, "-y", "-ss", "0.5", "-i", str(src),
                     "-frames:v", "1", "-q:v", "4", str(thumb)],
                    capture_output=True, timeout=60)
        except Exception:  # noqa: BLE001
            pass

    def job_status(self, job_id: str) -> dict[str, Any] | None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None
