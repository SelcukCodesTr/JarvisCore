"""Eser dışa aktarma — artifact → md/html/docx/pdf/pptx.

docx/pdf/pptx üretimi opsiyonel bağımlılıklara tembel bağlıdır
(python-docx, reportlab, python-pptx); yoksa ValueError döner.
"""
from __future__ import annotations

import io
import json
import re
from typing import Any

from . import artifacts

FORMATS = {
    "md": ("text/markdown", ".md"),
    "markdown": ("text/markdown", ".md"),
    "html": ("text/html", ".html"),
    "txt": ("text/plain", ".txt"),
    "text": ("text/plain", ".txt"),
    "docx": ("application/vnd.openxmlformats-officedocument."
             "wordprocessingml.document", ".docx"),
    "pdf": ("application/pdf", ".pdf"),
    "pptx": ("application/vnd.openxmlformats-officedocument."
             "presentationml.presentation", ".pptx"),
    # 'page' = bağımsız HTML sayfası (markdown→html, css gömülü) —
    # paylaşım/taşıma için tek dosya
    "page": ("text/html", ".html"),
}

_SLIDE_JSON_HINT = re.compile(r'^\s*[\[\{]')


def parse_slides(content: str, kind: str = "") -> list[dict[str, Any]]:
    """Slayt listesi çıkarır.

    kind=slides ise içerik JSON [{title,bullets,notes}]; değilse
    markdown `---` ayraçlı veya '# ' başlıklı bölümlere bölünür.
    """
    content = str(content or "")
    if kind == "slides" or _SLIDE_JSON_HINT.match(content):
        try:
            data = json.loads(content)
            if isinstance(data, dict):
                data = data.get("slides") or []
            if isinstance(data, list):
                return [s for s in data if isinstance(s, dict)]
        except (ValueError, TypeError):
            pass
    # markdown yedeği: '---' veya '# ' başlıklarıyla böl
    parts = re.split(r"\n\s*-{3,}\s*\n|\n(?=#\s)", content)
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        lines = [l.strip() for l in p.splitlines() if l.strip()]
        title, body = "", []
        if lines and lines[0].startswith("#"):
            title = lines[0].lstrip("#").strip()
            body = lines[1:]
        else:
            title, body = lines[0][:80] if lines else "", lines
        bullets = [re.sub(r"^[-*•]\s*", "", l) for l in body
                   if re.match(r"^[-*•]\s", l)] or body
        notes = ""
        out.append({"title": title or f"Slayt {len(out) + 1}",
                    "bullets": bullets[:12], "notes": notes})
    return out[:60]


def _md_blocks(text: str):
    """Basit markdown → (tip, metin) blokları: h1/h2/h3, bullet, code, p."""
    in_code = False
    buf: list[str] = []
    for line in str(text or "").splitlines():
        if line.strip().startswith("```"):
            if in_code and buf:
                yield "code", "\n".join(buf)
                buf = []
            in_code = not in_code
            continue
        if in_code:
            buf.append(line)
            continue
        s = line.strip()
        if not s:
            continue
        if s.startswith("### "):
            yield "h3", s[4:]
        elif s.startswith("## "):
            yield "h2", s[3:]
        elif s.startswith("# "):
            yield "h1", s[2:]
        elif re.match(r"^[-*•]\s", s):
            yield "bullet", re.sub(r"^[-*•]\s*", "", s)
        else:
            yield "p", s
    if buf:
        yield "code", "\n".join(buf)


def _to_docx(text: str, title: str) -> bytes:
    from docx import Document  # noqa: PLC0415
    doc = Document()
    doc.add_heading(title or "eser", 0)
    for typ, body in _md_blocks(text):
        if typ == "h1":
            doc.add_heading(body, 1)
        elif typ == "h2":
            doc.add_heading(body, 1)
        elif typ == "h3":
            doc.add_heading(body, 2)
        elif typ == "bullet":
            doc.add_paragraph(body, style="List Bullet")
        elif typ == "code":
            doc.add_paragraph(body, style="Intense Quote")
        else:
            doc.add_paragraph(body)
    bio = io.BytesIO()
    doc.save(bio)
    return bio.getvalue()


def _to_pdf(text: str, title: str) -> bytes:
    from reportlab.lib.pagesizes import A4  # noqa: PLC0415
    from reportlab.lib.styles import getSampleStyleSheet  # noqa: PLC0415
    from reportlab.lib.units import cm  # noqa: PLC0415
    from reportlab.platypus import (Paragraph, Preformatted,  # noqa: PLC0415
                                    SimpleDocTemplate, Spacer)
    styles = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4,
                            leftMargin=2 * cm, rightMargin=2 * cm,
                            topMargin=2 * cm, bottomMargin=2 * cm)
    story = [Paragraph(_esc(title or "eser"), styles["Title"]),
             Spacer(1, 12)]
    for typ, body in _md_blocks(text):
        if typ in ("h1", "h2"):
            story.append(Paragraph(_esc(body), styles["Heading1"]))
        elif typ == "h3":
            story.append(Paragraph(_esc(body), styles["Heading2"]))
        elif typ == "bullet":
            story.append(Paragraph("• " + _esc(body), styles["BodyText"]))
        elif typ == "code":
            story.append(Preformatted(body, styles["Code"]))
        else:
            story.append(Paragraph(_esc(body), styles["BodyText"]))
        story.append(Spacer(1, 4))
    doc.build(story)
    return buf.getvalue()


