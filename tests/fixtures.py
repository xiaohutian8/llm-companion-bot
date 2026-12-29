"""最小 AstrBot 接口替身。插件以正常的相对导入路径加载。"""

import datetime as dt
import importlib
import json
import logging
import sys
import tempfile
import types
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch

CONFIG = {"owner_id": "owner", "owner_platform_id": "local", "timezone": "Asia/Shanghai"}
DM = "local:FriendMessage:owner"
GROUP = "local:GroupMessage:group"


class Plain:
    def __init__(self, text):
        self.text = text


class Chain:
    def message(self, text):
        self.text = text
        return self


class Upload:
    def __init__(self, path, name="notes.txt"):
        self.path = path
        self.name = name
        self.reads = 0

    async def get_file(self):
        self.reads += 1
        return str(self.path)


class Video:
    def __init__(self, path):
        self.path = path
        self.reads = 0

    async def convert_to_file_path(self):
        self.reads += 1
        return str(self.path)


class Event:
    def __init__(self, origin=DM, sender="owner", parts=None, mid="m1"):
        self.unified_msg_origin = origin
        self.sender = sender
        self.parts = parts or []
        self.extra = {}
        self.message_str = "一条消息"
        self.is_at_or_wake_command = False
        self.result = Obj(chain=[])
        self.message_obj = Obj(message_id=mid)

    def plain_result(self, text):
        return text

    def get_platform_id(self):
        return self.unified_msg_origin.partition(":")[0]

    def is_private_chat(self):
        return ":FriendMessage:" in self.unified_msg_origin

    def get_group_id(self):
        return "" if self.is_private_chat() else "group"

    def get_sender_id(self):
        return self.sender

    def get_self_id(self):
        return "this-bot"

    def get_messages(self):
        return self.parts

    def get_result(self):
        return self.result

    def get_extra(self, k):
        return self.extra.get(k)

    def set_extra(self, k, v):
        self.extra[k] = v


class Star:
    def __init__(self, context):
        self.context = context


class Provider:
    def __init__(self):
        self.provider_config = {"api_base": "https://api.deepseek.com/v1"}
        self.model = "deepseek-flash"
        self.answer = "这是模拟回复。"
        self.calls = []
        self.before_return = None

    def get_model(self):
        return self.model

    async def text_chat(self, **kwargs):
        self.calls.append(kwargs)
        if self.before_return:
            await self.before_return()
        return Obj(completion_text=self.answer)


class Context:
    def __init__(self):
        self.provider = Provider()
        self.conversation_manager = self
        self.sent = []
        self.success = True
        self.history = []
        self.cid = "c1"
        self.reads = []
        self.stt = None
        self.raise_on_history_write = False

    def get_using_provider(self, umo):
        return self.provider

    def get_using_stt_provider(self, umo):
        return self.stt

    async def get_curr_conversation_id(self, umo):
        self.reads.append(umo)
        return self.cid

    async def get_conversation(self, umo, cid):
        return Obj(history=json.dumps(self.history))

    async def update_conversation(self, umo, cid, history):
        if self.raise_on_history_write:
            raise OSError("private error")
        self.history = history

    async def send_message(self, umo, chain):
        self.sent.append((umo, chain.text))
        return self.success


def decorator(*args, **kwargs):
    def decorate(f):
        return f

    return decorate


@asynccontextmanager
async def lock(umo):
    yield


def load_plugins():
    class Tools:
        @staticmethod
        def get_data_dir(name):
            raise AssertionError("测试数据目录尚未初始化")

    modules = {
        n: types.ModuleType(n)
        for n in (
            "astrbot",
            "astrbot.api",
            "astrbot.api.star",
            "astrbot.api.event",
            "astrbot.api.message_components",
            "astrbot.core",
            "astrbot.core.utils",
            "astrbot.core.utils.session_lock",
            "astrbot.core.star.filter.command",
        )
    }
    api = modules["astrbot.api"]
    components = modules["astrbot.api.message_components"]
    star = modules["astrbot.api.star"]
    events = modules["astrbot.api.event"]
    modules["astrbot"].__dict__["api"] = api
    components.__dict__.update(Plain=Plain, File=Upload, Video=Video)
    api.__dict__.update(
        message_components=components,
        AstrBotConfig=dict,
        logger=logging.getLogger("offline-test"),
        star=star,
        event=events,
    )
    star.__dict__.update(Context=Context, Star=Star, StarTools=Tools, register=decorator)
    events.__dict__.update(
        AstrMessageEvent=Event,
        MessageChain=Chain,
        filter=Obj(
            event_message_type=decorator,
            on_llm_request=decorator,
            llm_tool=decorator,
            command=decorator,
            on_decorating_result=decorator,
            EventMessageType=Obj(ALL=1),
        ),
    )
    modules["astrbot.core.utils.session_lock"].__dict__["session_lock_manager"] = Obj(acquire_lock=lock)
    modules["astrbot.core.star.filter.command"].__dict__["GreedyStr"] = str
    with patch.dict(sys.modules, modules):
        return (
            Tools,
            *(
                importlib.import_module("plugins." + part)
                for part in (
                    "companion_core.main",
                    "file_reader.main",
                    "video_digest.main",
                    "companion_core.common",
                )
            ),
        )


Tools, core, files, video, common = load_plugins()


class Fixture(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

        def data(name):
            folder = self.root / name
            folder.mkdir(exist_ok=True)
            return folder

        p = patch.object(Tools, "get_data_dir", side_effect=data)
        p.start()
        self.addCleanup(p.stop)
        self.ctx = Context()
        self.e = Event()
        self.c = core.CompanionCore(self.ctx, CONFIG)
        self.f = files.FileReader(self.ctx, CONFIG)
        self.v = video.VideoDigest(self.ctx, CONFIG)
        self.now = dt.datetime(2026, 5, 1, 13, 0, tzinfo=self.c.tz)
        self.c._now = lambda: self.now
        self.others = [
            Event(GROUP),
            Event(GROUP, "other"),
            Event("local:FriendMessage:user", "other"),
            Event("second:FriendMessage:owner"),
            Event(sender=""),
            Event(sender="this-bot"),
        ]

    async def asyncTearDown(self):
        await self.c.terminate()
        await self.v.terminate()
