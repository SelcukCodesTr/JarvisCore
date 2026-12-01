"""SKILL.md paket yükleyici — Agent Skills formatı.

Her paket `data/skillpacks/<ad>/SKILL.md` dosyasıdır:

    ---
    name: python-testing
    description: Python test yazımı ve pytest desenleri
    triggers: pytest, test yaz, unittest
    ---
    # Python Testing
    ...talimatlar...

Paketler PASİF bilgidir — yalnızca ilgili görevde sistem bağlamına
kısa talimat olarak enjekte edilir. Araç çağrıları yine PolicyEngine
kapısından geçer; skill içeriği hiçbir zaman yetki vermez.

Manifest v2 (opsiyonel): paket dizinindeki `manifest.json` eklenti-
benzeri metadata taşır — {"kind": "skill|tool-pack|connector",
"capabilities": [...], "tools": [...], "version", "homepage"}.
Yoksa/bozuksa paket normal 'skill' sayılır; geriye uyumlu.
"""

from __future__ import annotations

import re
import shutil
import time
import urllib.parse
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[3] / "data"
PACKS_DIR = DATA / "skillpacks"
MAX_PACK_BYTES = 300_000

_CACHE: dict[str, Any] = {"ts": 0.0, "packs": []}
_TTL = 60.0

_FRONT_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*\r?\n?", re.DOTALL)
_KV_RE = re.compile(r"^([A-Za-z_][\w-]*)\s*:\s*(.+?)\s*$")


def _parse_front(text: str) -> dict[str, Any]:
    """Minimal YAML-altkümesi: 'key: value' satırları + '-' listeleri
    + 'key: |' / 'key: >' blok skalaları."""
    out: dict[str, Any] = {}
    cur_list: str | None = None
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        i += 1
        if not line or line.startswith("#"):
            continue
        if line.startswith("- ") and cur_list:
            if not isinstance(out.get(cur_list), list):
                prev = out.get(cur_list)
                out[cur_list] = ([prev] if isinstance(prev, str) and prev
                                 else [])
            out[cur_list].append(line[2:].strip().strip('"'))
            continue
        bare = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*$", line)
        if bare:
            # 'key:' boş değer → altındaki '- öğe' satırları liste olur
            cur_list = bare.group(1).lower()
            out.setdefault(cur_list, [])
            continue
        m = _KV_RE.match(line)
        if not m:
            cur_list = None
            continue
        key, val = m.group(1).lower(), m.group(2).strip().strip('"')
        # blok skaler: 'key: |' veya 'key: >' → girintili satırları topla
        if val in ("|", ">", "|-", ">-", "|+", ">+"):
            buf: list[str] = []
            while i < len(lines) and (lines[i].startswith((" ", "\t"))
                                      or not lines[i].strip()):
                if lines[i].strip():
                    buf.append(lines[i].strip())
                i += 1
            out[key] = " ".join(buf)[:600]
            cur_list = None
            continue
        if val.startswith("[") and val.endswith("]"):
            out[key] = [v.strip().strip('"')
                        for v in val[1:-1].split(",") if v.strip()]
            cur_list = None
        else:
            if val:
                out[key] = val
            cur_list = key if key in ("triggers", "trigger") else None
    return out


