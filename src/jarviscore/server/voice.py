"""Sesli anons katmanı — app.py'den çıkarıldı (v2.1.10 bölünmesi).

_voice_say / _voice_brief / _reminder_sound burada yaşar; app
deyimlerine AppObjectProxy ile geç bağlanılır — import döngüsü yok,
testlerde app.* yeniden bağlanırsa vekil de onu görür.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path

from jarviscore.server._app_proxy import bind

bind(["journal", "media", "settings", "_tts_voice"], globals())

# Sesli anons tekrar koruması — aynı metin 10 dk'da bir, aynı etiket
# (reminder/brief/say) 60 sn'de bir çalınır. Tekrarlayan hatırlatma
# spam'ini keser; journal'a "atlandı" düşer.
_VOICE_RECENT: dict[str, float] = {}
_VOICE_SAME_TEXT_S = 600.0
_VOICE_TAG_GAP_S = 60.0


def voice_say(text: str, tag: str = "say") -> None:
    """Metni Piper TTS ile seslendirip arka planda oynatır."""
    try:
        short = re.sub(r"[#*`\[\]]", "", text)[:600]
        now = time.time()
        import hashlib
        sig = f"{tag}:{hashlib.md5(short.encode('utf-8', 'ignore')).hexdigest()}"
        if now - _VOICE_RECENT.get(sig, 0.0) < _VOICE_SAME_TEXT_S:
            journal.append("media", f"Sesli {tag} atlandı (aynı metin)",
                           data={"tag": tag, "text": short[:80]})
            return
        gsig = f"__tag__{tag}"
        if now - _VOICE_RECENT.get(gsig, 0.0) < _VOICE_TAG_GAP_S:
            journal.append("media", f"Sesli {tag} atlandı (sık)",
                           data={"tag": tag, "text": short[:80]})
            return
        _VOICE_RECENT[sig] = now
        _VOICE_RECENT[gsig] = now
        # İstek anında journal'a düş — sesin kaynağını her zaman izlenebilir
        # kılar (geçmişte ses çalınıp journal'da iz yoktu). PID + arayan
        # fonksiyon eklendi: zombi süreç şüphesinde ayırt edici.
        try:
            import inspect
            caller = inspect.currentframe().f_back
            caller_name = (caller.f_code.co_name if caller else "?")
        except Exception:
            caller_name = "?"
        journal.append("media", f"Sesli {tag} istendi",
                       data={"tag": tag, "text": short[:120],
                             "pid": os.getpid(), "caller": caller_name})
        out = str(Path(r"E:\JarvisCoreModels\out")
                  / f"{tag}_{int(time.time())}.wav")
        res = media.synthesize(short, out_path=out, voice=_tts_voice())
        if res.get("ok") and Path(out).exists():
            subprocess.Popen(
                ["powershell", "-NoProfile", "-Command",
                 f"(New-Object Media.SoundPlayer '{out}').PlaySync()"],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            journal.append("media", f"Sesli {tag} oynatıldı",
                           data={"path": out})
    except Exception:
        pass


def voice_brief(text: str) -> None:
    """Brifingi Piper TTS ile seslendirip arka planda oynatır."""
    voice_say(text, "brief")


def reminder_sound(rem: dict) -> None:
    """Hatırlatma için anında bip + (ayar açıksa) sesli anons.

    Seslendirme arka plan thread'inde: TTS sentezi saniyeler sürebilir,
    scheduler döngüsünü bloklamamalı.
    """
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:
        pass
    try:
        if not settings.get("ui", "reminder_voice", True):
            return
    except Exception:
        return
    text = f"Hatırlatma: {rem.get('text', '')[:200]}"
    threading.Thread(target=voice_say, args=(text, "reminder"),
                     daemon=True).start()
