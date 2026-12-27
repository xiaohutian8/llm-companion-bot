import json
from types import SimpleNamespace as Obj
from zipfile import BadZipFile, ZipFile

from plugins.file_reader.extract import MAX_CHARS, extract

from .fixtures import DM, Event, Fixture, Upload, common, files


class Documents(Fixture):
    def sample(self, value="测试第一段\n\n第二段", name="note.txt"):
        path = self.root / name
        path.write_text(value, encoding="utf-8-sig")
        return path

    async def test_all_three_entry_points_refuse_other_chats(self):
        path = self.sample()
        for e in self.others:
            upload = Upload(path)
            e.parts = [upload]
            await self.f.on_file(e)
            self.assertEqual(upload.reads, 0)
            self.assertFalse(e.extra)
            e.set_extra("owner_file_notes", (DM, ["私人附件"]))
            req = Obj(prompt="原文")
            await self.f.add_file_text(e, req)
            self.assertEqual(req.prompt, "原文")
            for name in ("", "notes"):
                self.assertEqual(await self.f.read_file(e, name), common.DENIED)
        self.assertFalse(list(self.f.data.iterdir()))

    async def test_real_worker_preview_read_and_scope(self):
        text = "测" * 6000 + "下一页"
        e = Event(parts=[Upload(self.sample(text))])
        await self.f.on_file(e)
        req = Obj(prompt="提取")
        await self.f.add_file_text(e, req)
        self.assertIn("测" * 100, req.prompt)
        self.assertNotIn("下一页", req.prompt)
        self.assertIn("2 页", await self.f.read_file(e))
        result = await self.f.read_file(e, "notes", 2)
        self.assertIn("下一页", result)
        self.assertNotIn("测", result)
        for invalid in (0, 3, -1, "bad", False):
            self.assertIn("页码", await self.f.read_file(e, "notes", invalid))
        other = Event("local:FriendMessage:another-session")
        other.extra = e.extra.copy()
        req = Obj(prompt="原文")
        await self.f.add_file_text(other, req)
        self.assertEqual(req.prompt, "原文")
        self.assertNotIn("notes", await self.f.read_file(other))

    async def test_same_name_different_text_needs_id(self):
        folder = self.f.owner.folder(self.f.data, DM)
        first = files.store_document(folder, "课件.txt", "第一稿")
        second = files.store_document(folder, "课件.txt", "第二稿")
        third = files.store_document(folder, "课件.txt", "第二稿")
        self.assertNotEqual(first, second)
        self.assertEqual(second, third)
        choices = await self.f.read_file(self.e, "课件")
        self.assertIn(first, choices)
        self.assertIn(second, choices)
        self.assertIn("第一稿", await self.f.read_file(self.e, first))
        self.assertIn("第二稿", await self.f.read_file(self.e, second))

    async def test_old_index_and_invalid_index_never_load_foreign_files(self):
        root = self.f.data
        (root / "index.json").write_text('{"old":{"name":"private"}}', encoding="utf8")
        self.assertNotIn("private", await self.f.read_file(self.e))
        folder = self.f.owner.folder(root, DM)
        folder.mkdir(parents=True)
        marker = json.dumps({"../../other": {"name": "private", "chars": 4}})
        (folder / "index.json").write_text(marker, encoding="utf8")
        self.assertIn("不可用", await self.f.read_file(self.e))
        self.assertEqual((folder / "index.json").read_text(encoding="utf8"), marker)

    async def test_bad_or_binary_input_does_not_enter_history(self):
        path = self.sample("invalid plain text, not a pdf")
        with self.assertLogs("offline-test", level="WARNING") as logs:
            await self.f.on_file(Event(parts=[Upload(path, "private.pdf")]))
        self.assertNotIn("private.pdf", str(logs.output))
        self.assertNotIn("private", await self.f.read_file(self.e))
        for ext in (".exe", ".xlsx"):
            with self.assertRaises((ValueError, BadZipFile)):
                extract(path, ext)
        path.write_bytes(b"\xff\xfe\x00")
        with self.assertRaises(ValueError):
            extract(path, ".txt")
        with self.assertRaises(ValueError):
            extract(self.sample("a" * (MAX_CHARS + 1)), ".txt")

    def test_local_html_and_archive_limits(self):
        html = "<head><title>Skip</title></head><body>visible<script>hidden</script><style>x{}</style></body>"
        self.assertEqual(extract(self.sample(html), ".html"), "visible")
        path = self.root / "file.zip"
        with ZipFile(path, "w") as z:
            for i in range(3001):
                z.writestr(str(i), b"")
        with self.assertRaisesRegex(ValueError, "压缩文档过大"):
            extract(path, ".docx")

    def test_office_with_real_local_parsers(self):
        from docx import Document
        from openpyxl import Workbook
        from pptx import Presentation

        file = self.root / "unnamed.bin"
        doc = Document()
        doc.add_paragraph("文字段落")
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "表格单元"
        doc.save(str(file))
        text = extract(file, ".docx")
        self.assertIn("文字段落", text)
        self.assertIn("表格单元", text)
        slides = Presentation()
        slide = slides.slides.add_slide(slides.slide_layouts[0])
        slide.shapes.title.text = "主题"
        slides.save(str(file))
        self.assertIn("主题", extract(file, ".pptx"))
        book = Workbook()
        book.active.append(["清单", 1, "=1+2"])
        book.save(str(file))
        book.close()
        text = extract(file, ".xlsx")
        self.assertIn("清单", text)
        self.assertNotIn("=1+2", text)

    async def test_official_deepseek_gate(self):
        upload = Upload(self.sample())
        self.ctx.provider.provider_config["api_base"] = "https://example.com/"
        e = Event(parts=[upload])
        await self.f.on_file(e)
        self.assertEqual(upload.reads, 0)
        self.assertEqual(await self.f.read_file(e), common.MODEL_MISSING)

    async def test_guard_against_corrupt_document(self):
        folder = self.f.owner.folder(self.f.data, DM)
        key = files.store_document(folder, "doc.txt", "初始内容")
        (folder / f"{key}.txt").write_text("替换内容", encoding="utf8")
        self.assertIn("不可用", await self.f.read_file(self.e, key))

    async def test_pdf_text_in_real_worker(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        path = self.root / "sample.pdf"
        writer = PdfWriter()
        page = writer.add_blank_page(width=300, height=100)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        data = DecodedStreamObject()
        data.set_data(b"BT /F1 12 Tf 10 30 Td (Offline PDF test) Tj ET")
        page[NameObject("/Contents")] = data
        writer.write(path)
        await self.f.on_file(Event(parts=[Upload(path, "demo.pdf")]))
        self.assertIn("Offline PDF test", await self.f.read_file(self.e, "demo"))
