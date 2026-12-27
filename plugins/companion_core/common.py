"""三件插件共用的会话边界。此模块没有注册钩子，单独导入不会启动定时任务。"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import os
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from astrbot.api import logger
from astrbot.api.event import MessageChain
from astrbot.core.utils.session_lock import session_lock_manager

DENIED = "这个功能仅在已配置的主人私聊中可用。"
MODEL_MISSING = "请为当前会话配置官方 DeepSeek 模型。"


def digest(*values: str) -> str:
    return hashlib.sha256(json.dumps(values, ensure_ascii=False).encode("utf8")).hexdigest()[:32]


@dataclass(frozen=True)
class Owner:
    user: str
    platform: str

    @classmethod
    def from_config(cls, config):
        return cls(
            str(config.get("owner_id") or "").strip(), str(config.get("owner_platform_id") or "").strip()
        )

    def matches(self, event) -> bool:
        return bool(
            self.user
            and self.platform
            and event.get_platform_id() == self.platform
            and event.get_sender_id() == self.user
            and str(event.get_self_id()) != self.user
        )

    def valid_origin(self, umo: str) -> bool:
        if not isinstance(umo, str) or not self.platform or not self.user:
            return False
        parts = umo.split(":", 2)
        return (
            len(parts) == 3
            and parts[0] == self.platform
            and parts[1] == "FriendMessage"
            and bool(parts[2].strip())
            and umo.isprintable()
        )

    def private(self, event) -> bool:
        return bool(
            self.matches(event)
            and event.is_private_chat()
            and not event.get_group_id()
            and self.valid_origin(event.unified_msg_origin)
        )

    def folder(self, root: Path, umo: str) -> Path:
        if not self.valid_origin(umo):
            raise ValueError("无效的私聊标识")
        return root / "private" / digest(self.user, self.platform, umo)


def deepseek(context, umo: str, request=None):
    """只在当前会话明确选用官方 DeepSeek 时，才向模型提供插件数据。"""
    provider = context.get_using_provider(umo=umo)
    if not provider:
        return None
    config = provider.provider_config
    base = str(config.get("api_base", "")).strip().rstrip("/")
    if base not in {
        "https://api.deepseek.com",
        "https://api.deepseek.com/v1",
        "https://api.deepseek.com/beta",
    }:
        return None
    if not str(provider.get_model()).startswith("deepseek-"):
        return None
    override = getattr(request, "model", None)
    if override and not str(override).startswith("deepseek-"):
        return None
    return provider


def timezone(config):
    try:
        return ZoneInfo(str(config.get("timezone") or "Asia/Shanghai"))
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning("[companion] 无法识别时区，已使用 UTC。Windows 请安装 tzdata。")
        return dt.timezone.utc


def write_file(path: Path, text: str):
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf8", dir=path.parent, suffix=".tmp", delete=False
        ) as f:
            temp = Path(f.name)
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def read_state(path: Path) -> dict:
    try:
        record = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    if not isinstance(record, dict):
        raise ValueError("本机状态格式错误")
    return record


def save_state(path: Path, obj: dict):
    write_file(path, json.dumps(obj, ensure_ascii=False, indent=2))


def tail(path: Path, limit: int = 16000) -> str:
    """只读取最近一段，避免不断把整本日记加载进内存。"""
    try:
        with path.open("rb") as f:
            offset = max(0, f.seek(0, os.SEEK_END) - limit * 4)
            f.seek(offset)
            text = f.read().decode("utf8", errors="ignore")
            if offset:
                text = text.partition("\n")[2]
            return text[-limit:]
    except FileNotFoundError:
        return ""


async def conversation(context, umo: str):
    mgr = context.conversation_manager
    cid = await mgr.get_curr_conversation_id(umo)
    if not cid:
        return None, []
    conv = await mgr.get_conversation(umo, cid)
    if conv is None:
        return None, []
    history = conv.history or []
    if isinstance(history, str):
        history = json.loads(history)
    if not isinstance(history, list):
        raise ValueError("无法读取本轮历史")
    return cid, history


async def send_private(
    context,
    owner: Owner,
    umo: str,
    text: str,
    cid: str | None,
    *,
    still_current: Callable[[], bool],
) -> bool:
    """仅后台任务调用。使用与 AstrBot 同一把会话锁，不把生成前的旧历史写回。"""
    if not text.strip() or not owner.valid_origin(umo):
        return False
    async with session_lock_manager.acquire_lock(umo):
        latest = await context.conversation_manager.get_curr_conversation_id(umo)
        if latest != cid or not still_current():
            return False
        async with asyncio.timeout(30):
            if not await context.send_message(umo, MessageChain().message(text)):
                return False
        if cid:
            try:
                async with asyncio.timeout(5):
                    current_id, history = await conversation(context, umo)
                    if current_id == cid:
                        history = [*history, {"role": "assistant", "content": text}]
                        await context.conversation_manager.update_conversation(umo, cid, history=history)
            except Exception:
                # 平台已接收消息。历史写入失败时不要重发。
                logger.warning("[companion] 已交给平台，未能同步本机历史。")
        return True


async def run_tool(*argv: str, timeout: float) -> bytes:
    """运行本地转换器。取消或到时就结束进程，stderr 中可能有路径，不写日志。"""
    process = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    io = asyncio.create_task(process.communicate())
    try:
        data, _ = await asyncio.wait_for(asyncio.shield(io), timeout)
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await io
    if process.returncode:
        raise ValueError("文档或视频转换未完成")
    return data
