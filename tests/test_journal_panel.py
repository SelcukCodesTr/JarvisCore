"""İşlem günlüğü paneli paketi — tail() sondan-okuma + before/since
imleçleri, /api/journal?before_ts sayfalaması, stats recent_errors
son-10 düzeltmesi ve 30sn önbellek."""
import json
import time

import pytest
from fastapi.testclient import TestClient

import marjio.server.app as srv
from marjio.server.app import app
from marjio.core.journal import Journal
from marjio.core.settings import SettingsStore


@pytest.fixture
def jtmp(tmp_path):
    return Journal(tmp_path / "journal.jsonl")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("marjio.server.app.DATA", tmp_path)
    from marjio.core.journal import Journal as J
    monkeypatch.setattr(srv, "journal", J(tmp_path / "journal.jsonl"))
    monkeypatch.setattr(srv, "settings",
                        SettingsStore(tmp_path / "settings.json"))
    return TestClient(app)


def _write_lines(path, entries):
    with open(path, "a", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def _mk(ts, kind="chat", summary="kayıt", **data):
    return {"ts": ts, "kind": kind, "actor": "marjio",
            "summary": summary, "data": data,
            "entry_id": f"e{ts}-{kind}-{summary[:6]}"}


class TestTailReverse:
    def test_last_n_oldest_to_newest(self, jtmp):
        base = time.time() - 1000
        for i in range(50):
            jtmp.append("chat", f"msg-{i}")
        out = jtmp.tail(10)
        assert len(out) == 10
        # dosya sırası: eskiden yeniye — son 10'un ilki 40. kayıt
        assert out[0]["summary"] == "msg-40"
        assert out[-1]["summary"] == "msg-49"
        assert all(out[i]["ts"] <= out[i + 1]["ts"] for i in range(9))

    def test_multibyte_and_chunk_boundary(self, tmp_path):
        # 64KB chunk sınırını aşan + UTF-8 dolu satırlar
        p = tmp_path / "j.jsonl"
        j = Journal(p)
        pad = "şğüöçıİ" * 200
        for i in range(300):
            j.append("chat", f"{pad} kayıt-{i}")
        out = j.tail(5)
        assert len(out) == 5
        assert out[-1]["summary"].endswith("kayıt-299")
        assert "şğüöçıİ" in out[-1]["summary"]

    def test_no_trailing_newline(self, tmp_path):
        p = tmp_path / "j.jsonl"
        j = Journal(p)
        j.append("chat", "son-satır")
        with open(p, "ab") as f:      # newline'sız kuyruk satırı
            f.write(json.dumps(_mk(time.time(), summary="kuyruk"),
                               ensure_ascii=False).encode("utf-8"))
        out = j.tail(1)
        assert out[0]["summary"] == "kuyruk"

    def test_before_pagination(self, tmp_path):
        p = tmp_path / "j.jsonl"
        j = Journal(p)
        base = 1000.0
        entries = [_mk(base + i, summary=f"k{i}") for i in range(10)]
        _write_lines(p, entries)
        # en yeni 4
        newest = j.tail(4)
        assert [e["summary"] for e in newest] == ["k6", "k7", "k8", "k9"]
        # before = en eskisinin ts'i → bir öncesi 4
        oldest_ts = newest[0]["ts"]
        older = j.tail(4, before=oldest_ts)
        assert [e["summary"] for e in older] == ["k2", "k3", "k4", "k5"]
        # birleşim sıralı ve çakışmasız
        assert older[-1]["ts"] < newest[0]["ts"]

    def test_since_stops_early(self, tmp_path):
        p = tmp_path / "j.jsonl"
        j = Journal(p)
        base = time.time() - 5000
        _write_lines(p, [_mk(base + i * 100, summary=f"eski-{i}")
                         for i in range(5)]
                    + [_mk(base + 5000 + i, summary=f"yeni-{i}")
                       for i in range(3)])
        out = j.tail(100, since=base + 4000)
        assert [e["summary"] for e in out] == ["yeni-0", "yeni-1", "yeni-2"]

    def test_corrupt_lines_skipped(self, tmp_path):
        p = tmp_path / "j.jsonl"
        j = Journal(p)
        j.append("chat", "sağlam-1")
        with open(p, "a", encoding="utf-8") as f:
            f.write("{bozuk json\n")
            f.write("   \n")
        j.append("chat", "sağlam-2")
        out = j.tail(10)
        assert [e["summary"] for e in out] == ["sağlam-1", "sağlam-2"]


class TestJournalApiPagination:
    def test_before_ts_endpoint(self, client):
        base = time.time() - 2000
        for i in range(10):
            srv.journal.append("chat", f"api-{i}")
        r1 = client.get("/api/journal?limit=4")
        assert r1.status_code == 200
        e1 = r1.json()["entries"]
        assert len(e1) == 4
        ts = e1[0]["ts"]
        r2 = client.get(f"/api/journal?limit=4&before_ts={ts}")
        e2 = r2.json()["entries"]
        assert e2 and all(e["ts"] < ts for e in e2)
        # çakışma yok
        ids1 = {e["entry_id"] for e in e1}
        assert not ({e["entry_id"] for e in e2} & ids1)


class TestStatsFixes:
    def _reset_cache(self):
        from marjio.server.routes import system as sysr
        sysr._JSTATS_CACHE.update({"t": 0.0, "key": None, "data": None})

    def test_recent_errors_are_last_10(self, client):
        self._reset_cache()
        now = time.time()
        for i in range(15):
            srv.journal.append(
                "chat", f"kritik hata #{i:02d} patladı",
                data={"n": i})
        srv.journal.append("chat", time.time() and "temiz kayıt")
        r = client.get("/api/journal/stats?hours=1")
        errs = r.json()["recent_errors"]
        assert len(errs) == 10
        # eskiden yeniye: ilki 6. hata, sonuncusu 15. hata
        assert "hata #05" in errs[0]["summary"]
        assert "hata #14" in errs[-1]["summary"]

    def test_stats_cache_hit_and_expiry(self, client, monkeypatch):
        self._reset_cache()
        from marjio.server.routes import system as sysr
        calls = {"n": 0}
        real = srv.journal.iter_all

        def counting():
            calls["n"] += 1
            return real()

        monkeypatch.setattr(srv.journal, "iter_all", counting)
        r1 = client.get("/api/journal/stats?hours=1")
        assert r1.status_code == 200
        n1 = calls["n"]
        assert n1 >= 1
        # ikinci çağrı — önbellekten, iter_all tekrar çalışmaz
        client.get("/api/journal/stats?hours=1")
        assert calls["n"] == n1
        # süre dolunca tekrar tarar
        sysr._JSTATS_CACHE["t"] = 0.0
        client.get("/api/journal/stats?hours=1")
        assert calls["n"] > n1
