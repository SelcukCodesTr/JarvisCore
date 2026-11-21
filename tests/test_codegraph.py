"""Kod bağımlılık grafiği testleri."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarviscore.core import codegraph


def _mk(root: Path):
    (root / "a.py").write_text("import b\nfrom c import x\n", encoding="utf-8")
    (root / "b.py").write_text("import os\n", encoding="utf-8")
    (root / "c.py").write_text("y = 1\n", encoding="utf-8")
    (root / "pkg").mkdir()
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "d.py").write_text("from a import nothing\n",
                                      encoding="utf-8")


def test_build_graph(tmp_path):
    _mk(tmp_path)
    r = codegraph.build(tmp_path)
    assert r["ok"] and r["files"] == 5
    edges = {(e["from"], e["to"]) for e in r["edges"]}
    assert ("a.py", "b.py") in edges
    assert ("a.py", "c.py") in edges
    # stdlib 'os' kök dışı → kenar yok
    assert not any(e["to"] == "os" for e in r["edges"])
    # alt paketten kök modülüne mutlak import çözülür
    assert (str(Path("pkg") / "d.py"), "a.py") in edges or \
        ("pkg\\d.py", "a.py") in edges or \
        any(e["from"].endswith("d.py") and e["to"] == "a.py"
            for e in r["edges"])


def test_nonexistent_root(tmp_path):
    r = codegraph.build(tmp_path / "yok")
    assert r["ok"] is False


def test_syntax_error_tolerated(tmp_path):
    (tmp_path / "bozuk.py").write_text("def (:\n", encoding="utf-8")
    (tmp_path / "iyi.py").write_text("import bozuk\n", encoding="utf-8")
    r = codegraph.build(tmp_path)
    assert r["ok"] and r["files"] == 2


def test_dedup_edges(tmp_path):
    (tmp_path / "a.py").write_text("import b\nimport b\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("", encoding="utf-8")
    r = codegraph.build(tmp_path)
    assert len(r["edges"]) == 1
