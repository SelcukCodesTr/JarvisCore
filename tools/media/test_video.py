"""Video üretim testi — media-venv python ile çalışır.

Kullanım:
  python test_video.py wan   → Wan2.2 TI2V-5B ile metinden kısa klip üretir
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("HF_HOME", r"E:\JarvisCoreModels\video\hf-cache")
OUT_DIR = Path(r"E:\JarvisCoreModels\video\out")
OUT_DIR.mkdir(parents=True, exist_ok=True)

PROMPT = ("A calm Turkish office desk with a laptop, soft morning light, "
          "subtle camera push-in, cinematic, shallow depth of field")


def wan() -> int:
    import torch
    from diffusers import WanPipeline, AutoencoderKLWan
    from diffusers.utils import export_to_video, load_image

    # TI2V-5B diffusers paketinde: model + umt5 text encoder + wan VAE
    local = Path(r"E:\JarvisCoreModels\video\Wan2.2-TI2V-5B-Diffusers")
    model_ref = str(local) if (local / "model_index.json").exists() \
        else "Wan-AI/Wan2.2-TI2V-5B-Diffusers"
    pipe = WanPipeline.from_pretrained(model_ref, torch_dtype=torch.bfloat16)
    pipe.to("cuda" if torch.cuda.is_available() else "cpu")
    pipe.enable_model_cpu_offload() if torch.cuda.is_available() else None

    out = pipe(
        prompt=PROMPT,
        negative_prompt="blurry, low quality, distorted, text, watermark",
        num_frames=49,          # ~2 sn @24fps
        height=480, width=832,
        num_inference_steps=30,
        guidance_scale=5.0,
    )
    frames = out.frames[0]
    path = OUT_DIR / "wan_test.mp4"
    export_to_video(frames, str(path), fps=24)
    print(f"VIDEO OK → {path} ({path.stat().st_size/1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "wan"
    sys.exit({"wan": wan}[cmd]())