def _read_pack(d: Path) -> dict[str, Any] | None:
    f = d / "SKILL.md"
    if not f.is_file():
        return None
    try:
        if f.stat().st_size > MAX_PACK_BYTES:
            return None
        text = f.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    meta: dict[str, Any] = {}
    body = text
    m = _FRONT_RE.match(text)
    if m:
        meta = _parse_front(m.group(1))
        body = text[m.end():]
    name = str(meta.get("name") or d.name)
    desc = str(meta.get("description") or "")
    trig = meta.get("triggers") or meta.get("trigger") or []
    if isinstance(trig, str):
        trig = [t.strip() for t in trig.split(",") if t.strip()]
    # domain etiketi (v2.4.0 çok-sinyalli seçim): front-matter
    # 'domain(s):' veya manifest 'domains' — proje stack'iyle
    # eşleşince skora bonus verir.
    doms = meta.get("domains") or meta.get("domain") or []
    if isinstance(doms, str):
        doms = [d.strip() for d in re.split(r"[,\s]+", doms)
                if d.strip()]
    out = {"name": name, "dir": d.name, "description": desc,
           "enabled": not (d / ".disabled").exists(),
           "triggers": [str(t) for t in trig],
           "domains": [str(d)[:30] for d in doms][:8],
           "body": body.strip()[:4000]}
    try:
        src_f = d / "source.txt"
        if src_f.exists():
            out["source"] = src_f.read_text(
                encoding="utf-8").strip()[:200]
    except OSError:
        pass
    # manifest.json (v2, opsiyonel) — eklenti-benzeri zengin metadata:
    # {"kind": "skill|tool-pack|connector", "capabilities": [...],
    #  "tools": [...], "version": "...", "homepage": "..."}
    # Manifest yoksa kind="skill" sayılır; liste/arayüz geriye uyumlu.
    try:
        mf = d / "manifest.json"
        if mf.is_file() and mf.stat().st_size < 64 * 1024:
            import json as _json
            man = _json.loads(mf.read_text(encoding="utf-8"))
            if isinstance(man, dict):
                out["manifest"] = {
                    "kind": str(man.get("kind") or "skill")[:30],
                    "capabilities": [str(c)[:80] for c in
                                     (man.get("capabilities") or [])][:12],
                    "tools": [str(t)[:60] for t in
                              (man.get("tools") or [])][:20],
                    "version": str(man.get("version") or "")[:20],
                    "homepage": str(man.get("homepage") or "")[:300],
                }
                mdoms = man.get("domains") or man.get("domain") or []
                if isinstance(mdoms, str):
                    mdoms = [d.strip() for d in
                             re.split(r"[,\s]+", mdoms) if d.strip()]
                for d in mdoms:
                    ds = str(d)[:30]
                    if ds and ds not in out["domains"] \
                            and len(out["domains"]) < 8:
                        out["domains"].append(ds)
    except Exception:
        pass
    return out


def list_packs(refresh: bool = False) -> list[dict[str, Any]]:
    """Yüklü skill paketleri (60sn cache)."""
    now = time.time()
    if not refresh and now - _CACHE["ts"] < _TTL:
        return list(_CACHE["packs"])
    packs: list[dict[str, Any]] = []
    try:
        if PACKS_DIR.is_dir():
            for d in sorted(PACKS_DIR.iterdir()):
                if d.is_dir():
                    p = _read_pack(d)
                    if p:
                        packs.append(p)
    except OSError:
        pass
    _CACHE.update(ts=now, packs=packs)
    return list(packs)


def _fold(text: str) -> str:
    import unicodedata
    low = "".join(c for c in unicodedata.normalize("NFKD", text.lower())
                  if not unicodedata.combining(c))
    return low.replace("ı", "i")


def match(query: str) -> dict[str, Any] | None:
    """Sorguyla en iyi eşleşen paketi döndürür (yoksa None)."""
    q = _fold(query)
    best, best_score = None, 0
    for p in list_packs():
        if not p.get("enabled", True):
            continue
        score = 0
        for t in p["triggers"]:
            if _fold(t) and _fold(t) in q:
                score += 3
        # description kelime örtüşmesi (4+ harfli token'lar)
        words = {w for w in re.findall(r"[a-zçğıöşü]{4,}", _fold(p["description"]))}
        score += sum(1 for w in words if w in q)
        if score > best_score:
            best, best_score = p, score
    return best if best_score >= 3 else None


