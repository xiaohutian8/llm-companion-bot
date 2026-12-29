"""Import the real 4.29.4 decorators and bundled plugins under an empty, temporary AstrBot root."""

import asyncio
import contextlib
import importlib
import logging
import os
import pathlib
import sys
import tempfile
import types

from package_plugins import build


def main():
    os.environ.update(DEEPSEEK_API_KEY="", FEISHU_APP_ID="", FEISHU_APP_SECRET="")
    with tempfile.TemporaryDirectory() as home, contextlib.chdir(home):
        verify(home)


def verify(home):
    root = pathlib.Path(home)
    os.environ["ASTRBOT_ROOT"] = home
    sys.path.insert(0, home)
    plugins = root / "data" / "plugins"
    plugins.mkdir(parents=True)
    (root / "data" / "__init__.py").touch()
    (plugins / "__init__.py").touch()
    import astrbot.api.message_components as Comp
    from astrbot.core.platform.message_session import MessageSession
    from astrbot.core.star import star_map
    from astrbot.core.star.filter.command import CommandFilter
    from astrbot.core.star.star_manager import PluginManager
    from astrbot.core.star.updater import _PluginUpdater

    updater = _PluginUpdater()
    for path in build(root / "dist"):
        destination = plugins / path.stem
        updater._extract_plugin_archive(str(path), str(destination))
        assert PluginManager._get_plugin_dir_name_from_metadata(str(destination)) == path.stem
        assert (destination / "_conf_schema.json").is_file()
        assert (destination / "requirements.txt").is_file()
        print("SDK archive OK", path.name)

    modules = [
        importlib.import_module("data.plugins." + s + ".main")
        for s in ["companion_core", "file_reader", "video_digest"]
    ]
    print("Imported", [m.__name__ for m in modules])
    registered = {v.name for k, v in star_map.items() if k.startswith("data.plugins.")}
    assert registered == {"companion_core", "file_reader", "video_digest"}
    from unittest.mock import AsyncMock, Mock

    class Event:
        message_str = "test"
        unified_msg_origin = "local:FriendMessage:tester"
        is_at_or_wake_command = False

        def get_message_str(self):
            return self.message_str

        def get_group_id(self):
            return ""

        def get_platform_id(self):
            return "local"

        def get_sender_id(self):
            return "tester"

        def get_self_id(self):
            return "test-bot"

        def is_private_chat(self):
            return True

        def plain_result(self, text):
            return text

        def get_messages(self):
            return [Comp.File(name="doc.txt", file=str(root / "sample.txt"))]

        def set_extra(self, k, v):
            setattr(self, k, v)

        def get_extra(self, k):
            return getattr(self, k, None)

    async def run():
        event = Event()
        cfg = {"owner_id": "tester", "owner_platform_id": "local", "timezone": "Asia/Shanghai"}
        provider = Mock(provider_config={"api_base": "https://api.deepseek.com/v1"})
        provider.get_model.return_value = "deepseek-flash"
        provider.text_chat = AsyncMock(return_value=types.SimpleNamespace(completion_text="test reply"))
        context = Mock()
        context.get_using_provider.return_value = provider
        context.send_message = AsyncMock(return_value=True)
        context.conversation_manager.get_curr_conversation_id = AsyncMock(return_value=None)
        message = MessageSession.from_str(event.unified_msg_origin)
        assert str(message) == event.unified_msg_origin
        c = modules[0].CompanionCore(context, cfg)
        f = modules[1].FileReader(context, cfg)
        v = modules[2].VideoDigest(context, cfg)
        (root / "sample.txt").write_text("测试文档", encoding="utf-8")
        await c.on_any(event)
        assert "已设置" in await c.remind_me(event, 20, "测试提醒")
        row = await anext(c.list_reminders(event))
        assert "测试提醒" in row
        assert "已取消" in (await anext(c.cancel_reminder(event, row.split()[0])))

        async def command(name, handler, args):
            md = types.SimpleNamespace(handler=handler)
            parser = CommandFilter(name, handler_md=md)
            event.is_at_or_wake_command = True
            event.message_str = name + " " + args
            assert parser.filter(event, {})
            return await anext(handler(c, event, **event.get_extra("parsed_params")))

        created = await command("提醒", type(c).create_reminder, "25 TOPIK 第三课")
        code = created.split()[-1]
        assert "TOPIK 第三课" in await anext(c.list_reminders(event))
        moved = await command("改提醒", type(c).move_reminder, f"{code} 18:30")
        assert "18:30" in moved and code in moved
        assert "已取消" in await anext(c.cancel_reminder(event, code))
        event.is_at_or_wake_command = False
        event.message_str = "test"
        await f.on_file(event)
        assert "测试文档" in await f.read_file(event, "doc")
        assert "15" in await v.watch_video(event)
        await c.initialize()
        await c.terminate()
        await v.terminate()
        context.send_message.assert_not_called()
        provider.text_chat.assert_not_called()
        print("Actual SDK plugin load/private binding/LLM tools and local file OK. No live contacts.")

    asyncio.run(run())
    logging.shutdown()


if __name__ == "__main__":
    main()
