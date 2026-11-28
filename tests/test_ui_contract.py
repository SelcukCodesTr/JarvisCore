"""UI DOM sözleşme testleri — JS ↔ HTML çapraz doğrulama.

Tarayıcısız statik analiz: her element/bölüm referansının karşılığı
olduğunu kanıtlar. Yakalanan bug sınıfı (hepsi yaşandı):
- rail'de olup SECTIONS'ta olmayan bölüm
- PAL_SECTIONS'ta olup SECTIONS'ta olmayan bölüm (isler bug'ı)
- silinen element id'sine kalan $("#id") referansı
- tanımlı ama hiç çağrılmayan render* fonksiyonu (renderTerminal)
"""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "src" / "marjio" / "web"
JS_DIR = WEB / "js"

HTML = (WEB / "index.html").read_text(encoding="utf-8")
JS_FILES = {p.name: p.read_text(encoding="utf-8")
            for p in sorted(JS_DIR.glob("*.js"))}
ALL_JS = "\n".join(JS_FILES.values())


def _ids_in_html() -> set[str]:
    return set(re.findall(r'id="([^"]+)"', HTML))


def _ids_in_js_templates() -> set[str]:
    """JS içi yaratılan id'ler — innerHTML şablonları (id="x" /
    id='x') ve createElement + .id atamaları."""
    ids = set(re.findall(r'id=["\']([^"\'${}]+)["\']', ALL_JS))
    ids |= set(re.findall(r'\.id\s*=\s*["\']([^"\']+)["\']', ALL_JS))
    return ids


def _js_id_refs() -> dict[str, str]:
    """$("#x") / getElementById("x") kullanımları → dosya adı."""
    refs: dict[str, str] = {}
    for name, src in JS_FILES.items():
        for m in re.finditer(
                r'\$\(\s*["\'`]#([A-Za-z0-9_-]+)["\'`]\s*\)', src):
            refs.setdefault(m.group(1), name)
        for m in re.finditer(
                r'getElementById\(\s*["\'`]([A-Za-z0-9_-]+)["\'`]\s*\)',
                src):
            refs.setdefault(m.group(1), name)
    return refs


def _sections_block() -> str:
    m = re.search(r"const SECTIONS\s*=\s*\{(.*?)\n\};", ALL_JS, re.S)
    assert m, "SECTIONS bloğu bulunamadı"
    return m.group(1)


def _sections_keys() -> set[str]:
    # Değerler hep `() => ...` — anahtar:() => kalıbıyla satır
    # konumundan bağımsız yakala (bir satırda birden çok anahtar olabilir).
    return set(re.findall(r"(\w+)\s*:\s*\(\)\s*=>", _sections_block()))


def _pal_sections_keys() -> set[str]:
    m = re.search(r"const PAL_SECTIONS\s*=\s*\[(.*?)\];", ALL_JS, re.S)
    assert m, "PAL_SECTIONS dizisi bulunamadı"
    return set(re.findall(r'\["(\w+)"', m.group(1)))


def _render_names_in_sections() -> set[str]:
    """SECTIONS oklarının çağırdığı render* fonksiyon adları."""
    return set(re.findall(r"\b(render[A-Za-z0-9_]*)\s*\(",
                          _sections_block()))


def _defined_renders() -> dict[str, str]:
    """function/async function renderX tanımları → dosya."""
    out = {}
    for name, src in JS_FILES.items():
        for m in re.finditer(
                r"(?:async\s+)?function\s+(render[A-Za-z0-9_]*)\s*\(",
                src):
            out[m.group(1)] = name
    return out


def _opensection_literals() -> set[str]:
    return set(re.findall(r'openSection\(\s*["\'`](\w+)["\'`]', ALL_JS))


class TestSectionsContract:
    def test_rail_buttons_have_section(self):
        secs = _sections_keys()
        missing = set(re.findall(r'data-sec="([^"]+)"', HTML)) - secs
        assert not missing, f"Rail'de olup SECTIONS'ta olmayan: {missing}"

    def test_palette_sections_subset(self):
        pal = _pal_sections_keys()
        secs = _sections_keys()
        extra = pal - secs
        assert not extra, f"Palet'te olup SECTIONS'ta olmayan: {extra}"

    def test_opensection_literals_valid(self):
        secs = _sections_keys()
        bad = _opensection_literals() - secs
        assert not bad, f"openSection'a var olmayan bölüm: {bad}"

    def test_section_renderers_defined(self):
        defined = set(_defined_renders())
        missing = _render_names_in_sections() - defined
        assert not missing, f"SECTIONS'ın çağırdığı ama tanımsız: {missing}"

    # Bilinçli ölü kod — dokümante edilmiş istisnalar.
    _DEAD_OK = {
        # Rail'den kaldırıldı (index.html yorumu): dosya gezgini
        # yerine 📎 sohbet ekleyicisi (fp-ov modalı) kullanılıyor.
        "renderDosyalar": "rail'den kaldırılan dosyalar bölümü",
    }

    def test_render_functions_not_dead(self):
        """Tanımlı her render* en az bir yerde çağrılmalı —
        tanım + 1 kullanım = 2 geçiş."""
        dead = []
        for fn, fname in _defined_renders().items():
            if fn in self._DEAD_OK:
                continue
            uses = len(re.findall(rf"\b{re.escape(fn)}\b", ALL_JS))
            if uses < 2:
                dead.append(f"{fn} ({fname})")
        assert not dead, f"Ölü render fonksiyonları: {dead}"


class TestElementRefs:
    def test_js_element_refs_exist(self):
        known = _ids_in_html() | _ids_in_js_templates()
        missing = {i: f for i, f in _js_id_refs().items()
                   if i not in known}
        assert not missing, \
            f"HTML/JS'te karşılığı olmayan element referansları: {missing}"

    def test_script_tags_point_to_real_files(self):
        srcs = re.findall(r'<script src="/static/js/([^"]+)"', HTML)
        assert srcs, "index.html'de script etiketi yok"
        for s in srcs:
            assert (JS_DIR / s).exists(), f"Eksik JS dosyası: {s}"

    def test_all_js_files_loaded(self):
        """js/ altındaki her dosya index.html'den yüklenmeli —
        unutulan dosya sessizce devre dışı kalır."""
        srcs = set(re.findall(r'<script src="/static/js/([^"]+)"', HTML))
        on_disk = {p.name for p in JS_DIR.glob("*.js")}
        orphan = on_disk - srcs
        assert not orphan, f"Yüklenmeyen JS dosyaları: {orphan}"