# --- Çok-sinyalli seçim (v2.4.0 Faz 3b) -------------------------
# Proje stack'i dosya uzantılarından domain kümesine çevrilir;
# manifest/front-matter 'domain' etiketiyle eşleşen paketler skora
# +2 bonus alır. Domain TEK BAŞINA paket seçmez — tetikleyici/
# açıklama eşleşmesi şart (alakasız domain'de pack enjekte olmaz).
_EXT_DOMAINS: dict[str, set[str]] = {
    ".py": {"python"}, ".ipynb": {"python", "data"},
    ".js": {"javascript"}, ".jsx": {"javascript", "frontend"},
    ".ts": {"javascript"}, ".tsx": {"javascript", "frontend"},
    ".html": {"frontend", "web"}, ".htm": {"frontend", "web"},
    ".css": {"frontend", "web"}, ".scss": {"frontend", "web"},
    ".vue": {"frontend", "web"}, ".svelte": {"frontend", "web"},
    ".sql": {"data"},
    ".rs": {"rust"}, ".go": {"go"}, ".java": {"java"},
    ".kt": {"kotlin"}, ".rb": {"ruby"}, ".php": {"php"},
    ".cs": {"csharp"}, ".cpp": {"cpp"}, ".c": {"c"},
    ".sh": {"devops"}, ".bash": {"devops"},
    ".yml": {"devops"}, ".yaml": {"devops"},
    ".toml": {"devops"}, ".ini": {"devops"}, ".cfg": {"devops"},
    ".ps1": {"devops"}, ".bat": {"devops"}, ".cmd": {"devops"},
    ".md": {"docs"}, ".rst": {"docs"},
}
_SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv",
              "env", "dist", "build", ".next", "target", "vendor",
              "data", "checkpoints", "runstate", "backups", "models"}


def detect_stack_domains(root: str, max_files: int = 400) -> set[str]:
    """Proje kökündeki dosya uzantılarından domain kümesi çıkarır.

    Kök + bir seviye alt dizin taranır (node_modules/.git vb. atlanır).
    Domain, kod dosyalarının ≥%25'inde veya ≥2 dosyada geçmeli —
    tek dosyalık yanProjeler domain üretmez."""
    domains: dict[str, int] = {}
    total = 0
    try:
        base = Path(root)
        if not base.is_dir():
            return set()
        files: list[Path] = []
        for p in base.iterdir():
            if len(files) >= max_files:
                break
            if p.is_dir():
                if p.name in _SKIP_DIRS or p.name.startswith("."):
                    continue
                try:
                    files.extend(q for q in p.iterdir() if q.is_file())
                except OSError:
                    pass
            elif p.is_file():
                files.append(p)
        for f in files[:max_files]:
            doms = _EXT_DOMAINS.get(f.suffix.lower())
            if not doms:
                continue
            total += 1
            for d in doms:
                domains[d] = domains.get(d, 0) + 1
    except OSError:
        return set()
    if total < 3:
        return set()
    return {d for d, n in domains.items()
            if n >= 2 or n / max(total, 1) >= 0.25}


def _score_packs(q: str,
                 domains: set[str] | None = None
                 ) -> list[tuple[int, dict[str, Any]]]:
    """Tetikleyici + açıklama + domain skorlaması — instructions_for
    ve instructions_for_task'in ortak motoru."""
    doms = {_fold(d) for d in (domains or set())}
    scored = []
    for p in list_packs():
        if not p.get("enabled", True):
            continue
        s = sum(3 for t in p["triggers"]
                if _fold(t) and _fold(t) in q)
        words = {w for w in re.findall(
            r"[a-zçğıöşü]{4,}", _fold(p["description"]))}
        s += sum(1 for w in words if w in q)
        pdoms = {_fold(d) for d in (p.get("domains") or [])}
        if doms and pdoms & doms:
            s += 2
        if s >= 3:
            scored.append((s, p))
    scored.sort(key=lambda x: -x[0])
    return scored


_UI_RE = re.compile(
    r"(html|css|javascript|typescript|react|vue|svelte|angular|"
    r"site|web|sayfa|landing|blog|arayüz|arayuz|ui|frontend|"
    r"tasarım|design|portfolyo|dashboard|kurumsal|web sitesi)",
    re.IGNORECASE)
# UI işi algılanınca craft-skill tetikleyicileri sorguya eklenir —
# kullanıcı 'animasyon' demese bile motion/typography kuralları
# (emil-design-taste vb.) devreye girer.
_UI_BOOST = (" animasyon motion easing transition hover efekti "
             "mikro etkileşim popover tooltip tasarım detayı "
             "ui polish polish")

