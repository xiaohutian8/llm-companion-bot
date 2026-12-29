"""Run a real reminder cycle with a fake clock, local storage and an in-memory chat platform."""

import asyncio
import datetime as dt
import tempfile
from pathlib import Path
from unittest.mock import patch

from tests.fixtures import CONFIG, DM, GROUP, Context, Event, Tools, common, core


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


async def demonstrate() -> None:
    """Exercise the actual plugin, including persistence, permissions and duplicate suppression."""
    with tempfile.TemporaryDirectory(prefix="companion-demo-") as folder:
        root = Path(folder)
        # Fixed UTC clock so Windows also works without installing a time zone database.
        with (
            patch.object(Tools, "get_data_dir", side_effect=lambda name: root / name),
            patch.object(core, "timezone", return_value=dt.UTC),
        ):
            await scenario()


async def scenario() -> None:
    config = {**CONFIG, "proactive": False, "diary_enabled": False}
    now = dt.datetime(2026, 5, 1, 14, tzinfo=dt.UTC)
    owner = Event()
    note = "去取快递"
    print("本地演示 · 模拟时钟和聊天平台 · 没有真实消息或模型请求")
    first = core.CompanionCore(Context(), config)
    try:
        first._now = lambda: now
        await first.on_any(owner)
        answer = await anext(first.create_reminder(owner, f"20 {note}"))
        print("14:00  主人私聊  /提醒 20 去取快递")
        print("       插件回复 ", answer)
        check("14:20" in answer, "提醒未正确创建")
        before = [line async for line in first.list_reminders(owner)]
    finally:
        await first.terminate()

    # Restore from disk without reusing the first instance or its chat context.
    platform = Context()
    bot = core.CompanionCore(platform, config)
    try:
        restored = [line async for line in bot.list_reminders(owner)]
        check(restored == before and len(restored) == 1 and note in restored[0], "重启恢复失败")
        print("14:01  重启插件 ", restored[0].splitlines()[0])
        group = [line async for line in bot.list_reminders(Event(GROUP))]
        check(group == [common.DENIED], "群聊不应读取私聊提醒")
        print("14:02  群聊查列表", group[0])
        bot._now = lambda: now + dt.timedelta(minutes=3)
        code = restored[0].split()[0]
        moved = await anext(bot.move_reminder(owner, f"{code} 14:25"))
        check(code in moved and "14:25" in moved, "改期失败")
        print("14:03  修改时间 ", moved)
        await bot._remind(now + dt.timedelta(minutes=24))
        check(not platform.sent, "提前投递了提醒")
        due = now + dt.timedelta(minutes=25)
        await bot._remind(due)
        check(len(platform.sent) == 1, "未按时投递")
        destination, message = platform.sent[0]
        check(destination == DM and note in message, "提醒内容或目标有误")
        print("14:25  主人私聊 ", message.replace("\n", " "))
        await bot._remind(due + dt.timedelta(seconds=30))
        check(len(platform.sent) == 1 and not bot.state.get("reminders"), "重复投递")
        check(not platform.provider.calls, "到期通知不应调用模型")
        print("14:25:30  再次检查，没有重复投递。")
    finally:
        await bot.terminate()


if __name__ == "__main__":
    asyncio.run(demonstrate())
