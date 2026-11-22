"""Sohbet motoru + ekip endpoint'leri.

impl kodu app.py global namespace'inde exec edilir — boylece bare
name cozumlemesi, `global` deyimleri ve test monkeypatch'leri
modulerlestirme oncesiyle birebir ayni calisir.
"""

from pathlib import Path

import jarviscore.server.app as _srv

_impl = Path(__file__).with_name("_impl.py")
exec(compile(_impl.read_text(encoding="utf-8"), str(_impl), "exec"),
     vars(_srv))
