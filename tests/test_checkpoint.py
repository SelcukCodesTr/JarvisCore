"""Git checkpoint testi — repo'suz yol ve temiz repo davranışı."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarviscore.server import app


def test_checkpoint_non_repo(tmp_path):
    r = app._checkpoint_reply(str(tmp_path))
    assert "backend" in r
    # git deposu değil → hata mesajı, commit yok
    assert "depo" in r["reply"].lower() or "erişilemedi" in r["reply"]


def test_checkpoint_clean_repo(tmp_path):
    import subprocess
    from jarviscore.core.tools import _git_exe
    g = _git_exe()
    if not g:
        return  # git yoksa atla
    for a in (["init"], ["config", "user.email", "t@t"],
              ["config", "user.name", "t"]):
        subprocess.run([g, "-C", str(tmp_path), *a],
                       capture_output=True)
    r = app._checkpoint_reply(str(tmp_path))
    assert "temiz" in r["reply"]