# Büyük iş algılanınca pipeline-discipline tetikleyicileri eklenir —
# build-fiili + kapsam adı birlikte aranır ("blog sitesi oluştur"),
# tek başına 'oluştur' dosya işlerini şişirmez.
_TASK_VERB_RE = re.compile(
    r"\b(olu[sş]tur\w*|yarat\w*|yap\w*|kur\w*|ekle\w*|d[üu]zenle\w*|"
    r"geli[sş]tir\w*|ilerlet\w*|geni[sş]let\w*|iyile[sş]tir\w*|"
    r"refactor\w*|in[sş]a\w*|tamamla\w*|bitir\w*|derinle[sş]tir\w*)\b",
    re.IGNORECASE)
_TASK_SCOPE_RE = re.compile(
    r"\b(proje\w*|uygulama\w*|sistem\w*|platform\w*|bot\w*|site\w*|"
    r"program\w*|ara[cç]\w*|özellik\w*|ozellik\w*|feature\w*|"
    r"mod[üu]l\w*|modul\w*|entegrasyon\w*|servis\w*|pipeline\w*|"
    r"mimari\w*|altyap[ıi]\w*)\b",
    re.IGNORECASE)
_TASK_BOOST = (" pipeline aşama çekirdek derinleştir cila doğrula "
               "rapor geliştir kapsamlı")


def instructions_for_task(query: str, limit: int = 2,
                          domains: set[str] | None = None,
                          sel_out: list | None = None) -> str:
    """Görev bağlamıyla skill enjeksiyonu.

    ``instructions_for`` yalnız kullanıcı mesajındaki tetikleyicilere
    bakar; 'site yap' gibi UI işlerinde craft kuralları kullanıcı
    'animasyon' demeden de devreye girmeli. UI sinyali varsa boost
    terimleri eklenir; büyük iş sinyali varsa pipeline disiplini
    tetikleyicileri de eklenir; değilse birebir aynı davranış.
    ``domains``: proje stack'i (detect_stack_domains) — skor
    bonusu olarak işlenir. ``sel_out``: enjekte edilen paket
    adlarının yazıldığı liste (telemetri)."""
    q = query or ""
    ui_hit = bool(_UI_RE.search(q))
    task_hit = bool(_TASK_VERB_RE.search(q) and _TASK_SCOPE_RE.search(q))
    if ui_hit:
        q = q + _UI_BOOST
    if task_hit:
        q = q + _TASK_BOOST
    out = instructions_for(q, limit=limit + (1 if (ui_hit or task_hit)
                                              else 0),
                           domains=domains, sel_out=sel_out)
    # Büyük işte pipeline disiplini skor yarışını kaybedebilir
    # (craft paketleri UI boost'uyla çok daha yüksek puan alır) —
    # görev sinyali varsa paketi açıkça enjekte et.
    if task_hit and "pipeline-discipline" not in out:
        pp = _pack_named("pipeline-discipline")
        if pp:
            if sel_out is not None:
                sel_out.append("pipeline-discipline")
            out = (_pack_block(pp) + "\n\n" + out if out
                   else _pack_block(pp) + _FOOTER)
    # Web arayüzü işinde şablon kütüphanesi craft paketlerine
    # skor-yarışını kaybedebilir — tetikleyici eşleşiyorsa açıkça
    # enjekte et (kullanıcı 'sıfırdan yazma, şablon kullan' demek).
    wt = _pack_named("web-templates")
    if wt and "web-templates" not in out:
        fq = _fold(q)
        if any(_fold(t) and _fold(t) in fq for t in wt["triggers"]):
            if sel_out is not None:
                sel_out.append("web-templates")
            out = (_pack_block(wt) + "\n\n" + out if out
                   else _pack_block(wt) + _FOOTER)
    return out


def instructions_for(query: str, limit: int = 2,
                     domains: set[str] | None = None,
                     sel_out: list | None = None) -> str:
    """Eşleşen paketlerin talimatlarını sistem bağlamı için biçimler.

    ``domains``: detect_stack_domains çıktısı — manifest
    'domain' etiketiyle eşleşen paketler +2 skor alır.
    ``sel_out`` verilirse enjekte edilen paket adları eklenir
    (telemetri — hangi pack'in girdiği journal'a yazılır)."""
    q = _fold(query)
    scored = _score_packs(q, domains)
    if not scored:
        return ""
    parts = []
    for _, p in scored[:limit]:
        parts.append(f"AKTİF BECERİ [{p['name']}]:\n{p['body'][:1800]}")
        if sel_out is not None:
            sel_out.append(p["name"])
    return ("\n\n".join(parts)
            + "\n\n_Not: beceriler bilgilendirme amaçlıdır; araç "
              "çağrıları yine onay/politika kurallarına tabidir._")


