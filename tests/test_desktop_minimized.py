"""desktop.py — system.start_minimized ayar okuyucusu."""


def test_start_minimized_reads_settings(tmp_path, monkeypatch):
    import marjio.desktop as dt
    (tmp_path / "data").mkdir()
    sf = tmp_path / "data" / "settings.json"
    sf.write_text('{"system": {"start_minimized": true}}',
                  encoding="utf-8")
    monkeypatch.setattr(dt, "ROOT", tmp_path)
    assert dt._start_minimized() is True

    sf.write_text('{"system": {"start_minimized": false}}',
                  encoding="utf-8")
    assert dt._start_minimized() is False

    sf.write_text("{}", encoding="utf-8")
    assert dt._start_minimized() is False

    sf.write_text("bozuk json{{{", encoding="utf-8")
    assert dt._start_minimized() is False   # hata → görünür başlat

    sf.unlink()
    assert dt._start_minimized() is False
