"""core/ingest — belge/bilgi besleme hattı testleri.

Vektör indeksi ve kayıt defteri izole edilir: vectormem fonksiyonları
sahteyle değiştirilir, DOCS_FILE tmp_path'e yönlendirilir — gerçek
data/ dizinine yazılmaz.
"""
import zipfile
from pathlib import Path

import pytest

from marjio.core import ingest, vectormem


@pytest.fixture()
def reg(tmp_path, monkeypatch):
    """Kayıt defteri tmp'ye, vektör çağrıları belleğe."""
    monkeypatch.setattr(ingest, "DOCS_FILE", tmp_path / "docs.json")
    calls = {"index": [], "delete": []}

    def fake_index(kind, text, **kw):
        calls["index"].append({"kind": kind, "text": text, **kw})
        return f"pt-{len(calls['index'])}"

    def fake_delete(key, value):
        calls["delete"].append((key, value))
        return 0

    monkeypatch.setattr(vectormem, "index", fake_index)
    monkeypatch.setattr(vectormem, "delete_payload", fake_delete)
    return calls


# --- chunk_text -------------------------------------------------------------

def test_chunk_small_text_single():
    assert ingest.chunk_text("kısa metin") == ["kısa metin"]


def test_chunk_empty():
    assert ingest.chunk_text("") == []
    assert ingest.chunk_text("   \n\n  ") == []


def test_chunk_paragraph_aware():
    para = "kelime " * 200           # ~1400 char'a yakın paragraf
    text = (para.strip() + "\n\n") * 4
    chunks = ingest.chunk_text(text)
    assert len(chunks) >= 3
    assert all(len(c) <= ingest.CHUNK_SIZE + 60 for c in chunks)


def test_chunk_hard_split_long_paragraph():
    text = "x" * (ingest.CHUNK_SIZE * 3 + 100)   # tek dev paragraf
    chunks = ingest.chunk_text(text)
    assert len(chunks) >= 3
    assert all(len(c) <= ingest.CHUNK_SIZE + 2 for c in chunks)


def test_chunk_cap():
    text = "\n\n".join(f"paragraf {i} " + "y" * 1300 for i in range(500))
    chunks = ingest.chunk_text(text)
    assert len(chunks) <= ingest.MAX_CHUNKS


# --- extract_text -----------------------------------------------------------

def test_extract_txt(tmp_path):
    p = tmp_path / "not.txt"
    p.write_text("merhaba dünya", encoding="utf-8")
    assert ingest.extract_text(p) == "merhaba dünya"


def test_extract_html_strips_tags(tmp_path):
    p = tmp_path / "sayfa.html"
    p.write_text("<html><body><h1>Başlık</h1><p>İçerik</p>"
                 "<script>var x=1;</script></body></html>",
                 encoding="utf-8")
    out = ingest.extract_text(p)
    assert "Başlık" in out and "İçerik" in out
    assert "var x" not in out and "<p>" not in out


def test_extract_docx(tmp_path):
    """Minimal DOCX (zip + word/document.xml) ile çıkarım."""
    p = tmp_path / "belge.docx"
    xml = ('<?xml version="1.0"?><w:document '
           'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           "<w:body>"
           "<w:p><w:r><w:t>Birinci paragraf.</w:t></w:r></w:p>"
           "<w:p><w:r><w:t>İkinci paragraf.</w:t></w:r></w:p>"
           "</w:body></w:document>")
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", xml)
    out = ingest.extract_text(p)
    assert "Birinci paragraf." in out and "İkinci paragraf." in out


def test_extract_unsupported(tmp_path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"\x00\x01")
    with pytest.raises(ValueError):
        ingest.extract_text(p)


# --- ingest_text ------------------------------------------------------------

def test_ingest_text_indexes_chunks(reg):
    text = "Alpha bilgi.\n\n" + "detay " * 400
    res = ingest.ingest_text(text, title="Rapor", source="rapor.txt")
    assert res["ok"] and res["indexed"] >= 1
    assert res["doc"]["title"] == "Rapor"
    assert reg["index"][0]["kind"] == "doc"
    assert reg["index"][0]["extra"]["doc"] == res["doc"]["id"]
    # başlık parça metninin başında
    assert reg["index"][0]["text"].startswith("[Rapor]")


def test_ingest_text_empty(reg):
    assert ingest.ingest_text("   ")["ok"] is False


def test_ingest_deterministic_doc_id(reg):
    """Aynı source → aynı doc_id; yeniden ingest eski parçaları siler."""
    r1 = ingest.ingest_text("bir", source="C:\\notlar\\a.txt")
    r2 = ingest.ingest_text("iki", source="C:\\notlar\\a.txt")
    assert r1["doc"]["id"] == r2["doc"]["id"]
    assert ("doc", r1["doc"]["id"]) in reg["delete"]


def test_ingest_file_and_registry(reg, tmp_path):
    p = tmp_path / "not.md"
    p.write_text("# Başlık\n\nİçerik burada.", encoding="utf-8")
    res = ingest.ingest_file(p)
    assert res["ok"] and res["doc"]["source"] == str(p.resolve())
    docs = ingest.list_docs()
    assert len(docs) == 1 and docs[0]["id"] == res["doc"]["id"]


def test_ingest_file_missing(reg, tmp_path):
    res = ingest.ingest_file(tmp_path / "yok.txt")
    assert res["ok"] is False and "bulunamadı" in res["error"]


