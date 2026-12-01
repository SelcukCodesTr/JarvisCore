"""SKILL.md paket yükleyici testleri — Faz 20."""

import pytest

from marjio.core import skillpacks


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

    def test_manifest_v2_parsed(self, packs_dir):
        import json
        p = _write_pack(packs_dir, "mani-pack",
                        "name: mani-pack\ndescription: manifestli\n"
                        "triggers: mani")
        (p / "manifest.json").write_text(json.dumps({
            "kind": "tool-pack",
            "capabilities": ["dosya yazma", "test koşma"],
            "tools": ["write_file", "run_command"],
            "version": "1.2", "homepage": "https://ornek.com"}),
            encoding="utf-8")
        skillpacks.list_packs(refresh=True)
        pk = next(x for x in skillpacks.list_packs()
                  if x["name"] == "mani-pack")
        man = pk["manifest"]
        assert man["kind"] == "tool-pack"
        assert man["capabilities"] == ["dosya yazma", "test koşma"]
        assert man["tools"] == ["write_file", "run_command"]
        assert man["version"] == "1.2"

    def test_manifest_absent_and_broken(self, packs_dir):
        _write_pack(packs_dir, "no-mani",
                    "name: no-mani\ndescription: manifestsiz\n"
                    "triggers: nomani")
        p2 = _write_pack(packs_dir, "bad-mani",
                         "name: bad-mani\ndescription: bozuk\n"
                         "triggers: badmani")
        (p2 / "manifest.json").write_text("{bozuk json", encoding="utf-8")
        skillpacks.list_packs(refresh=True)
        packs = {x["name"]: x for x in skillpacks.list_packs()}
        assert "manifest" not in packs["no-mani"]
        assert "manifest" not in packs["bad-mani"]  # bozuk → sessizce atla


class TestMultiSignalSelection:
    """v2.4.0 Faz 3b — domain (proje stack'i) ikinci sinyal."""

    def _pack(self, packs_dir, name, doms="", trig="pytest"):
        front = f"name: {name}\ndescription: {name} desc\n" \
                f"triggers: {trig}"
        if doms:
            front += f"\ndomains: {doms}"
        return _write_pack(packs_dir, name, front)

    def test_detect_stack_domains_python(self, tmp_path):
        for i in range(4):
            (tmp_path / f"m{i}.py").write_text("x", encoding="utf-8")
        (tmp_path / "app.js").write_text("x", encoding="utf-8")
        doms = skillpacks.detect_stack_domains(str(tmp_path))
        assert "python" in doms

    def test_detect_stack_skips_node_modules(self, tmp_path):
        nm = tmp_path / "node_modules" / "pkg"
        nm.mkdir(parents=True)
        for i in range(10):
            (nm / f"f{i}.js").write_text("x", encoding="utf-8")
        for i in range(3):
            (tmp_path / f"m{i}.py").write_text("x", encoding="utf-8")
        doms = skillpacks.detect_stack_domains(str(tmp_path))
        assert "javascript" not in doms
        assert "python" in doms

    def test_domain_bonus_selects_pack(self, packs_dir):
        self._pack(packs_dir, "py-pack", doms="python")
        skillpacks.list_packs(refresh=True)
        sel = []
        txt = skillpacks.instructions_for(
            "ornek bir sey", domains={"python"}, sel_out=sel)
        # domain tek basina secmez (skor 2 < 3) — tetikleyici sart
        assert "py-pack" not in sel
        sel2 = []
        skillpacks.instructions_for(
            "pytest yaz", domains={"python"}, sel_out=sel2)
        assert "py-pack" in sel2

    def test_sel_out_records_names(self, packs_dir):
        self._pack(packs_dir, "t-p", trig="alpha, beta")
        skillpacks.list_packs(refresh=True)
        sel = []
        skillpacks.instructions_for("alpha geciyor", sel_out=sel)
        assert "t-p" in sel

    def test_domain_from_manifest(self, packs_dir):
        p = self._pack(packs_dir, "mani-dom", trig="gamma")
        (p / "manifest.json").write_text(
            '{"domains": ["frontend"]}', encoding="utf-8")
        skillpacks.list_packs(refresh=True)
        pk = next(x for x in skillpacks.list_packs()
                  if x["name"] == "mani-dom")
        assert "frontend" in pk["domains"]

    def test_project_pack_blocks(self, tmp_path):
        pd = tmp_path / ".marjio" / "packs" / "proje-kural"
        pd.mkdir(parents=True)
        (pd / "SKILL.md").write_text(
            "---\nname: proje-kural\ndescription: x\n---\n"
            "HER ZAMAN SU KURALI UYGULA", encoding="utf-8")
        out = skillpacks.project_pack_blocks(str(tmp_path))
        assert "proje:proje-kural" in out
        assert "HER ZAMAN" in out
        assert skillpacks.project_pack_blocks("") == ""
        assert skillpacks.project_pack_blocks(str(tmp_path / "yok")) == ""
