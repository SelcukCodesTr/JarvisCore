"""Medya CLI — JarvisCore ses/video işlemlerinin tek giriş noktası.

media-venv python ile çalışır (faster-whisper, piper, torch, diffusers
yalnızca bu ortamda kurulu). JarvisCore ana süreci bu betiği alt süreç
olarak çağırır; ağır bağımlılıklar ana ortama sızmaz.

Kullanım:
  media_cli.py stt <ses-dosyası> [--lang tr] [--model <yol>]
  media_cli.py tts <metin> [--out <wav>] [--voice <onnx>]
  media_cli.py video <prompt> [--out <mp4>] [--frames N] [--steps N]
  media_cli.py status

Çıktı: JSON (son satır) — {"ok": true, ...} veya {"ok": false, "error": ...}
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

MEDIA_ROOT = Path(os.environ.get("JARVIS_MEDIA_ROOT", r"E:\JarvisCoreModels"))
AUDIO_DIR = MEDIA_ROOT / "audio"
VIDEO_DIR = MEDIA_ROOT / "video"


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
    try:
        # callback_outputs None kalırsa .pop patlar — latents'i tensor
        # girdisi olarak istiyoruz (diffusers 0.43 WanPipeline).
        result = pipe(**pipe_kwargs, callback_on_step_end=_progress,
                      callback_on_step_end_tensor_inputs=["latents"])
    except TypeError:
        # Eski diffusers: callback desteklemiyorsa adsız çalıştır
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
    p.set_defaults(fn=cmd_video)

    p = sub.add_parser("status"); p.set_defaults(fn=cmd_status)

    args = ap.parse_args()
    try:
        return args.fn(args)
    except Exception as e:  # noqa: BLE001 — CLI sınırı: hatayı JSON'a çevir
        import traceback
        traceback.print_exc()  # stderr'e tam iz — MediaService okur
        return _emit(ok=False, error=f"{type(e).__name__}: {e}")


if __name__ == "__main__":
    sys.exit(main())