def project_pack_blocks(root: str, limit: int = 2) -> str:
    """Proje-bazlı pack'ler — `<root>/.marjio/packs/*/SKILL.md`.

    Kullanıcı projeye bilinçli koyduğu için skorlanmaz; bulunan
    ilk `limit` pack her zaman enjekte edilir (Cline .clinerules
    karşılığı ama pack formatında — tetikleyici gerekmez)."""
    if not root:
        return ""
    out: list[str] = []
    try:
        pdir = Path(root) / ".marjio" / "packs"
        for d in sorted(pdir.iterdir()):
            if len(out) >= limit:
                break
            if not d.is_dir() or d.name.startswith("."):
                continue
            f = d / "SKILL.md"
            try:
                if not f.is_file() or f.stat().st_size > MAX_PACK_BYTES:
                    continue
                body = f.read_text(encoding="utf-8-sig",
                                   errors="replace").strip()
            except OSError:
                continue
            m = _FRONT_RE.match(body)
            if m:
                body = body[m.end():].strip()
            if body:
                out.append(f"AKTİF BECERİ [proje:{d.name}]:\n"
                           f"{body[:1800]}")
    except OSError:
        pass
    return "\n\n".join(out)


def _pack_block(p: dict) -> str:
    return f"AKTİF BECERİ [{p['name']}]:\n{p['body'][:1800]}"


def _pack_named(name: str) -> dict | None:
    for p in list_packs():
        if p.get("name") == name and p.get("enabled", True):
            return p
    return None


_FOOTER = ("\n\n_Not: beceriler bilgilendirme amaçlıdır; araç "
           "çağrıları yine onay/politika kurallarına tabidir._")


def install(src: Path, name: str | None = None) -> dict[str, Any]:
    """Yerel bir SKILL.md dosyasını/dizini paket olarak kurar.

    Yalnızca .md içeriği kabul edilir — kod çalıştırma riski yok.
    """
    src = Path(src)
    skill_md = src / "SKILL.md" if src.is_dir() else (
        src if src.name == "SKILL.md" else None)
    if skill_md is None or not skill_md.is_file():
        raise ValueError("SKILL.md bulunamadı")
    if skill_md.stat().st_size > MAX_PACK_BYTES:
        raise ValueError(f"SKILL.md çok büyük ({MAX_PACK_BYTES // 1024}KB sınırı)")
    text = skill_md.read_text(encoding="utf-8-sig", errors="replace")
    pack = _read_pack(src if src.is_dir() else skill_md.parent)
    if pack is None:
        raise ValueError("paket okunamadı")
    slug = re.sub(r"[^a-z0-9_-]+", "-",
                  _fold(name or pack["name"])).strip("-")[:40]
    if not slug:
        raise ValueError("geçersiz paket adı")
    dest = PACKS_DIR / slug
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "SKILL.md").write_text(text, encoding="utf-8")
    list_packs(refresh=True)
    return {"ok": True, "name": slug, "description": pack["description"]}


