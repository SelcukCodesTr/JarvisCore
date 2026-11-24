"""R3 — mutlak yazma yolu koruması (_write_guard) testleri.

Modelin kullanıcı tarafından verilmeyen sürücü/kök uydurmasını
mekanik olarak engeller (örn. E:\\dosya.md vakası).
"""

import os

import jarviscore.server.app as srv  # noqa: F401 — önce app import
from jarviscore.server.routes.chat import _impl


def test_blocks_unknown_absolute_path():
    msg = _impl._write_guard(r"E:\uydurma-xyz-123\f.txt", None,
                             "bir dosya yaz")
    assert msg and "PATH GUARD" in msg


def test_allows_user_provided_path():
    p = r"E:\uydurma-xyz-123\f.txt"
    assert _impl._write_guard(p, None, f"şuraya yaz: {p}") is None


def test_allows_relative_path():
    assert _impl._write_guard("docs\\not.txt", None, "yaz") is None


def test_allows_under_home():
    p = os.path.join(os.path.expanduser("~"), "deneme-guard-x.txt")
    assert _impl._write_guard(p, None, "x") is None


def test_blocks_other_drive_not_under_roots():
    # D:\ kökü bilinen yazılabilir köklerin dışında
    msg = _impl._write_guard(r"D:\rastgele-klasor\f.txt", None, "yaz")
    assert msg and "PATH GUARD" in msg


def test_dispatch_returns_guard_reply():
    out = _impl._dispatch_intent(
        {"tool": "write_file",
         "path": r"E:\uydurma-xyz-123\f.txt", "content": "x"},
        None, user_text="bir dosya yaz")
    assert "PATH GUARD" in out["reply"]
