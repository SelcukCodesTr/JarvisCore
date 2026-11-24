"""Saf runreport yardımcılarının testleri — hiçbir disk yazımı yok."""

from jarviscore.core.runreport import (
    ToolStep,
    build_result_report,
    build_timeline,
    format_duration,
    make_step,
    step_label,
    to_card_html,
)


class TestLabelsAndDuration:
    def test_step_label_mapping(self):
        assert step_label("file_read") == "Dosya okundu"
        assert step_label("cmd") == "Komut çalıştırıldı"
        assert step_label("web_search") == "Web araması"
        assert step_label("") == "Adım"
        assert step_label("custom_tool") == "Custom tool"

    def test_format_duration(self):
        assert format_duration(None) == "—"
        assert format_duration(250) == "250 ms"
        assert format_duration(1500) == "1,5 sn"
        assert format_duration(65_000) == "1 dk 5 sn"
        assert format_duration("abc") == "—"

    def test_toolstep_contract(self):
        s = ToolStep(tool="cmd")
        d = s.to_dict()
        assert set(d) == {"tool", "label", "status", "started_ts",
                          "ended_ts", "duration_ms", "detail"}
        assert d["status"] == "done"


class TestBuildTimeline:
    def test_duration_derivation_from_events(self):
        run = {
            "id": "r1", "status": "done",
            "progress": [
                {"tool": "file_read", "out": "ok", "round": 1, "ts": 100.0},
            ],
        }
        events = [
            {"tool": "cmd", "label": "Özel", "status": "done",
             "started_ts": 100.0, "ended_ts": 102.5, "detail": "ls"},
            {"tool": "web_search", "started_ts": 103.0,
             "ended_ts": 103.2, "detail": "x"},
        ]
        tl = build_timeline(run, events)
        assert tl["run_id"] == "r1"
        assert len(tl["steps"]) == 3
        assert tl["steps"][0]["tool"] == "file_read"
        assert tl["steps"][0]["label"] == "Dosya okundu"
        assert tl["steps"][0]["duration_ms"] is None  # tek ts → süre yok
        assert tl["steps"][1]["label"] == "Özel"
        assert tl["steps"][1]["duration_ms"] == 2500.0
        assert tl["steps"][1]["detail"] == "ls"
        assert tl["n"] == 3
        assert tl["elapsed_ms"] == 2700
        assert tl["totals"] == {"n": 3, "elapsed_ms": 2700}

    def test_alternate_timestamp_keys_and_status_flags(self):
        step = make_step({"tool": "file_edit", "start": 5.0, "end": 5.1,
                          "cancelled": True, "out": "yarım"})
        assert step["duration_ms"] == 100.0
        assert step["status"] == "cancelled"
        assert step["label"] == "Dosya düzenlendi"
        assert step["detail"] == "yarım"

    def test_malformed_records_are_graceful(self):
        assert build_timeline(None)["n"] == 0
        assert build_timeline("bozuk")["steps"] == []
        assert build_timeline({"progress": "liste değil"})["n"] == 0
        tl = build_timeline({"progress": [None, 42, "x", {"tool": "cmd"}]},
                            events="liste değil")
        assert len(tl["steps"]) == 4
        assert all(isinstance(s, dict) for s in tl["steps"])
        # bozuk zaman damgaları süre üretmez
        bad = make_step({"tool": "x", "started_ts": "abc",
                         "ended_ts": None, "duration_ms": -5})
        assert bad["started_ts"] is None
        assert bad["duration_ms"] == 0.0

    def test_reversed_timestamps_do_not_produce_negative_duration(self):
        step = make_step({"tool": "x", "started_ts": 10.0, "ended_ts": 9.0})
        assert step["duration_ms"] == 0.0


class TestBuildResultReport:
    def test_aggregation_and_dedupe(self):
        events = [
            {"kind": "file_change", "tool": "file_write",
             "data": {"changed_files": ["a.py", "b.py"]}},
            {"kind": "file_change", "tool": "file_edit",
             "data": {"changed_files": ["a.py", "c.py"]}},
            {"kind": "test_run", "tool": "pytest",
             "data": {"test_count": 12}},
            {"kind": "test_run", "tool": "pytest"},
            {"kind": "warning", "summary": "dikkat"},
            {"kind": "websearch", "tool": "web_search",
             "data": {"sources": ["u1", "u2", "u3"]}},
            "bozuk kayıt",
        ]
        r = build_result_report(events)
        assert r["files"] == 3
        assert r["changed_files"] == ["a.py", "b.py", "c.py"]
        assert r["tests"] == 13
        assert r["warnings"] == 1
        assert r["sources"] == 3
        assert r["tools"] == 4  # file_write, file_edit, pytest, web_search
        assert r["text"] == "✅ 3 dosya · 13 test · 1 uyarı"
        assert r["undo_available"] is True

    def test_stats_override(self):
        r = build_result_report([], stats={"files": 2, "tests": 5,
                                           "warnings": 0, "tools": 3,
                                           "changed_files": ["x.py", "x.py"],
                                           "undo_available": False})
        assert (r["files"], r["tests"], r["warnings"], r["tools"]) == (2, 5, 0, 3)
        assert r["changed_files"] == ["x.py"]
        assert r["undo_available"] is False

    def test_empty_report(self):
        r = build_result_report(None)
        assert r["files"] == 0
        assert r["undo_available"] is False
        assert r["text"] == "✅ 0 dosya · 0 test · 0 uyarı"


class TestCardHtml:
    def test_escapes_dynamic_content(self):
        report = build_result_report([
            {"kind": "file_change", "tool": "file_write",
             "data": {"changed_files": ["<script>alert(1)</script>.py",
                                        "a&b.py"]}},
        ], stats={"detail": "<img onerror='x'>"})
        html = to_card_html(report)
        assert "<script>" not in html
        assert "&lt;script&gt;" in html
        assert "a&amp;b.py" in html
        assert "run-report" in html
        assert "✅" in html
