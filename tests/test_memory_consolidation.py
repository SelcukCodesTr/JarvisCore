"""MemoryConsolidator unit testleri."""
from jarviscore.core.memory import MemoryStore
from jarviscore.core.memory_consolidation import MemoryConsolidator


def _store(tmp_path):
    return MemoryStore(tmp_path / "memory.json")


def test_stats_counts_kinds(tmp_path):
    s = _store(tmp_path)
    c = MemoryConsolidator(s)
    s.remember("P", "preference", "tr kod", confidence=0.9)
    s.remember("P", "decision", "yaptik", confidence=0.8)
    stats = c.stats()
    assert stats["total"] == 2
    assert stats["kinds"]["preference"] == 1
    assert stats["kinds"]["decision"] == 1


def test_consolidate_writes_summary(tmp_path):
    s = _store(tmp_path)
    c = MemoryConsolidator(s)
    s.remember("P", "preference", "kod stili tr", confidence=0.9)
    out = c.consolidate(journal=False)
    assert out["total_entries"] >= 1
    assert "last_run" in out


def test_prune_stale_removes_old_low_conf(tmp_path):
    s = _store(tmp_path)
    c = MemoryConsolidator(s)
    e = s.remember("P", "note", "eski", confidence=0.01)
    # ts'yi 365+ gün öncesine set et
    import time
    d = s._load()
    for x in d["entries"]:
        if x["id"] == e["id"]:
            x["ts"] = time.time() - 370 * 86400
    s._save(d)
    removed = c._prune_stale(s.recall())
    assert e["id"] in removed
    assert c.consolidate(journal=False)


def test_merge_semantic_identical(tmp_path):
    s = _store(tmp_path)
    c = MemoryConsolidator(s)
    e1 = s.remember("P", "preference", "kod stili tr", confidence=0.9, source="user")
    e2 = s.remember("P", "preference", "kod stili tr", confidence=0.8, source="user")
    # cos_sim 1.0 > 0.93 — versiyonel hash ile aynı id? tam duplicate olabilir;
    # embeds dolaylıson — fake embed: aynı yazı -> aynı vektör
    def embed(t):
        return [1.0, 0.0, 0.0]
    removed = c._merge_semantic(s.recall(), embed)
    assert any(r in (e1["id"], e2["id"]) for r in removed) or removed


def test_journal_file_written(tmp_path, monkeypatch):
    from jarviscore.core import memory_consolidation as mc
    monkeypatch.setattr(mc, "EVENTS_FILE", tmp_path / "events.jsonl")
    monkeypatch.setattr(mc, "SUMMARY_FILE", tmp_path / "summary.json")
    s = _store(tmp_path)
    c = MemoryConsolidator(s)
    c.consolidate()
    assert (tmp_path / "summary.json").exists()
    assert (tmp_path / "events.jsonl").exists()