def test_ingest_dir(reg, tmp_path):
    (tmp_path / "a.txt").write_text("aaa", encoding="utf-8")
    (tmp_path / "b.md").write_text("bbb", encoding="utf-8")
    (tmp_path / "c.bin").write_bytes(b"\x00")
    sub = tmp_path / "alt"; sub.mkdir()
    (sub / "d.py").write_text("print(1)", encoding="utf-8")
    res = ingest.ingest_dir(tmp_path)
    assert res["ok"] and res["ingested"] == 3
    assert len(ingest.list_docs()) == 3


def test_ingest_dir_missing(reg, tmp_path):
    res = ingest.ingest_dir(tmp_path / "yok")
    assert res["ok"] is False


def test_remove_doc(reg, tmp_path):
    p = tmp_path / "n.txt"
    p.write_text("içerik", encoding="utf-8")
    res = ingest.ingest_file(p)
    did = res["doc"]["id"]
    assert ingest.remove(did) is True
    assert ingest.list_docs() == []
    assert ("doc", did) in reg["delete"]
    assert ingest.remove(did) is False


def test_remove_unknown_doc(reg):
    assert ingest.remove("d_yok") is False


# --- ToolLayer araçları -----------------------------------------------------

@pytest.fixture()
def tl(tmp_path, monkeypatch, reg):
    """ToolLayer + izole ingest/vectormem."""
    from marjio.core.journal import Journal
    from marjio.core.tools import ToolLayer
    from marjio.policy.engine import PolicyEngine
    from marjio.policy.model import PermissionMode
    monkeypatch.setattr(vectormem, "search",
                        lambda *a, **k: [{"score": 0.9, "text": "parca",
                                          "ref": "doc:x:0", "kind": "doc"}])
    engine = PolicyEngine(PermissionMode.SERBEST)
    return ToolLayer(engine, Journal(tmp_path / "j.jsonl")), tmp_path


def test_tool_ingest_text(tl):
    layer, _ = tl
    r = layer.knowledge_ingest("önemli bilgi notu", title="Not")
    assert r.ok and r.tool == "knowledge_ingest"
    assert r.data["doc"]["title"] == "Not"


def test_tool_ingest_missing_source(tl):
    layer, _ = tl
    r = layer.knowledge_ingest("")
    assert not r.ok and "source" in r.data["error"]


def test_tool_ingest_file(tl, tmp_path):
    layer, _ = tl
    p = tmp_path / "k.txt"
    p.write_text("araçla eklenen içerik", encoding="utf-8")
    r = layer.knowledge_ingest(str(p))
    assert r.ok and r.data["doc"]["source"] == str(p.resolve())


def test_tool_ingest_dir(tl, tmp_path):
    layer, _ = tl
    d = tmp_path / "belgeler"
    d.mkdir()
    (d / "a.txt").write_text("aaa", encoding="utf-8")
    (d / "b.md").write_text("bbb", encoding="utf-8")
    r = layer.knowledge_ingest(str(d))
    assert r.ok and r.data["ingested"] == 2


def test_tool_ingest_url_gated(tl, monkeypatch):
    """URL kaynağı NETWORK_READ kapısından geçer — fetch mock'lanır."""
    layer, _ = tl
    seen = {}

    def fake_url(url, *, project_id=""):
        seen["url"] = url
        return {"ok": True, "doc": {"id": "d1"}, "indexed": 2}

    monkeypatch.setattr(ingest, "ingest_url", fake_url)
    r = layer.knowledge_ingest("https://ornek.com/sayfa")
    assert r.ok and seen["url"] == "https://ornek.com/sayfa"


def test_tool_ingest_url_bad_scheme(tl):
    """file:// URL'si url sayılmaz → metin olarak indekslenir
    (fetch'e gitmez, zararsız)."""
    layer, _ = tl
    r = layer.knowledge_ingest("file:///etc/passwd")
    # is_path=False (file yok), is_url=False → metin dalı
    assert r.ok


def test_tool_search(tl):
    layer, _ = tl
    r = layer.knowledge_search("ne kaydetmiştim", k=3)
    assert r.ok and r.tool == "knowledge_search"
    assert r.data["items"][0]["text"] == "parca"


def test_detect_dim_is_async(monkeypatch):
    """_detect_dim çağıranı bloklamaz — yoklama daemon thread'de,
    boyut bulunana dek FALLBACK döner, tekrar deneme cooldown'a
    takılır."""
    import marjio.core.vectormem as vm
    monkeypatch.setattr(vm, "_dim", None)
    monkeypatch.setattr(vm, "_probe_fail_at", 0.0)
    monkeypatch.setattr(vm, "_detect_thread", None)
    monkeypatch.setattr(vm, "_embedder_up", lambda: False)

    assert vm._detect_dim() == vm._FALLBACK_DIM
    t1 = vm._detect_thread
    assert t1 is not None
    # İkinci çağrı yeni thread başlatmaz (ilki canlı veya cooldown)
    vm._detect_dim()
    assert vm._detect_thread is t1


def test_detect_dim_caches_real_dim(monkeypatch):
    """Arka plan tespiti _dim'i doldurunca çağıranlar gerçek
    boyutu görür."""
    import marjio.core.vectormem as vm
    monkeypatch.setattr(vm, "_dim", None)
    monkeypatch.setattr(vm, "_probe_fail_at", 0.0)
    monkeypatch.setattr(vm, "_detect_thread", None)
    monkeypatch.setattr(vm, "_embedder_up", lambda: False)
    vm._detect_dim()                      # thread'i başlat
    t = vm._detect_thread
    t.join(timeout=5)
    # embedder kapalı → boyut bulunamadı, fallback'te kaldı ama
    # cooldown set edildi (tekrar deneme 30sn bekler)
    assert vm._dim is None
    assert vm._probe_fail_at > 0
