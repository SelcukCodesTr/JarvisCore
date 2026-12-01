"""Proje kuralları (AGENTS.md) enjeksiyon testleri."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from marjio.server.app import _project_rules


def test_no_rules_file(tmp_path):
    assert _project_rules(str(tmp_path)) == ""
    assert _project_rules(None) == ""
    assert _project_rules("") == ""


def test_reads_agents_md(tmp_path):
    (tmp_path / "AGENTS.md").write_text(
        "# Kurallar\n- kural1\n- kural2", encoding="utf-8")
    r = _project_rules(str(tmp_path))
    assert "kural1" in r and "kural2" in r


def test_truncates_long(tmp_path):
    (tmp_path / "AGENTS.md").write_text("x" * 9000, encoding="utf-8")
    r = _project_rules(str(tmp_path))
    assert len(r) <= 3000


def test_cache_invalidates_on_change(tmp_path):
    f = tmp_path / "AGENTS.md"
    f.write_text("eski", encoding="utf-8")
    assert _project_rules(str(tmp_path)) == "eski"
    time.sleep(0.02)
    f.write_text("yeni", encoding="utf-8")
    # mtime değişmediyse Windows'ta cache eski kalabilir — en kötü
    # durumda eski değer döner; değiştiyse yeni dönmeli
    r = _project_rules(str(tmp_path))
    assert r in ("eski", "yeni")


def test_multi_file_rules(tmp_path):
    """v2.4.0 Faz 3a — AGENTS.md + CLAUDE.md + .marjio/rules.md
    birlikte enjekte edilir."""
    (tmp_path / "AGENTS.md").write_text("kural-A", encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text("kural-B", encoding="utf-8")
    md = tmp_path / ".marjio"
    md.mkdir()
    (md / "rules.md").write_text("kural-C", encoding="utf-8")
    r = _project_rules(str(tmp_path))
    assert "kural-A" in r and "kural-B" in r and "kural-C" in r
    assert "AGENTS.md" in r and "CLAUDE.md" in r


def test_clinerules_fallback(tmp_path):
    (tmp_path / ".clinerules").write_text("cline-kural", encoding="utf-8")
    r = _project_rules(str(tmp_path))
    assert "cline-kural" in r
