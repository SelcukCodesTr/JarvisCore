"""Ses istasyonu testleri — media-venv python ile çalışır.

Kullanım:
  python test_audio.py tts   → Piper ile Türkçe metni WAV'e çevirir
  python test_audio.py stt   → WAV'i faster-whisper ile metne çevirir
  python test_audio.py roundtrip → ikisini birden dener
"""
import os
import sys
import wave
from pathlib import Path

os.environ.setdefault("HF_HOME", r"E:\JarvisCoreModels\audio\hf-cache")

AUDIO_DIR = Path(r"E:\JarvisCoreModels\audio")
PIPER_ONNX = AUDIO_DIR / "piper" / "tr_TR-dfki-medium.onnx"
PIPER_CFG = AUDIO_DIR / "piper" / "tr_TR-dfki-medium.onnx.json"
WAV_OUT = AUDIO_DIR / "test_tts.wav"
WHISPER_MODEL = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"

TEXT = "Merhaba, ben JarvisCore. Yerel yapay zekâ çalışma ortamınızın ses yeteneğiyim."


def tts() -> int:
    from piper import PiperVoice
    voice = PiperVoice.load(str(PIPER_ONNX), config_path=str(PIPER_CFG))
    with wave.open(str(WAV_OUT), "wb") as wav:
        voice.synthesize_wav(TEXT, wav)
    print(f"TTS OK → {WAV_OUT} ({WAV_OUT.stat().st_size} bayt)")
    return 0


def stt() -> int:
    from faster_whisper import WhisperModel
    model = WhisperModel(WHISPER_MODEL, device="auto", compute_type="auto")
    segments, info = model.transcribe(str(WAV_OUT), language="tr")
    text = "".join(s.text for s in segments)
    print(f"STT OK [{info.language} {info.language_probability:.0%}] → {text.strip()}")
    return 0


def roundtrip() -> int:
    tts()
    return stt()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "roundtrip"
    sys.exit({"tts": tts, "stt": stt, "roundtrip": roundtrip}[cmd]())
