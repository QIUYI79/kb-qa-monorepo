"""文档解析、文本提取"""
"""parser: 文件 → 纯文本。只支持 .md / .txt（不做 pdf/docx）。"""
from pathlib import Path

SUPPORTED = {".md", ".txt", ".markdown"}


def parse_file(path: str | Path) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"文件不存在: {p}")
    if p.suffix.lower() not in SUPPORTED:
        raise ValueError(f"不支持的文件类型: {p.suffix}，仅支持 {SUPPORTED}")

    text = None
    for enc in ("utf-8", "gbk"):          # 中文文档常见两种编码
        try:
            text = p.read_text(encoding=enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError(f"无法解码文件: {p}")

    text = text.lstrip("\ufeff").strip()
    if not text:
        raise ValueError(f"文件内容为空: {p}")
    return text