def _esc(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;"))


def _to_pptx(slides: list[dict[str, Any]], title: str) -> bytes:
    from pptx import Presentation  # noqa: PLC0415
    from pptx.util import Inches, Pt  # noqa: PLC0415
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    # kapak slaytı
    s = prs.slides.add_slide(blank)
    tb = s.shapes.add_textbox(Inches(0.8), Inches(2.6),
                              Inches(11.7), Inches(1.6))
    tf = tb.text_frame
    tf.text = title or "Sunum"
    tf.paragraphs[0].runs[0].font.size = Pt(40)
    tf.paragraphs[0].runs[0].font.bold = True
    for sl in slides:
        s = prs.slides.add_slide(blank)
        tb = s.shapes.add_textbox(Inches(0.8), Inches(0.5),
                                  Inches(11.7), Inches(1.0))
        tf = tb.text_frame
        tf.text = str(sl.get("title") or "")
        tf.paragraphs[0].runs[0].font.size = Pt(30)
        tf.paragraphs[0].runs[0].font.bold = True
        body = s.shapes.add_textbox(Inches(0.8), Inches(1.7),
                                    Inches(11.7), Inches(5.2))
        bf = body.text_frame
        bf.word_wrap = True
        first = True
        for b in (sl.get("bullets") or [])[:10]:
            p = bf.paragraphs[0] if first else bf.add_paragraph()
            first = False
            p.text = "• " + str(b)
            p.font.size = Pt(20)
            p.space_after = Pt(8)
        notes = str(sl.get("notes") or "")
        if notes:
            s.notes_slide.notes_text_frame.text = notes
    bio = io.BytesIO()
    prs.save(bio)
    return bio.getvalue()


_PAGE_CSS = """
body{font-family:system-ui,'Segoe UI',sans-serif;max-width:820px;
margin:40px auto;padding:0 20px;line-height:1.7;color:#1f2328;
background:#fff}pre{background:#f6f8fa;padding:12px;border-radius:8px;
overflow:auto}code{background:#f6f8fa;padding:1px 5px;
border-radius:4px}table{border-collapse:collapse}td,th{border:1px
solid #d0d7de;padding:6px 10px}blockquote{border-left:3px solid
#d0d7de;margin-left:0;padding-left:14px;color:#57606a}
h1,h2{border-bottom:1px solid #d8dee4;padding-bottom:.3em}
"""


def _to_page(title: str, body_html: str) -> bytes:
    return ("<!DOCTYPE html><html lang=\"tr\"><head>"
            "<meta charset=\"utf-8\"><meta name=\"viewport\" "
            "content=\"width=device-width,initial-scale=1\">"
            f"<title>{_esc(title)}</title><style>{_PAGE_CSS}</style>"
            "</head><body>"
            f"<h1>{_esc(title)}</h1>{body_html}</body></html>"
            ).encode("utf-8")


def _md_to_page(text: str, title: str) -> bytes:
    import markdown as _md  # noqa: PLC0415
    body = _md.markdown(str(text or ""), extensions=[
        "tables", "fenced_code", "nl2br"])
    return _to_page(title, body)


def _slides_to_page(slides: list[dict[str, Any]], title: str) -> bytes:
    secs = []
    for i, s in enumerate(slides, 1):
        items = "".join(f"<li>{_esc(b)}</li>"
                        for b in (s.get("bullets") or []))
        notes = (f"<p><em>Not: {_esc(s.get('notes'))}</em></p>"
                 if s.get("notes") else "")
        secs.append(f"<section><h2>{i}. {_esc(s.get('title') or '')}"
                    f"</h2><ul>{items}</ul>{notes}</section>")
    return _to_page(title, "".join(secs))


def export(aid: str, fmt: str) -> tuple[bytes, str, str]:
    """(içerik baytları, dosya adı, mime) döner; hata ValueError/KeyError."""
    fmt = (fmt or "").lower().lstrip(".")
    if fmt not in FORMATS:
        raise ValueError(f"desteklenmeyen biçim: {fmt}")
    a = artifacts.get(aid)
    if a is None:
        raise KeyError("eser bulunamadı")
    content = str(a.get("content") or "")
    kind = str(a.get("kind") or "text")
    title = re.sub(r"[^\wğüşöçıİĞÜŞÖÇ -]+", "",
                   str(a.get("title") or "eser"))[:80].strip() or "eser"
    if fmt in ("md", "markdown", "html", "txt", "text"):
        mime, ext = FORMATS[fmt]
        raw = content.encode("utf-8")
        if fmt in ("txt", "text") and kind in ("markdown", "slides"):
            mime, ext = "text/plain", ".txt"
        return raw, f"{title}{ext}", mime
    if fmt == "page":
        try:
            if kind == "html":
                return (content.encode("utf-8"), f"{title}.html",
                        "text/html")
            if kind == "slides":
                return (_slides_to_page(parse_slides(content, kind),
                                       title), f"{title}.html",
                        "text/html")
            return (_md_to_page(content, title), f"{title}.html",
                    "text/html")
        except ImportError as e:
            raise ValueError("markdown kütüphanesi kurulu değil") from e
    if fmt == "docx":
        try:
            return _to_docx(content, title), f"{title}.docx", FORMATS["docx"][0]
        except ImportError as e:
            raise ValueError("python-docx kurulu değil") from e
    if fmt == "pdf":
        try:
            return _to_pdf(content, title), f"{title}.pdf", FORMATS["pdf"][0]
        except ImportError as e:
            raise ValueError("reportlab kurulu değil") from e
    if fmt == "pptx":
        try:
            slides = parse_slides(content, kind)
            if not slides:
                raise ValueError("slayt içeriği boş")
            return (_to_pptx(slides, title), f"{title}.pptx",
                    FORMATS["pptx"][0])
        except ImportError as e:
            raise ValueError("python-pptx kurulu değil") from e
    raise ValueError(f"desteklenmeyen biçim: {fmt}")
