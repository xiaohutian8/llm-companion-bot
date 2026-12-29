import datetime as dt
from unittest.mock import patch
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .fixtures import CONFIG, DM, Event, Fixture, common, core


class ReminderCommands(Fixture):
    async def create(self, text):
        return await anext(self.c.create_reminder(self.e, text))

    async def move(self, text):
        return await anext(self.c.move_reminder(self.e, text))

    async def test_no_provider_first_command_move_and_fire_once_after_restart(self):
        self.ctx.provider = None
        created = await self.create("25 复习 TOPIK  第三课")
        self.assertIn("05-01 13:25", created)
        code = created.split()[-1]
        self.now += dt.timedelta(minutes=15)
        self.assertIn("13:45", await self.move(f"{code.upper()} 30"))
        restarted = core.CompanionCore(self.ctx, CONFIG)
        self.assertEqual(restarted.umo, DM)
        listing = await anext(restarted.list_reminders(self.e))
        self.assertIn(code, listing)
        self.assertIn("复习 TOPIK 第三课", listing)
        await restarted._remind(self.now + dt.timedelta(minutes=10))
        self.assertFalse(self.ctx.sent)
        for minutes in (30, 31):
            await restarted._remind(self.now + dt.timedelta(minutes=minutes))
        self.assertEqual(len(self.ctx.sent), 1)
        self.assertEqual(self.ctx.sent[0][0], DM)
        self.assertIn("复习 TOPIK 第三课", self.ctx.sent[0][1])

    async def test_next_clock_and_cancel_by_same_id(self):
        self.now = self.now.replace(hour=23, minute=57, second=58)
        created = await self.create("0：02 睡觉")
        self.assertIn("05-02 00:02", created)
        code = created.split()[-1]
        self.assertIn("05-01 23:59", await self.move(f"{code} 23:59"))
        self.assertIn("05-02 23:57", await self.move(f"{code} 23:57"))
        self.assertIn("已取消", await anext(self.c.cancel_reminder(self.e, code)))
        self.assertFalse(self.c.state["reminders"])

    async def test_never_disclose_and_never_bind_to_unverified_chat(self):
        for event in self.others:
            self.assertEqual(await anext(self.c.create_reminder(event, "25 私人")), common.DENIED)
        self.assertFalse(self.c.umo)
        code = (await self.create("25 私人")).split()[-1]
        for event in [*self.others, Event("local:FriendMessage:another")]:
            self.assertEqual(await anext(self.c.create_reminder(event, "25 其他")), common.DENIED)
            self.assertEqual(await anext(self.c.move_reminder(event, f"{code} 18:30")), common.DENIED)
        self.assertEqual(len(self.c.state["reminders"]), 1)
        self.assertFalse(self.ctx.provider.calls)

    async def test_reject_invalid_incomplete_and_model_clock_input(self):
        for args in ("", "25", "4 早", "1441 迟", "24:00 晚", "0:1 缺位", "23:60 错", "5 " + "长" * 101):
            self.assertNotIn("已设置", await self.create(args))
        self.assertIn("整数", await self.c.remind_me(self.e, "18:00", "晚饭"))
        self.assertFalse(self.c.state.get("reminders"))

    async def test_rejected_edits_are_atomic(self):
        code = (await self.create("25 喝水")).split()[-1]
        await self.create("60 喝水")
        before = await anext(self.c.list_reminders(self.e))
        for text in (code, f"{code[:4]} 35", f"{code} 0", f"{code} 18:00 20", f"{code} 60"):
            self.assertNotIn("已改好", await self.move(text))
        self.c._inflight.add(code)
        self.assertIn("正在发送", await self.move(f"{code} 40"))
        self.c._inflight.clear()
        with patch.object(self.c, "_save", side_effect=OSError):
            self.assertIn("失败", await self.move(f"{code} 40"))
        self.assertEqual(before, await anext(self.c.list_reminders(self.e)))
        self.assertEqual(before, await anext(core.CompanionCore(self.ctx, CONFIG).list_reminders(self.e)))

    async def test_legacy_id_survives_change_and_reuse_of_old_time(self):
        await self.c.on_any(self.e)
        old = {"at": self.now.replace(minute=25).isoformat(), "note": "收衣服"}
        self.c.state["reminders"] = [old]
        legacy = common.digest(old["at"], old["note"])[:8]
        self.assertIn(legacy, await self.move(f"{legacy} 18:30"))
        other = (await self.create("25 收衣服")).split()[-1]
        self.assertNotEqual(legacy, other)
        self.assertIn("已取消", await anext(self.c.cancel_reminder(self.e, legacy)))
        self.assertEqual(core.alarm_id(self.c.state["reminders"][0]), other)

    async def test_at_capacity_can_still_move(self):
        for i in range(20):
            code = (await self.create(f"30 第 {i} 项")).split()[-1]
        self.assertIn("20 条", await self.create("30 满了"))
        self.assertIn("已改好", await self.move(f"{code} 35"))
        self.assertEqual(len(self.c.state["reminders"]), 20)

    def test_clock_change_and_elapsed_minutes(self):
        try:
            zone = ZoneInfo("America/New_York")
        except ZoneInfoNotFoundError:
            self.skipTest("Time zone database unavailable")
        spring = dt.datetime(2026, 3, 8, 1, 55, tzinfo=zone)
        with self.assertRaises(ValueError):
            core.reminder_time("02:30", spring)
        self.assertEqual(core.reminder_time("10", spring).strftime("%H:%M"), "03:05")
        autumn = dt.datetime(2026, 11, 1, 1, 55, tzinfo=zone)
        result = core.reminder_time("01:10", autumn)
        self.assertEqual(result.timestamp() - autumn.timestamp(), 15 * 60)
