"""Secret maskeleme testleri."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarviscore.core.redact import mask, mask_obj
from jarviscore.core.journal import Journal


def test_masks_api_key():
    s = 'config: api_key = "sk-abcdefghijklmnop1234"'
    out = mask(s)
    assert "sk-abcdefghijklmnop1234" not in out
    assert "***" in out


def test_masks_github_token():
    out = mask("token ghp_" + "a" * 30)
    assert "ghp_" not in out or "ghp_***" in out


def test_masks_aws_key():
    out = mask("aws AKIAIOSFODNN7EXAMPLE")
    assert "AKIAIOSFODNN7EXAMPLE" not in out


def test_masks_url_password():
    out = mask("https://user:secret123@host.com/x")
    assert "secret123" not in out


def test_preserves_normal_text():
    s = "token sayısı 42 ve api_key alanı"
    out = mask(s)
    assert "token sayısı 42" in out


def test_mask_obj_recursive():
    d = {"a": "api_key=abcdef123456", "b": ["ghp_" + "x" * 25, 3]}
    out = mask_obj(d)
    assert "abcdef123456" not in str(out)
    assert out["b"][1] == 3


def test_journal_masks_summary(tmp_path):
    j = Journal(tmp_path / "j.jsonl")
    j.append("tool", "api_key=supersecretvalue123",
             data={"k": "token=abc123456789"})
    line = (tmp_path / "j.jsonl").read_text(encoding="utf-8")
    assert "supersecretvalue123" not in line
    assert "abc123456789" not in line
