"""parser 单测：多格式解析（txt/md 原行为 + html/pdf/docx + 扫描件提示）。

不联网、不依赖额外库：PDF 用最小 PDF 字节串现场构造；docx 用 zipfile 现场构造。
"""
import zipfile

import pytest

from app.services.parser import SUPPORTED, parse_file


# ─────────────────────────── helpers ───────────────────────────

def _make_pdf(text: str = "") -> bytes:
    """构造一个最小可解析的 PDF（一页，Helvetica）。text 为空 = 无文本层。"""
    stream = "BT /F1 12 Tf 72 720 Td (Hello PDF) Tj ET" if text else "BT ET"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream".encode("ascii"),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n"
    ).encode()
    return bytes(out)


def _make_docx(path, paragraph: str, rows: list[list[str]]) -> None:
    """最小 docx：一个段落 + 一个表格（word/document.xml 手写）。"""

    def _p(t: str) -> str:
        return f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>"

    def _tc(t: str) -> str:
        return f"<w:tc>{_p(t)}</w:tc>"

    table = "<w:tbl>" + "".join(
        "<w:tr>" + "".join(_tc(c) for c in row) + "</w:tr>" for row in rows
    ) + "</w:tbl>"
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{_p(paragraph)}{table}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", xml)


# ─────────────────────────── tests ───────────────────────────

def test_supported_includes_new_formats():
    for s in (".md", ".txt", ".markdown", ".html", ".htm", ".pdf", ".docx"):
        assert s in SUPPORTED


def test_parse_markdown_utf8(tmp_path):
    p = tmp_path / "a.md"
    p.write_text("\ufeff# 标题\n\n正文内容", encoding="utf-8")
    assert parse_file(p) == "# 标题\n\n正文内容"


def test_parse_txt_gbk(tmp_path):
    p = tmp_path / "g.txt"
    p.write_bytes("中文 GBK 文本".encode("gbk"))
    assert parse_file(p) == "中文 GBK 文本"


def test_parse_html_keeps_headings_list_and_table(tmp_path):
    p = tmp_path / "page.html"
    p.write_text(
        "<html><head><style>.x{color:red}</style><script>var a=1;</script></head>"
        "<body><h1>CORS 指南</h1><p>第一段。</p><ul><li>要点一</li><li>要点二</li></ul>"
        "<table><tr><th>方法</th><th>含义</th></tr>"
        "<tr><td>GET</td><td>获取</td></tr></table></body></html>",
        encoding="utf-8",
    )
    text = parse_file(p)
    assert "# CORS 指南" in text
    assert "第一段。" in text
    assert "- 要点一" in text
    assert "| 方法 | 含义 |" in text
    assert "| GET | 获取 |" in text
    assert "var a=1" not in text and "color:red" not in text


def test_parse_pdf_extracts_text(tmp_path):
    p = tmp_path / "doc.pdf"
    p.write_bytes(_make_pdf("hello"))
    assert "Hello PDF" in parse_file(p)


def test_parse_pdf_without_text_layer_raises_ocr_hint(tmp_path):
    p = tmp_path / "scan.pdf"
    p.write_bytes(_make_pdf(""))
    with pytest.raises(ValueError, match="OCR"):
        parse_file(p)


def test_parse_docx_paragraph_and_table(tmp_path):
    p = tmp_path / "doc.docx"
    _make_docx(p, "文档标题段落", [["字段", "值"], ["预检方法", "OPTIONS"]])
    text = parse_file(p)
    assert "文档标题段落" in text
    assert "| 字段 | 值 |" in text
    assert "| 预检方法 | OPTIONS |" in text


def test_parse_docx_bad_zip_raises(tmp_path):
    p = tmp_path / "bad.docx"
    p.write_bytes(b"not a zip")
    with pytest.raises(ValueError, match="docx"):
        parse_file(p)


def test_unsupported_suffix_raises(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("a,b", encoding="utf-8")
    with pytest.raises(ValueError, match="不支持的文件类型"):
        parse_file(p)


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        parse_file(tmp_path / "nope.md")