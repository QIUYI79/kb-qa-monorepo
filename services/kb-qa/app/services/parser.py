"""parser: 文件 → 纯文本。

支持 .md / .txt / .markdown（utf-8→gbk 兜底）、.html/.htm（stdlib HTMLParser）、
.pdf（pypdf）、.docx（zipfile + ElementTree，段落与表格）。
图片型 PDF（扫描件）提取不到文本时显式抛 ValueError，提示走 OCR 流程，
不让它变成 0 个 chunk 静默入库。
"""
import re
import zipfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

SUPPORTED = {".md", ".txt", ".markdown", ".html", ".htm", ".pdf", ".docx"}

_TEXT_ENCODINGS = ("utf-8", "gbk")          # 中文文档常见两种编码


# ───────────────────────────── md / txt ─────────────────────────────

def _read_text(p: Path) -> str:
    text = None
    for enc in _TEXT_ENCODINGS:
        try:
            text = p.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError(f"无法解码文件: {p}")
    return text


# ───────────────────────────── html ─────────────────────────────

_HTML_BLOCK_TAGS = {
    "p", "div", "section", "article", "br", "pre", "blockquote",
    "ul", "ol", "table",
}


class _HtmlExtractor(HTMLParser):
    """极简 HTML → 文本：标题变 # 行、li 变 - 行、td/th 变 | 分隔的表格行。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._out: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip += 1
            return
        if len(tag) == 2 and tag[0] == "h" and tag[1].isdigit():
            self._out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self._out.append("\n- ")
        elif tag in ("td", "th"):
            self._out.append(" | ")
        elif tag == "tr":
            self._out.append("\n")
        elif tag in _HTML_BLOCK_TAGS:
            self._out.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
            return
        if tag == "tr":
            self._out.append(" |\n")         # 行尾补一根竖线，成 markdown 表行
        elif (len(tag) == 2 and tag[0] == "h" and tag[1].isdigit()) or tag in (
            "p", "div", "li", "table", "pre", "blockquote",
            "section", "article", "ul", "ol",
        ):
            self._out.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self._out.append(data)

    def text(self) -> str:
        raw = "".join(self._out)
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.splitlines()]
        lines = [ln for ln in lines if ln and ln not in ("|", "| |")]
        return "\n".join(lines)


def _parse_html(p: Path) -> str:
    parser = _HtmlExtractor()
    parser.feed(_read_text(p))
    parser.close()
    return parser.text()


# ───────────────────────────── pdf ─────────────────────────────

def _parse_pdf(p: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(p))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    text = "\n\n".join(t for t in pages if t).strip()
    if not text:
        # 扫描件是图片，没有文本层：pypdf 只能返回空串。必须显式报错，
        # 否则会走到「分块结果为空 / 入库 0 条」这种难查的静默失败。
        raise ValueError(
            f"PDF 未提取到文本，疑似扫描件，需要走 OCR 流程（当前未接入 OCR）: {p.name}")
    return text


# ───────────────────────────── docx ─────────────────────────────

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _para_text(el: ET.Element) -> str:
    return "".join(t.text or "" for t in el.iter(f"{_W}t")).strip()


def _parse_docx(p: Path) -> str:
    try:
        with zipfile.ZipFile(p) as z:
            xml = z.read("word/document.xml")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"不是有效的 docx（不是 zip 容器）: {p.name}") from exc
    except KeyError as exc:
        raise ValueError(f"不是有效的 docx（缺 word/document.xml）: {p.name}") from exc

    root = ET.fromstring(xml)
    body = root.find(f"{_W}body")
    blocks: list[str] = []
    for child in list(body) if body is not None else []:
        if child.tag == f"{_W}p":
            t = _para_text(child)
            if t:
                blocks.append(t)
        elif child.tag == f"{_W}tbl":
            rows: list[str] = []
            for tr in child.findall(f"{_W}tr"):
                cells = [_para_text(tc) for tc in tr.findall(f"{_W}tc")]
                rows.append("| " + " | ".join(cells) + " |")
            if rows:
                blocks.append("\n".join(rows))
    return "\n\n".join(blocks)


# ───────────────────────────── 入口 ─────────────────────────────

def parse_file(path: str | Path) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"文件不存在: {p}")
    suffix = p.suffix.lower()
    if suffix not in SUPPORTED:
        raise ValueError(f"不支持的文件类型: {p.suffix}，仅支持 {SUPPORTED}")

    if suffix in (".md", ".txt", ".markdown"):
        text = _read_text(p)
    elif suffix in (".html", ".htm"):
        text = _parse_html(p)
    elif suffix == ".pdf":
        text = _parse_pdf(p)
    else:                                    # .docx
        text = _parse_docx(p)

    text = text.lstrip("\ufeff").strip()
    if not text:
        raise ValueError(f"文件内容为空: {p}")
    return text