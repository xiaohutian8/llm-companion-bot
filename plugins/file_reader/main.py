"""file_reader：别人发来的文档（PDF、Word、PPT、Excel、txt/md）自动转成文字交给模型。

只读文档内容，不给模型任何操作电脑的权限。只处理主人发的文件，别人发的只记文件名。
短文档直接放进本轮提示词；长文档存盘分页，模型通过 read_file 工具按需翻页。
"""

import asyncio
import json
import re
from pathlib import Path

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register

DOC_EXT = {".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".csv", ".txt", ".md", ".html", ".htm", ".json"}
MAX_BYTES = 30 * 1024 * 1024
IN_PROMPT = 4000      # chars of each new file shown right away
PART = 6000           # chars per read_file page


def _convert(path: str) -> str:
    try:
        from markitdown_no_magika import MarkItDown
        return MarkItDown().convert(path).text_content or ""
    except Exception as e:
        logger.info(f"[files] markitdown failed ({e}), trying plain text")
        return Path(path).read_text(encoding="utf-8", errors="replace")


@register("file_reader", "Junyi Shi", "读文件", "0.1.0")
class FileReader(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.owner = str(config.get("owner_id", "")).strip()
        self.dir = Path(StarTools.get_data_dir("file_reader"))
        self.index_path = self.dir / "index.json"
        try:
            self.index = json.loads(self.index_path.read_text(encoding="utf-8"))
        except Exception:
            self.index = {}

    def _save(self):
        self.index_path.write_text(json.dumps(self.index, ensure_ascii=False, indent=1), encoding="utf-8")

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_file(self, event: AstrMessageEvent):
        files = [c for c in event.get_messages() if isinstance(c, Comp.File)]
        if not files:
            return
        notes = []
        for f in files:
            name = f.name or "文件"
            ext = Path(name).suffix.lower()
            if event.get_sender_id() != self.owner:
                notes.append(f"《{name}》（别人发的，没打开）")
                continue
            if ext not in DOC_EXT:
                notes.append(f"《{name}》（这种格式读不了）")
                continue
            try:
                path = await f.get_file()
                if not path or Path(path).stat().st_size > MAX_BYTES:
                    notes.append(f"《{name}》（太大或没下载下来）")
                    continue
                text = await asyncio.to_thread(_convert, path)
            except Exception as e:
                logger.warning(f"[files] read {name} failed: {e}")
                notes.append(f"《{name}》（读取失败）")
                continue
            text = re.sub(r"\n{3,}", "\n\n", text).strip()
            key = re.sub(r"[^\w一-鿿.\-]", "_", name)[:80]
            (self.dir / f"{key}.md").write_text(text, encoding="utf-8")
            self.index[key] = {"name": name, "chars": len(text)}
            self._save()
            pages = max(1, -(-len(text) // PART))
            more = f"（全文 {len(text)} 字，共 {pages} 页，后面的用 read_file 看）" if len(text) > IN_PROMPT else ""
            notes.append(f"《{name}》内容{more}：\n{text[:IN_PROMPT]}")
        event.set_extra("file_notes", notes)

    @filter.on_llm_request()
    async def add_file_text(self, event: AstrMessageEvent, req):
        notes = event.get_extra("file_notes")
        if notes:
            req.prompt = (req.prompt or "") + "\n\n[对方发来的文件，已经转成文字，你能看]\n" + "\n\n".join(notes)

    @filter.llm_tool(name="read_file")
    async def read_file(self, event: AstrMessageEvent, name: str = "", page: int = 1) -> str:
        """读主人发给你的文件（讲义、文档、表格等）的某一页文字。文件名可以只写一部分；不写就列出收到过的文件。

        Args:
            name(string): 文件名或其中几个字
            page(number): 第几页，每页约 6000 字
        """
        if not name:
            return "收到过的文件：" + ("、".join(v["name"] for v in self.index.values()) or "没有")
        hits = [k for k, v in self.index.items() if name in v["name"] or name in k]
        if not hits:
            return "没找到这个文件，收到过的：" + "、".join(v["name"] for v in self.index.values())
        key = hits[-1]
        text = (self.dir / f"{key}.md").read_text(encoding="utf-8")
        pages = max(1, -(-len(text) // PART))
        p = max(1, min(int(page or 1), pages))
        return f"《{self.index[key]['name']}》第 {p}/{pages} 页：\n" + text[(p - 1) * PART: p * PART]