def pack_from_skill(skill: dict[str, Any]) -> dict[str, Any]:
    """Onaylı skill adayını SKILL.md bilgi paketine dönüştürür.

    Skill = gözlemlenmiş başarılı araç zinciri; paket = pasif talimat.
    Zincir ve örnek istek pakete gömülür; araçlar yine politika
    kapısından geçer.
    """
    tools = [str(t) for t in (skill.get("tools") or [])][:8]
    if not tools:
        raise ValueError("skill'de araç zinciri yok")
    base = _fold(str(skill.get("key") or skill.get("id") or "skill"))
    slug = re.sub(r"[^a-z0-9_-]+", "-", base).strip("-")[:40] \
        or "skill"
    slug = f"skill-{slug}"
    example = str(skill.get("example_message") or "")[:160]
    hits = int(skill.get("hits") or 0)
    desc = (f"Tekrarlanan başarılı araç zinciri ({' → '.join(tools)}; "
            f"{hits} kez gözlendi)")
    # tetikleyiciler: örnek isteğin anlamlı ilk kelimeleri + araç adları
    trig_words = [w for w in re.findall(r"[a-zçğıöşüâ]{4,}",
                                      _fold(example))][:6]
    triggers = sorted(set(trig_words + [t.split(":")[-1] for t in tools]))
    lines = [
        "---",
        f"name: {slug}",
        f"description: {desc}",
        "triggers:",
    ]
    lines += [f"- {t}" for t in triggers[:12]]
    lines += [
        "---",
        "",
        "# Tekrarlanan araç zinciri (otomatik paket)",
        "",
        f"Bu görev tipi daha önce şu araç sırasıyla başarıyla "
        f"çözüldü: {' → '.join(f'`{t}`' for t in tools)}.",
        "",
        f"Örnek istek: _{example}_" if example else "",
        "",
        "Kullanıcı benzer bir istek yaptığında aynı araçları "
        "kullanmayı düşün; zinciri değiştirmeden uygulama. "
        "Her araç çağrısı yine onay politikasından geçer.",
        "",
    ]
    text = "\n".join(l for l in lines if l is not None)
    dest = PACKS_DIR / slug
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "SKILL.md").write_text(text, encoding="utf-8")
    list_packs(refresh=True)
    return {"ok": True, "name": slug, "tools": tools,
            "description": desc}


def set_enabled(name: str, enabled: bool) -> bool:
    """Paketi açar/kapatır — kapalı paket eşleşme ve talimat üretmez."""
    d = (PACKS_DIR / name).resolve()
    if PACKS_DIR.resolve() not in d.parents or not d.is_dir():
        return False
    marker = d / ".disabled"
    if enabled:
        marker.unlink(missing_ok=True)
    else:
        marker.write_text("", encoding="utf-8")
    list_packs(refresh=True)
    return True


def install_from_github(ref: str) -> dict[str, Any]:
    """'github:owner/repo@branch!yol/SKILL.md' referansından kurar."""
    from marjio.core.skillsearch import fetch_text
    m = re.match(r"^github:([^@!/\s]+/[^@!/\s]+)@([^!\s]+)!([^\s]+)$",
                 ref.strip())
    if not m:
        raise ValueError("geçersiz github referansı")
    repo, branch, md_path = m.groups()
    url = (f"https://raw.githubusercontent.com/{repo}/"
           f"{urllib.parse.quote(branch)}/{md_path}")
    text = fetch_text(url, timeout=20)
    if not text:
        raise ValueError("SKILL.md indirilemedi")
    if len(text.encode("utf-8")) > MAX_PACK_BYTES:
        raise ValueError(f"SKILL.md çok büyük ({MAX_PACK_BYTES // 1024}KB sınırı)")
    # paket adını frontmatter'dan veya repo adından türet
    meta: dict[str, Any] = {}
    fm = _FRONT_RE.match(text)
    if fm:
        meta = _parse_front(fm.group(1))
    base = str(meta.get("name") or repo.rsplit("/", 1)[-1])
    slug = re.sub(r"[^a-z0-9_-]+", "-", _fold(base)).strip("-")[:40]
    if not slug:
        slug = "github-pack"
    dest = PACKS_DIR / slug
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "SKILL.md").write_text(text, encoding="utf-8")
    try:
        (dest / "source.txt").write_text(f"{repo}@{branch}",
                                         encoding="utf-8")
    except OSError:
        pass
    list_packs(refresh=True)
    return {"ok": True, "name": slug, "source": f"{repo}@{branch}",
            "path": md_path}


def remove(name: str) -> bool:
    """Paket kaldırır (yalnızca data/skillpacks altı)."""
    d = (PACKS_DIR / name).resolve()
    if PACKS_DIR.resolve() not in d.parents or not d.is_dir():
        return False
    shutil.rmtree(d, ignore_errors=True)
    list_packs(refresh=True)
    return True
