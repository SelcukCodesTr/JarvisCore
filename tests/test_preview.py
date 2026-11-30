"""Araç-önizleme üretici testleri — SSE preview payload'ları."""
from __future__ import annotations

import marjio.server.app  # noqa: F401 — önce app import edilmeli (döngüsel import)
from marjio.server.routes.chat._impl_preview import tool_preview


class TestWriteFilePreview:
    def test_existing_file_produces_diff(self, tmp_path):
        f = tmp_path / "a.py"
        f.write_text("satir1\nsatir2\n", encoding="utf-8")
        pv = tool_preview("write_file", {
            "tool": "write_file", "path": str(f),
            "content": "satir1\nsatir2 degisti\nsatir3\n"})
        assert pv and pv["kind"] == "diff"
        assert pv["is_new"] is False
        assert "-satir2" in pv["diff"]
        assert "+satir2 degisti" in pv["diff"]
        assert "+satir3" in pv["diff"]

    def test_new_file_marked(self, tmp_path):
        pv = tool_preview("write_file", {
            "tool": "write_file",
            "path": str(tmp_path / "yeni.txt"),
            "content": "merhaba\n"})
        assert pv and pv["is_new"] is True
        assert "+merhaba" in pv["diff"]

    def test_arguments_nested_accepted(self, tmp_path):
        pv = tool_preview("write_file", {
            "tool": "write_file",
            "path": str(tmp_path / "b.txt"),
            "arguments": {"content": "x\n"}})
        # path tepe seviyede, content arguments'ta — _g her ikisine bakar
        assert pv and pv["kind"] == "diff"


class TestOtherPreviews:
    def test_run_command(self):
        pv = tool_preview("run_command", {
            "tool": "run_command", "command": "pytest -q",
            "cwd": "C:\\proj"})
        assert pv["kind"] == "cmd"
        assert pv["command"] == "pytest -q"
        assert pv["cwd"] == "C:\\proj"

    def test_browser_act(self):
        pv = tool_preview("browser_act", {
            "tool": "browser_act", "url": "https://ornek.com",
            "arguments": {"action": "click", "selector": "#gonder"}})
        assert pv["kind"] == "browser"
        assert pv["url"] == "https://ornek.com"
        assert pv["action"] == "click"
        assert pv["selector"] == "#gonder"

    def test_edit_file_pseudo_diff(self):
        pv = tool_preview("edit_file", {
            "tool": "edit_file", "path": "C:\\x\\a.py",
            "old": "eski metin", "new": "yeni metin"})
        assert pv["kind"] == "diff" and pv["pseudo"] is True
        assert "- eski metin" in pv["diff"]
        assert "+ yeni metin" in pv["diff"]

    def test_delete_path(self):
        pv = tool_preview("delete_path", {
            "tool": "delete_path", "path": "C:\\gecici"})
        assert pv["kind"] == "file" and pv["note"] == "silinecek"

    def test_gmail_send(self):
        pv = tool_preview("gmail", {
            "tool": "gmail",
            "arguments": {"action": "send", "to": "a@b.com",
                          "subject": "Test"}})
        assert pv["kind"] == "send"
        assert pv["to"] == "a@b.com"
        assert pv["subject"] == "Test"

    def test_gmail_list_not_send(self):
        pv = tool_preview("gmail", {
            "tool": "gmail",
            "arguments": {"action": "list"}})
        assert pv["kind"] == "file"

    def test_unknown_tool_returns_none(self):
        assert tool_preview("list_dir", {"tool": "list_dir"}) is None
        assert tool_preview("", {}) is None

    def test_write_file_without_content_none(self):
        assert tool_preview("write_file", {
            "tool": "write_file", "path": "C:\\x"}) is None
