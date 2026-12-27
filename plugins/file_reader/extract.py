"""在单独的本地进程中提取有限长度的纯文本。不会执行脚本、公式或宏。"""

import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from zipfile import ZipFile

MAX_BYTES = 30 * 1024 * 1024
MAX_CHARS = 180_000
FORMATS = {".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".csv", ".txt", ".md", ".html", ".htm", ".json"}


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "head"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "head"}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _check_archive(path):
    # Office 文件本质是压缩包，先核对展开大小和成员数量。
    with ZipFile(path) as archive:
        info = archive.infolist()
        if len(info) > 3000 or sum(i.file_size for i in info) > 80 * 1024 * 1024:
            raise ValueError("压缩文档过大")
        if any(i.flag_bits & 1 or i.file_size > 30 * 1024 * 1024 for i in info):
            raise ValueError("不支持此压缩文档")


def _tabular(rows):
    for i, row in enumerate(rows):
        if i >= 6000 or len(row) > 256:
            raise ValueError("表格过大")
        yield "\t".join("" if v is None else str(v) for v in row)


def _parts(path: Path, ext: str):
    if ext == ".pdf":
        from pypdf import PdfReader

        with path.open("rb") as stream:
            pdf = PdfReader(stream)
            if pdf.is_encrypted or len(pdf.pages) > 150:
                raise ValueError("PDF 加密或过大")
            for page in pdf.pages:
                yield page.extract_text() or ""
    elif ext in {".docx", ".pptx", ".xlsx"}:
        _check_archive(path)
        with path.open("rb") as stream:
            if ext == ".docx":
                from docx import Document

                doc = Document(stream)
                for node in doc.iter_inner_content():
                    if hasattr(node, "text"):
                        yield node.text
                    else:
                        for row in node.rows:
                            yield "\t".join(c.text for c in row.cells)
            elif ext == ".pptx":
                from pptx import Presentation

                for slide in Presentation(stream).slides:
                    for shape in slide.shapes:
                        if shape.has_text_frame:
                            yield shape.text
                        if shape.has_table:
                            for row in shape.table.rows:
                                yield "\t".join(cell.text for cell in row.cells)
            else:
                from openpyxl import load_workbook

                book = load_workbook(stream, read_only=True, data_only=True, keep_links=False)
                try:
                    for sheet in book.worksheets:
                        if (sheet.max_column or 0) > 256 or (sheet.max_row or 0) > 6000:
                            raise ValueError("表格过大")
                        yield sheet.title
                        yield from _tabular(sheet.iter_rows(values_only=True))
                finally:
                    book.close()
    elif ext == ".xls":
        import xlrd

        book = xlrd.open_workbook(str(path), on_demand=True)
        try:
            for name in book.sheet_names():
                sheet = book.sheet_by_name(name)
                yield name
                yield from _tabular(sheet.row_values(i) for i in range(sheet.nrows))
                book.unload_sheet(name)
        finally:
            book.release_resources()
    else:
        if path.stat().st_size > MAX_CHARS * 4 + 3:
            raise ValueError("文本过大")
        raw = path.read_text(encoding="utf-8-sig")
        if "\x00" in raw:
            raise ValueError("不是文本")
        if ext in {".html", ".htm"}:
            parser = VisibleText()
            parser.feed(raw)
            parser.close()
            yield from parser.parts
        else:
            yield raw


def extract(path: Path, ext: str) -> str:
    if (
        ext not in FORMATS
        or not path.is_file()
        or path.is_symlink()
        or not 0 < path.stat().st_size <= MAX_BYTES
    ):
        raise ValueError("无效文档")
    chunks = []
    size = 0
    for block in _parts(path, ext):
        size += len(block) + 1
        if size > MAX_CHARS + 1:
            raise ValueError("内容过长，请拆分")
        if block.strip():
            chunks.append(block.strip())
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(chunks)).strip()
    if not text:
        raise ValueError("没有可提取的文字")
    return text


if __name__ == "__main__":
    try:
        sys.stdout.buffer.write(extract(Path(sys.argv[1]), sys.argv[2]).encode("utf8"))
    except Exception:
        sys.exit(1)
