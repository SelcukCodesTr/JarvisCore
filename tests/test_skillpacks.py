"""SKILL.md paket yükleyici testleri — Faz 20."""

import pytest

from jarviscore.core import skillpacks


@pytest.fixture
def packs_dir(tmp_path, monkeypatch):
    d = tmp_path / "skillpacks"
    d.mkdir()
    monkeypatch.setattr(skillpacks, "PACKS_DIR", d)
    skillpacks.list_packs(refresh=True)
    return d


def _write_pack(d, name, front, body="içerik"):
    p = d / name
    p.mkdir(parents=True, exist_ok=True)
    (p / "SKILL.md").write_text(
        f"---\n{front}\n---\n{body}", encoding="utf-8")
    return p


class TestSkillpacks:
    def test_parse_and_match(self, packs_dir):
        _write_pack(packs_dir, "py-test",
                    "name: py-test\ndescription: pytest desenleri\n"
                    "triggers: pytest, test yaz")
        skillpacks.list_packs(refresh=True)
        m = skillpacks.match("pytest ile test yazalim")
        assert m and m["name"] == "py-test"

    def test_no_match(self, packs_dir):
        _write_pack(packs_dir, "py-test",
                    "name: py-test\ndescription: pytest\n"
                    "triggers: pytest")
        skillpacks.list_packs(refresh=True)
        assert skillpacks.match("hava nasil") is None

    def test_instructions_contain_body(self, packs_dir):
        _write_pack(packs_dir, "py-test",
                    "name: py-test\ndescription: pytest\n"
                    "triggers: pytest", body="OZEL-TALIMAT-123")
        skillpacks.list_packs(refresh=True)
        ins = skillpacks.instructions_for("pytest calistir")
        assert "OZEL-TALIMAT-123" in ins
        assert "politika" in ins  # uyarı notu eklenir

    def test_install_and_remove(self, packs_dir, tmp_path):
        src = tmp_path / "ext"
        src.mkdir()
        (src / "SKILL.md").write_text(
            "---\nname: harici-paket\ndescription: dis paket\n"
            "triggers: ozel-sozcu\n---\nbody",
            encoding="utf-8")
        res = skillpacks.install(src)
        assert res["ok"] and res["name"] == "harici-paket"
        assert skillpacks.match("ozel-sozcu geciyor") is not None
        assert skillpacks.remove("harici-paket") is True

    def test_install_rejects_missing(self, packs_dir, tmp_path):
        with pytest.raises(ValueError):
            skillpacks.install(tmp_path / "bos")

    def test_remove_path_traversal_safe(self, packs_dir):
        assert skillpacks.remove("..") is False
        assert skillpacks.remove("../../etc") is False

    def test_pack_from_skill(self, packs_dir):
        skill = {"id": "abc123", "key": "read_file|list_dir",
                 "tools": ["read_file", "list_dir"], "hits": 3,
                 "example_message": "src klasorundeki dosyalari listele",
                 "status": "approved"}
        res = skillpacks.pack_from_skill(skill)
        assert res["ok"] and res["name"].startswith("skill-")
        pk = skillpacks.match("dosyalari listele")
        assert pk is not None
        txt = (packs_dir / res["name"] / "SKILL.md").read_text(
            encoding="utf-8")
        assert "read_file" in txt and "araç" in txt.lower() or "arac" in txt

    def test_pack_from_skill_requires_tools(self, packs_dir):
        with pytest.raises(ValueError):
            skillpacks.pack_from_skill({"tools": [], "id": "x"})
