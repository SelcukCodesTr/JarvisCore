"""Medya CLI — Marjio ses/video işlemlerinin tek giriş noktası.

media-venv python ile çalışır (faster-whisper, piper, torch, diffusers
yalnızca bu ortamda kurulu). Marjio ana süreci bu betiği alt süreç
olarak çağırır; ağır bağımlılıklar ana ortama sızmaz.

Kullanım:
  media_cli.py stt <ses-dosyası> [--lang tr] [--model <yol>]
  media_cli.py tts <metin> [--out <wav>] [--voice <onnx>]
  media_cli.py video <prompt> [--out <mp4>] [--frames N] [--steps N]
  media_cli.py status
  media_cli.py comfy-status          # sadece yoklar, asla süreç başlatmaz
  media_cli.py comfy-start           # gerekirse başlatır (autostart açıksa)

ComfyUI yapılandırması ortam değişkenlerinden okunur (MediaService bunları
ayarlardan besler): COMFY_URL, COMFY_PORT, COMFY_EXTRA_ARGS,
COMFY_AUTOSTART, COMFY_PROBE_TIMEOUT.

Çıktı: JSON (son satır) — {"ok": true, ...} veya {"ok": false, "error": ...}
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

MEDIA_ROOT = Path(os.environ.get("MARJIO_MEDIA_ROOT", r"E:\JarvisCoreModels"))
AUDIO_DIR = MEDIA_ROOT / "audio"
VIDEO_DIR = MEDIA_ROOT / "video"
IMAGE_DIR = MEDIA_ROOT / "image"
COMFY_DIR = MEDIA_ROOT / "runtime" / "ComfyUI"


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool = True) -> bool:
    return str(os.environ.get(name, "1" if default else "0")).strip().lower() \
        not in ("0", "false", "no", "off", "")


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.1, float(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


# Host/port/bayraklar tamamen ortamdan gelir; varsayılanlar eski davranışla
# aynıdır (127.0.0.1:8188, --lowvram --disable-auto-launch).
COMFY_PORT = _env_int("COMFY_PORT", 8188)
COMFY_URL = (os.environ.get("COMFY_URL") or "").strip().rstrip("/") \
    or f"http://127.0.0.1:{COMFY_PORT}"
COMFY_BASE = COMFY_URL  # geriye dönük uyumluluk için eski ad
COMFY_EXTRA_ARGS = (os.environ.get("COMFY_EXTRA_ARGS") or "").strip()
COMFY_AUTOSTART = _env_bool("COMFY_AUTOSTART", True)
COMFY_PROBE_TIMEOUT = _env_float("COMFY_PROBE_TIMEOUT", 2.0)


def _register_cuda_dlls() -> None:
    """pip nvidia-*-cu12 paketlerindeki DLL klasörlerini arama yoluna ekler."""
    if os.name != "nt":
        return
    sp = Path(sys.prefix) / "Lib" / "site-packages"
    dirs = set()
    nv = sp / "nvidia"
    if nv.is_dir():
        dirs.update(str(d) for d in nv.glob("*/bin"))
    # cudart torch'un kendi lib klasöründe olabilir
    torch_lib = sp / "torch" / "lib"
    if torch_lib.is_dir():
        dirs.add(str(torch_lib))
    for d in dirs:
        try:
            os.add_dll_directory(d)
        except OSError:
            pass
    # ctypes/LoadLibrary için PATH'e de ekle
    os.environ["PATH"] = os.pathsep.join(sorted(dirs)) + os.pathsep \
        + os.environ.get("PATH", "")
WHISPER_DIR = AUDIO_DIR / "whisper" / "large-v3-turbo"
PIPER_ONNX = AUDIO_DIR / "piper" / "tr_TR-dfki-medium.onnx"
PIPER_CFG = AUDIO_DIR / "piper" / "tr_TR-dfki-medium.onnx.json"
HF_CACHE_AUDIO = AUDIO_DIR / "hf-cache"
HF_CACHE_VIDEO = VIDEO_DIR / "hf-cache"


def _emit(**kw) -> int:
    print("__JC_RESULT__" + json.dumps(kw, ensure_ascii=False))
    return 0 if kw.get("ok") else 1


def cmd_stt(args) -> int:
    audio = Path(args.audio)
    if not audio.exists():
        return _emit(ok=False, error=f"Ses dosyası yok: {audio}")
    # --model: yerel dizin yolu VEYA faster-whisper HF adı ("large-v3"
    # gibi — yoksa ilk kullanımda HF'den iner). Boş = varsayılan dizin.
    if args.model:
        mp = Path(args.model)
        model_ref = str(mp) if mp.exists() else args.model
    else:
        model_ref = str(WHISPER_DIR)
        if not Path(model_ref).exists():
            return _emit(ok=False, error=f"Whisper modeli yok: {model_ref}")
    os.environ.setdefault("HF_HOME", str(HF_CACHE_AUDIO))
    _register_cuda_dlls()
    from faster_whisper import WhisperModel

    def _transcribe(model):
        segs, info = model.transcribe(str(audio), language=args.lang or None)
        return "".join(s.text for s in segs).strip(), info

    device = "cpu"
    try:
        model = WhisperModel(model_ref, device="cuda",
                             compute_type="float16")
        text, info = _transcribe(model)
        device = "cuda"
    except Exception:
        model = WhisperModel(model_ref, device="cpu",
                             compute_type="int8")
        text, info = _transcribe(model)
    return _emit(ok=True, text=text, language=info.language,
                 language_probability=round(info.language_probability, 3),
                 duration=round(info.duration, 2), device=device)


def cmd_tts(args) -> int:
    text = args.text.strip()
    if not text:
        return _emit(ok=False, error="Metin boş")
    onnx = Path(args.voice) if args.voice else PIPER_ONNX
    if args.voice and not onnx.is_absolute() and not onnx.exists():
        # Bare ses adı ("tr_TR-dfki-medium" veya "tr_TR-dfki-medium.onnx")
        # → piper klasöründe çöz
        cand = AUDIO_DIR / "piper" / (args.voice
                                    if args.voice.endswith(".onnx")
                                    else args.voice + ".onnx")
        if cand.exists():
            onnx = cand
    cfg = onnx.with_suffix(onnx.suffix + ".json")
    if not onnx.exists():
        return _emit(ok=False, error=f"Ses modeli yok: {onnx}")
    import wave
    from piper import PiperVoice
    voice = PiperVoice.load(str(onnx), config_path=str(cfg) if cfg.exists() else None)
    out = Path(args.out) if args.out else AUDIO_DIR / "out" / "tts.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as wav:
        voice.synthesize_wav(text, wav)
    return _emit(ok=True, path=str(out), bytes=out.stat().st_size)


def cmd_video(args) -> int:
    prompt = args.prompt.strip()
    if not prompt:
        return _emit(ok=False, error="Prompt boş")
    os.environ.setdefault("HF_HOME", str(HF_CACHE_VIDEO))
    _register_cuda_dlls()
    import torch
    from diffusers import WanPipeline
    from diffusers.utils import export_to_video

    # Önce yerel kopya; dizin var ama eksikse HF'e düşme (çift indirme olur)
    local = VIDEO_DIR / "Wan2.2-TI2V-5B-Diffusers"
    if local.exists() and not (local / "model_index.json").exists():
        return _emit(ok=False, error="Wan modeli eksik — indirme "
                     "devam ediyor veya yarım kaldı.")
    model_ref = str(local) if (local / "model_index.json").exists() \
        else "Wan-AI/Wan2.2-TI2V-5B-Diffusers"
    pipe = WanPipeline.from_pretrained(model_ref, torch_dtype=torch.bfloat16)
    if torch.cuda.is_available():
        pipe.enable_model_cpu_offload()
    else:
        pipe.to("cpu")

    out = Path(args.out) if args.out else VIDEO_DIR / "out" / "wan.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)

    def _progress(_pipe, step, _timestep, _kw):
        total = getattr(getattr(_pipe, "scheduler", None), "config", None)
        total = getattr(total, "num_train_timesteps", None)
        print("__JC_PROGRESS__" + json.dumps(
            {"step": step, "total": total}), flush=True)
        return {}  # diffusers callback_outputs.pop bekliyor — None olamaz

    pipe_kwargs = dict(
        prompt=prompt,
        negative_prompt="blurry, low quality, distorted, text, watermark",
        num_frames=args.frames,
        height=args.height, width=args.width,
        num_inference_steps=args.steps,
        guidance_scale=args.guidance,
    )
    # İlk kare referansı — TI2V'nin image girişi; karakter/sahne
    # sürekliliği için aynı kareyi her bölüme beslemek yerine
    # bölümün kendi açılış karesi verilir.
    _img_path = getattr(args, "image", None)
    if _img_path:
        from PIL import Image as _PILImage
        _img = _PILImage.open(_img_path).convert("RGB")
        pipe_kwargs["image"] = _img
    try:
        # callback_outputs None kalırsa .pop patlar — latents'i tensor
        # girdisi olarak istiyoruz (diffusers 0.43 WanPipeline).
        result = pipe(**pipe_kwargs, callback_on_step_end=_progress,
                      callback_on_step_end_tensor_inputs=["latents"])
    except TypeError:
        # Eski diffusers: callback desteklemiyorsa adsız çalıştır
        result = pipe(**pipe_kwargs)
    except Exception:
        # image parametresi bu pipeline'da desteklenmiyorsa ilk
        # kareyi atıp dürüst uyarıyla devam et.
        if not _img_path:
            raise
        pipe_kwargs.pop("image", None)
        print("[media_cli] --image desteklenmedi, T2V'ye düşüldü",
              file=sys.stderr)
        try:
            result = pipe(**pipe_kwargs, callback_on_step_end=_progress,
                          callback_on_step_end_tensor_inputs=["latents"])
        except TypeError:
            result = pipe(**pipe_kwargs)
    export_to_video(result.frames[0], str(out), fps=24)
    # İstenen çözünürlük modelin pratik altındaysa ffmpeg ile küçült
    if getattr(args, "scale_to", None):
        try:
            import imageio_ffmpeg
            import subprocess as _sp
            target_h = int(args.scale_to)
            # en-boy oranını koru: 480x832 → h=target için w=target*832/480
            tw = max(2, int(round(target_h * 832 / 480 / 2) * 2))
            tmp = out.with_suffix(".tmp.mp4")
            _sp.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-i", str(out),
                     "-vf", f"scale={tw}:{target_h}", "-c:v", "libx264",
                     "-crf", "23", "-pix_fmt", "yuv420p", str(tmp)],
                    check=True, capture_output=True, timeout=300)
            tmp.replace(out)
        except Exception as e:  # noqa: BLE001 — küçültme başarısızsa orijinali bırak
            print(f"[media_cli] scale-to atlandı: {e}", file=sys.stderr)
    return _emit(ok=True, path=str(out), bytes=out.stat().st_size,
                 prompt=prompt)


# --- ComfyUI (Z-Image-Turbo image üretimi) -------------------------------

_COMFY_PROC = None  # bu süreçte başlattığımız sunucu (zombi kalmasın)


def _http_json(method: str, path: str, payload: dict | None = None,
               timeout: float = 10.0, raw: bool = False):
    """ComfyUI HTTP API — stdlib urllib (medya-venv'e aiohttp bağımlılığı
    eklemek yerine)."""
    import urllib.request
    url = COMFY_BASE + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
    if raw:
        return body
    return json.loads(body.decode("utf-8"))


def _comfy_up() -> bool:
    """Yapılandırılmış ComfyUI adresine kısa bir sağlık kontrolü atar.

    Saf yoklama: asla süreç başlatmaz; testler bu fonksiyonu doğrudan
    çağırabilir (ağ erişimi mock'lanır)."""
    try:
        _http_json("GET", "/system_stats", timeout=COMFY_PROBE_TIMEOUT)
        return True
    except Exception:
        return False


def comfy_status() -> dict:
    """ComfyUI servis durumu — salt okunur, yan etkisiz.

    MediaService.status() / `media_cli.py comfy-status` bu fonksiyonu
    kullanır; çağrı hiçbir koşuda Popen çağırmaz.
    """
    return {
        "reachable": _comfy_up(),
        "url": COMFY_BASE,
        "port": COMFY_PORT,
        "autostart": COMFY_AUTOSTART,
        "extra_args": COMFY_EXTRA_ARGS,
        "process_running": bool(_COMFY_PROC is not None
                                and _COMFY_PROC.poll() is None),
    }


def _comfy_start() -> bool:
    """ComfyUI sunucusunu yoksa başlatır; hazır olana dek bekler.

    Önce yapılandırılmış URL'ye bakar: erişilebiliyorsa (uzak servis,
    kullanıcı tarafından elle başlatılmış örnek) *asla* yeni süreç
    oluşturmaz. Otomatik başlatma kapalıysa da yalnızca yoklar.
    """
    global _COMFY_PROC
    if _comfy_up():
        return True
    if not COMFY_AUTOSTART:
        return False
    main_py = COMFY_DIR / "main.py"
    if not main_py.exists():
        return False
    log = open(COMFY_DIR / "comfyui_server.log", "ab")
    flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
             | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    cmd = [sys.executable, str(main_py), "--listen", "127.0.0.1",
           "--port", str(COMFY_PORT), "--lowvram",
           "--disable-auto-launch"]
    if COMFY_EXTRA_ARGS:
        try:
            cmd += shlex.split(COMFY_EXTRA_ARGS)
        except ValueError:
            cmd += COMFY_EXTRA_ARGS.split()
    # creationflags tek başına bazı ortamlarda (konsol sahibi ebeveyn,
    # ComfyUI'nin kendi alt süreçleri) pencere açabiliyor — STARTUPINFO
    # SW_HIDE her koşulda konsolu gizler.
    si = None
    if sys.platform == "win32":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
    _COMFY_PROC = subprocess.Popen(
        cmd, cwd=str(COMFY_DIR), stdout=log, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, creationflags=flags,
        startupinfo=si, close_fds=True)
    # Hazır olana kadar bekle (model yüklemesi prompt anında olur,
    # sunucu kendisi hızlı açılır)
    import time as _t
    for _ in range(60):
        if _comfy_up():
            return True
        if _COMFY_PROC.poll() is not None:
            return False
        _t.sleep(2)
    return _comfy_up()


def _zimage_files() -> dict[str, str] | None:
    """split_files düzeninden mevcut model dosyalarını seçer."""
    dm = IMAGE_DIR / "split_files" / "diffusion_models"
    te = IMAGE_DIR / "split_files" / "text_encoders"
    va = IMAGE_DIR / "split_files" / "vae"
    unet = None
    for cand in ("z_image_turbo_int8_convrot.safetensors",
                 "z_image_turbo_bf16.safetensors"):
        if (dm / cand).exists():
            unet = cand
            break
    clip = None
    for cand in ("qwen_3_4b_fp8_mixed.safetensors", "qwen_3_4b.safetensors"):
        if (te / cand).exists():
            clip = cand
            break
    vae = "ae.safetensors" if (va / "ae.safetensors").exists() else None
    if not (unet and clip and vae):
        return None
    return {"unet": unet, "clip": clip, "vae": vae}


def _zimage_workflow(files: dict[str, str], prompt: str,
                     negative: str, width: int, height: int,
                     steps: int, seed: int,
                     ref_name: str | None = None,
                     denoise: float = 1.0) -> dict:
    """ComfyUI API formatı — workflow_templates/image_z_image_turbo
    subgraph'ının eşdeğeri (UNET→ModelSamplingAuraFlow(shift=3)→
    KSampler(res_multistep/simple, cfg=1, 8 adım)→VAE decode).

    ``ref_name`` verilirse EmptySD3LatentImage yerine
    LoadImage→VAEEncode kullanılır — img2img modu: referans karenin
    kompozisyon/kimliğini koruyup sahneyi prompt'a doğru değiştirir
    (denoise<1). Seri karakter tutarlılığının gerçek mekanizması."""
    wf = {
        "unet": {"class_type": "UNETLoader",
                 "inputs": {"unet_name": files["unet"],
                            "weight_dtype": "default"}},
        "clip": {"class_type": "CLIPLoader",
                 "inputs": {"clip_name": files["clip"], "type": "lumina2",
                            "device": "default"}},
        "vae": {"class_type": "VAELoader",
                "inputs": {"vae_name": files["vae"]}},
        "pos": {"class_type": "CLIPTextEncode",
                "inputs": {"clip": ["clip", 0], "text": prompt}},
        "neg": {"class_type": "ConditioningZeroOut",
                "inputs": {"conditioning": ["pos", 0]}},
        "ms": {"class_type": "ModelSamplingAuraFlow",
               "inputs": {"shift": 3.0, "model": ["unet", 0]}},
        "samp": {"class_type": "KSampler",
                 "inputs": {"seed": seed, "steps": steps, "cfg": 1.0,
                            "sampler_name": "res_multistep",
                            "scheduler": "simple",
                            "denoise": float(denoise),
                            "model": ["ms", 0], "positive": ["pos", 0],
                            "negative": ["neg", 0],
                            "latent_image": ["__LATENT__", 0]}},
        "dec": {"class_type": "VAEDecode",
                "inputs": {"samples": ["samp", 0], "vae": ["vae", 0]}},
        "save": {"class_type": "SaveImage",
                 "inputs": {"filename_prefix": "marjio/zimage",
                            "images": ["dec", 0]}},
    }
    if ref_name:
        wf["load"] = {"class_type": "LoadImage",
                      "inputs": {"image": ref_name}}
        wf["enc"] = {"class_type": "VAEEncode",
                     "inputs": {"pixels": ["load", 0], "vae": ["vae", 0]}}
        wf["samp"]["inputs"]["latent_image"] = ["enc", 0]
    else:
        wf["latent"] = {"class_type": "EmptySD3LatentImage",
                        "inputs": {"width": width, "height": height,
                                   "batch_size": 1}}
        wf["samp"]["inputs"]["latent_image"] = ["latent", 0]
    return wf


def _comfy_free() -> None:
    """ComfyUI'deki yüklü modelleri ve önbelleği boşaltır.

    Kalıcı sunucu olduğu için üretim sonrası Z-Image ağırlıkları VRAM'de
    kalır (~5-6 GB) — sohbet modelinin GPU offload'unu ve sonraki
    üretimleri boğar. Hata sessizce yutulur; boşaltma best-effort."""
    try:
        _http_json("POST", "/free",
                   {"unload_models": True, "free_memory": True},
                   timeout=15)
    except Exception:
        pass


def _comfy_upload_image(path: Path, timeout: float = 60) -> str:
    """Görseli ComfyUI /upload/image'a gönderir; sunucudaki dosya
    adını döner (LoadImage node'u bunu bekler)."""
    import urllib.request
    import uuid as _uuid
    boundary = "----marjio" + _uuid.uuid4().hex
    data = path.read_bytes()
    body = (f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="image"; '
            f'filename="{path.name}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n"
            ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        COMFY_BASE + "/upload/image", data=body, method="POST",
        headers={"Content-Type":
                 f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        resp = json.loads(r.read().decode("utf-8"))
    name = resp.get("name") or ""
    if not name:
        raise RuntimeError(f"upload/image ad döndürmedi: {resp}")
    return name


def cmd_image(args) -> int:
    """Z-Image-Turbo ile metinden görsel üretimi (ComfyUI backend)."""
    prompt = args.prompt.strip()
    if not prompt:
        return _emit(ok=False, error="Prompt boş")
    files = _zimage_files()
    if files is None:
        return _emit(ok=False, error="Z-Image modeli eksik — "
                     "split_files/{diffusion_models,text_encoders,vae} "
                     "altında z_image_turbo + qwen_3_4b + ae.safetensors "
                     "olmalı.")
    if not _comfy_start():
        return _emit(ok=False,
                     error=(f"ComfyUI başlatılamadı — "
                            f"{COMFY_DIR / 'comfyui_server.log'} log'una bakın."
                            if COMFY_AUTOSTART else
                            "ComfyUI çalışmıyor ve otomatik başlatma kapalı "
                            "(Ayarlar > Medya > comfyui_autostart)."))
    import random
    import time as _t
    width = int(args.width or 1024)
    height = int(args.height or 1024)
    steps = int(args.steps or 8)
    seed = int(args.seed) if args.seed is not None else random.randint(
        0, 2**31 - 1)
    # Referans kare (img2img) — seri karakter kilidinin görsel ayağı.
    ref_name = None
    denoise = 1.0
    _ref = getattr(args, "ref", None)
    if _ref:
        try:
            ref_name = _comfy_upload_image(Path(_ref))
            denoise = float(getattr(args, "denoise", None) or 0.72)
        except Exception as e:  # noqa: BLE001
            return _emit(ok=False,
                         error=f"Referans görsel yüklenemedi: {e}")
    wf = _zimage_workflow(files, prompt, args.negative or "",
                          width, height, steps, seed,
                          ref_name=ref_name, denoise=denoise)
    try:
        resp = _http_json("POST", "/prompt", {"prompt": wf}, timeout=30)
    except Exception as e:
        return _emit(ok=False, error=f"ComfyUI prompt hatası: {e}")
    pid = resp.get("prompt_id")
    if not pid:
        return _emit(ok=False,
                     error=f"Prompt kabul edilmedi: {str(resp)[:300]}")
    deadline = _t.time() + float(args.timeout or 600)
    entry = None
    keep = bool(getattr(args, "keep_vram", False))
    try:
        while _t.time() < deadline:
            try:
                hist = _http_json("GET", f"/history/{pid}", timeout=10)
            except Exception:
                hist = {}
            entry = (hist.get(pid) or {})
            status = (entry.get("status") or {})
            if status.get("completed") or status.get("status_str") == "error":
                break
            _t.sleep(2)
        if not entry:
            return _emit(ok=False, error="ComfyUI yanıt vermedi (zaman aşımı).")
        st = entry.get("status") or {}
        if st.get("status_str") == "error":
            msgs = st.get("messages") or []
            err = next((m[1].get("exception_message", str(m[1]))[:300]
                        for m in msgs
                        if isinstance(m, list) and len(m) > 1
                        and isinstance(m[1], dict)
                        and m[1].get("exception_message")), "bilinmeyen hata")
            return _emit(ok=False, error=f"Üretim hatası: {err}")
        outs = ((entry.get("outputs") or {}).get("save") or {}).get("images") \
            or []
        if not outs:
            return _emit(ok=False, error="Görsel çıktısı bulunamadı.")
        img = outs[0]
        try:
            data = _http_json("GET",
                              "/view?filename=" + img["filename"]
                              + "&subfolder=" + img.get("subfolder", "")
                              + "&type=" + img.get("type", "output"),
                              timeout=60, raw=True)
        except Exception as e:
            return _emit(ok=False, error=f"Görsel indirilemedi: {e}")
        out = Path(args.out) if args.out else \
            IMAGE_DIR / "out" / f"zimage_{int(_t.time())}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        return _emit(ok=True, path=str(out), bytes=out.stat().st_size,
                     prompt=prompt, seed=seed,
                     model=files["unet"])
    finally:
        if not keep:
            _comfy_free()


def cmd_status(_args) -> int:
    def size(p: Path) -> int:
        return p.stat().st_size if p.exists() else 0
    return _emit(
        ok=True,
        whisper_model=str(WHISPER_DIR),
        whisper_ready=(WHISPER_DIR / "model.bin").exists(),
        piper_voice=str(PIPER_ONNX), piper_ready=PIPER_ONNX.exists(),
        video_cache_ready=(HF_CACHE_VIDEO / "hub").exists(),
        sizes={
            "whisper_mb": round(size(WHISPER_DIR / "model.bin") / 1e6, 1),
            "piper_mb": round(size(PIPER_ONNX) / 1e6, 1),
        },
    )


def cmd_comfy_status(_args) -> int:
    """ComfyUI sağlığını bildirir — asla sunucu başlatmaz."""
    st = comfy_status()
    return _emit(ok=True, **st)


def cmd_comfy_start(_args) -> int:
    """Gerekirse ComfyUI'yi başlatır (zaten ayaktaysa dokunmaz)."""
    started = _comfy_start()
    st = comfy_status()
    return _emit(ok=started, started=started, **st)


def main() -> int:
    ap = argparse.ArgumentParser(prog="media_cli")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("stt"); p.add_argument("audio")
    p.add_argument("--lang"); p.add_argument("--model")
    p.set_defaults(fn=cmd_stt)

    p = sub.add_parser("tts"); p.add_argument("text")
    p.add_argument("--out"); p.add_argument("--voice")
    p.set_defaults(fn=cmd_tts)

    p = sub.add_parser("video"); p.add_argument("prompt")
    p.add_argument("--out"); p.add_argument("--frames", type=int, default=49)
    p.add_argument("--steps", type=int, default=30)
    p.add_argument("--height", type=int, default=480)
    p.add_argument("--width", type=int, default=832)
    p.add_argument("--guidance", type=float, default=5.0)
    p.add_argument("--scale-to", type=int, default=None,
                   help="hedef yükseklik (px) — altındaysa ffmpeg ile küçült")
    p.add_argument("--image", default=None,
                   help="ilk kare görseli — TI2V modu (karakter/sahne "
                        "sürekliliği için referans kare)")
    p.set_defaults(fn=cmd_video)

    p = sub.add_parser("image"); p.add_argument("prompt")
    p.add_argument("--out"); p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--steps", type=int, default=8)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--negative", default="")
    p.add_argument("--ref", default=None,
                   help="referans görsel — img2img modu (karakter "
                        "sürekliliği); ComfyUI'ye yüklenir")
    p.add_argument("--denoise", type=float, default=None,
                   help="img2img denoise (varsayılan 0.72; 1.0=t2i)")
    p.add_argument("--timeout", type=float, default=600)
    p.add_argument("--keep-vram", action="store_true",
                   help="Üretim sonrası ComfyUI VRAM'i boşaltmasın")
    p.set_defaults(fn=cmd_image)

    p = sub.add_parser("status"); p.set_defaults(fn=cmd_status)

    p = sub.add_parser("comfy-status"); p.set_defaults(fn=cmd_comfy_status)
    p = sub.add_parser("comfy-start"); p.set_defaults(fn=cmd_comfy_start)

    args = ap.parse_args()
    try:
        return args.fn(args)
    except Exception as e:  # noqa: BLE001 — CLI sınırı: hatayı JSON'a çevir
        import traceback
        traceback.print_exc()  # stderr'e tam iz — MediaService okur
        return _emit(ok=False, error=f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    sys.exit(main())
