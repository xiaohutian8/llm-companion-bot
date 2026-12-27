import asyncio
import datetime as dt
import json
from types import SimpleNamespace as Obj
from unittest.mock import patch

from .fixtures import CONFIG, DM, GROUP, Event, Fixture, Plain, common, core

MIN = dt.timedelta(minutes=1)


class Boundaries(Fixture):
    async def test_no_private_data_in_group_or_another_chat(self):
        await self.c.on_any(self.e)
        (self.c.folder / "diary.md").write_text("2026-04-30 主人备忘\n", encoding="utf8")
        self.ctx.history = [{"role": "user", "content": "私密内容"}]
        private = Obj(system_prompt="base")
        await self.c.stable_context(self.e, private)
        self.assertIn("主人备忘", private.system_prompt)
        for event in self.others + [Event("local:FriendMessage:another")]:
            req = Obj(system_prompt="base")
            await self.c.stable_context(event, req)
            self.assertNotIn("主人备忘", req.system_prompt)
            self.assertNotIn("私密内容", req.system_prompt)
            if event.get_group_id():
                self.assertIn("群聊", req.system_prompt)
            else:
                self.assertEqual("base", req.system_prompt)
            self.assertEqual(await self.c.remind_me(event, 15, "备忘"), common.DENIED)
        self.assertEqual(self.ctx.reads, [])
        self.assertNotIn("reminders", self.c.state)

    async def test_empty_owner_or_unknown_platform_disables_private_features(self):
        for config in ({}, {"owner_id": "owner"}, {"owner_platform_id": "local"}):
            c = core.CompanionCore(self.ctx, config)
            await c.on_any(self.e)
            await c.initialize()
            self.assertFalse(c.umo)
            self.assertIsNone(c._task)
            self.assertEqual(await c.remind_me(self.e, 5, "test"), common.DENIED)
        self.assertFalse(self.c.owner.valid_origin("local:GroupMessage:owner"))
        self.assertFalse(self.c.owner.valid_origin("local:FriendMessage:"))

    async def test_unverified_legacy_data_ignored_and_new_owners_isolated(self):
        legacy = self.c.data / "state.json"
        legacy.write_text(json.dumps({"owner_umo": GROUP}), encoding="utf8")
        (self.c.data / "diary.md").write_text("旧版秘密", encoding="utf8")
        await self.c.on_any(self.e)
        await self.c.remind_me(self.e, 10, "主人事项")
        self.assertEqual(self.c._diary_tail(7), "")
        self.assertEqual(json.loads(legacy.read_text(encoding="utf8"))["owner_umo"], GROUP)
        other = core.CompanionCore(self.ctx, {**CONFIG, "owner_id": "new"})
        self.assertFalse(other.umo)
        await other.on_any(Event("local:FriendMessage:new", "new"))
        self.assertNotIn("reminders", other.state)
        self.assertNotEqual(self.c.folder, other.folder)
        restored = core.CompanionCore(self.ctx, CONFIG)
        self.assertEqual(restored.umo, DM)
        self.assertEqual(restored.state["reminders"][0]["note"], "主人事项")

    async def test_corrupt_state_is_not_overwritten(self):
        await self.c.on_any(self.e)
        p = self.c.folder / "state.json"
        p.write_text("{", encoding="utf8")
        with self.assertLogs("offline-test", level="WARNING"):
            new = core.CompanionCore(self.ctx, CONFIG)
            await new.on_any(self.e)
        self.assertFalse(new.umo)
        self.assertEqual(p.read_text(encoding="utf8"), "{")

    async def test_non_deepseek_provider_cannot_receive_plugin_context(self):
        await self.c.on_any(self.e)
        (self.c.folder / "diary.md").write_text("2026-05-01 日记", encoding="utf8")
        for base, model, override in (
            ("https://example.org", "deepseek-flash", None),
            ("https://api.deepseek.com", "other", None),
            ("https://api.deepseek.com", "deepseek-flash", "other"),
        ):
            self.ctx.provider.provider_config["api_base"] = base
            self.ctx.provider.model = model
            req = Obj(system_prompt="", model=override)
            await self.c.stable_context(self.e, req)
            self.assertEqual(req.system_prompt, "")
        self.assertFalse(self.ctx.provider.calls)

    async def test_group_wakes_are_opt_in_capped_and_never_bind_an_owner(self):
        event = Event(GROUP, "other")
        await self.c.on_any(event)
        self.assertFalse(event.is_at_or_wake_command)
        c = core.CompanionCore(self.ctx, {**CONFIG, "group_free_talk": True, "bot_names": "小鲸"})
        for n in range(11):
            event = Event(GROUP, "other")
            await c.on_any(event)
            self.assertEqual(event.is_at_or_wake_command, n < 10)
        owner_event = Event(GROUP)
        await c.on_any(owner_event)
        self.assertTrue(owner_event.is_at_or_wake_command)
        self.assertEqual(c.umo, "")
        self.assertFalse(c.binding.exists())

    async def test_silence_only_suppresses_exact_marker_in_group(self):
        for event, text, kept in (
            (Event(GROUP), " [沉默] ", False),
            (Event(GROUP), "这里的 [沉默] 是标记", True),
            (Event(), "[沉默]", True),
        ):
            event.result.chain = [Plain(text)]
            await self.c.drop_silence(event)
            self.assertEqual(bool(event.result.chain), kept)


class Schedule(Fixture):
    async def test_cross_midnight_and_same_day_sleep(self):
        for bed, wake, asleep in (
            ("23:00", "07:00", {23, *range(7)}),
            ("03:00", "11:00", set(range(3, 11))),
        ):
            self.c.sleep_at, self.c.wake_at = bed, wake
            for h in range(24):
                t = self.now.replace(hour=h)
                self.assertEqual(self.c._asleep(t), h in asleep)
                begin, end = self.c._cycle(t)
                self.assertEqual(begin <= t < end, h not in asleep)
        self.c.sleep_at, self.c.wake_at = "23:00", "07:00"
        before = self.now.replace(hour=23, minute=50)
        self.assertEqual(self.c._cycle(before), self.c._cycle(before + 20 * MIN))
        with self.assertLogs("offline-test", level="WARNING"):
            invalid = core.CompanionCore(self.ctx, {**CONFIG, "sleep_at": "1pm", "wake_at": "26:00"})
        self.assertEqual(invalid.sleep_at, "03:00")

    async def test_slots_stay_in_waking_window_even_at_midnight(self):
        await self.c.on_any(self.e)
        for bed, wake in (("03:25", "11:17"), ("23:00", "07:00"), ("07:01", "07:00")):
            self.c.sleep_at, self.c.wake_at = bed, wake
            begin, end = self.c._cycle(self.now)
            for _ in range(8):
                self.c._plan(begin, begin, end)
                for t in self.c.state["plan"]:
                    moment = dt.datetime.fromisoformat(t)
                    self.assertTrue(begin < moment < end)
                    self.assertFalse(self.c._asleep(moment))

    async def test_same_night_writes_once_no_repeat_on_quiet_day(self):
        await self.c.on_any(self.e)
        self.ctx.history = [{"role": "user", "content": [{"type": "text", "text": "我准备考试"}]}]
        self.now += dt.timedelta(hours=14)
        await self.c._tick()
        self.now += 90 * MIN
        await self.c._tick()
        self.now += dt.timedelta(days=1)
        await self.c._tick()
        self.assertEqual(len(self.ctx.provider.calls), 1)
        self.assertIn("我准备考试", self.ctx.provider.calls[0]["prompt"])
        self.assertEqual(self.ctx.reads, [DM, DM])
        self.assertEqual(len(self.c._diary_tail(7).splitlines()), 1)

    async def test_bad_reminders_rejected_duplicate_ignored(self):
        await self.c.on_any(self.e)
        for m in (True, 0, -1, 4, 1441, "no", 42.5, None):
            self.assertIn("整数", await self.c.remind_me(self.e, m, "内容"))
        self.assertIn("提醒事项", await self.c.remind_me(self.e, 5, " "))
        await self.c.remind_me(self.e, 5, "测试")
        self.assertIn("已经", await self.c.remind_me(self.e, 5, "测试"))
        self.assertEqual(len(self.c.state["reminders"]), 1)
        with patch.object(self.c, "_save", side_effect=OSError()):
            self.assertIn("未设置", await self.c.remind_me(self.e, 5, "第二件事"))
        self.assertEqual(len(self.c.state["reminders"]), 1)

    async def test_alarm_at_night_and_failed_delivery_retried(self):
        self.now = self.now.replace(hour=3)
        await self.c.on_any(self.e)
        await self.c.remind_me(self.e, 5, "结束复习")
        self.now += 5 * MIN
        self.ctx.success = False
        await self.c._tick()
        await self.c._tick()
        self.assertEqual(len(self.ctx.sent), 1)
        self.assertTrue(self.c.state["reminders"])
        self.ctx.success = True
        self.now += 5 * MIN
        await self.c._tick()
        self.assertFalse(self.c.state["reminders"])
        await self.c._tick()
        self.assertEqual(len(self.ctx.sent), 2)
        self.assertTrue(all(m[0] == DM for m in self.ctx.sent))
        self.assertIn("结束复习", self.ctx.sent[-1][1])
        self.assertEqual(self.ctx.provider.calls, [])

    async def test_follow_up_once_and_never_to_a_group(self):
        for _ in range(3):
            await self.c.on_any(self.e)
            self.now += MIN
        self.now += 72 * MIN
        self.assertTrue(self.c._quiet(self.now))
        self.ctx.provider.answer = "群\n转发这一句"
        await self.c._tick()
        self.assertFalse(self.ctx.sent)
        self.assertFalse(self.c._quiet(self.now))
        self.ctx.provider.answer = "今天怎么样"
        await self.c._checkin(self.now)
        await self.c._checkin(self.now)
        self.assertEqual(self.ctx.sent, [(DM, "今天怎么样")])

    async def test_new_message_while_generating_cancels_stale_checkin(self):
        await self.c.on_any(self.e)
        self.now += 90 * MIN

        async def incoming():
            await self.c.on_any(self.e)

        self.ctx.provider.before_return = incoming
        await self.c._checkin(self.now)
        self.assertFalse(self.ctx.sent)
        self.assertNotIn("proactive_log", self.c.state)

    async def test_stale_conversation_or_rejected_send_not_logged(self):
        await self.c.on_any(self.e)
        self.now += 90 * MIN

        async def switch():
            self.ctx.cid = "c2"

        self.ctx.provider.before_return = switch
        await self.c._checkin(self.now)
        self.assertFalse(self.ctx.sent)
        self.ctx.provider.before_return = None
        self.ctx.success = False
        await self.c._checkin(self.now)
        self.assertNotIn("proactive_log", self.c.state)
        self.assertFalse(self.ctx.history)

    async def test_reread_history_and_do_not_repeat_on_write_error(self):
        await self.c.on_any(self.e)
        self.now += 90 * MIN

        async def append():
            self.ctx.history.append({"role": "user", "content": "新消息"})

        self.ctx.provider.before_return = append
        await self.c._checkin(self.now)
        self.assertEqual(self.ctx.history[0]["content"], "新消息")
        self.assertEqual(self.ctx.history[1]["role"], "assistant")
        self.now += 10 * MIN
        await self.c.on_any(self.e)
        self.now += 90 * MIN
        self.ctx.provider.answer = "周末去散步吗"
        self.ctx.raise_on_history_write = True
        with self.assertLogs("offline-test", level="WARNING"):
            await self.c._checkin(self.now)
        await self.c._checkin(self.now)
        self.assertEqual(len(self.ctx.sent), 2)

    async def test_background_task_shutdown(self):
        await self.c.initialize()
        await asyncio.sleep(0)
        task = self.c._task
        self.assertIsNotNone(task)
        await self.c.initialize()
        self.assertIs(task, self.c._task)
        await self.c.terminate()
        self.assertTrue(task.done())

    async def test_after_midnight_video_joins_previous_waking_day(self):
        await self.c.on_any(self.e)
        path = self.c._video_log()
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(
            "2026-05-01 02:00 旧视频\n2026-05-02 01:00 新视频\n2026-05-02 04:00 下次\n", encoding="utf8"
        )
        self.now += 14 * 60 * MIN
        await self.c._tick()
        text = self.ctx.provider.calls[0]["prompt"]
        self.assertIn("新视频", text)
        self.assertNotIn("旧视频", text)
        self.assertNotIn("下次", text)

    async def test_list_cancel_reminders_only_in_private_and_persist(self):
        await self.c.on_any(self.e)
        result = await self.c.remind_me(self.e, 15, "复习韩语")
        ticket = result.split()[-1]
        self.assertEqual(len(ticket), 8)
        for e in self.others:
            self.assertEqual([n async for n in self.c.list_reminders(e)], [common.DENIED])
            self.assertEqual([n async for n in self.c.cancel_reminder(e, ticket)], [common.DENIED])
        rows = [n async for n in self.c.list_reminders(self.e)]
        self.assertIn("复习韩语", rows[0])
        self.assertIn(ticket, rows[0])
        await anext(self.c.cancel_reminder(self.e, ticket[:4]))
        self.assertEqual(len(self.c.state["reminders"]), 1)
        with patch.object(self.c, "_save", side_effect=OSError()):
            self.assertIn("失败", await anext(self.c.cancel_reminder(self.e, ticket)))
        self.assertEqual(len(self.c.state["reminders"]), 1)
        self.assertIn("已取消", await anext(self.c.cancel_reminder(self.e, ticket)))
        new = core.CompanionCore(self.ctx, CONFIG)
        self.assertEqual(new.state["reminders"], [])
        self.assertFalse(self.ctx.provider.calls)

    async def test_history_received_during_delivery_survives(self):
        await self.c.on_any(self.e)
        self.now += 90 * MIN

        async def send(umo, chain):
            self.ctx.history.append({"role": "user", "content": "发送期间收到的消息"})
            return True

        self.ctx.send_message = send
        await self.c._checkin(self.now)
        self.assertEqual(self.ctx.history[0]["content"], "发送期间收到的消息")
        self.assertEqual(self.ctx.history[-1]["role"], "assistant")

    async def test_disabled_diary_skips_injection_and_writes(self):
        c = core.CompanionCore(self.ctx, {**CONFIG, "diary_enabled": False})
        c._now = lambda: self.now
        await c.on_any(self.e)
        self.ctx.history = [{"role": "user", "content": "内容"}]
        (c.folder / "diary.md").write_text("2026-05-01 已有记忆", encoding="utf8")
        self.now += 14 * 60 * MIN
        await c._tick()
        req = Obj(system_prompt="")
        await c.stable_context(self.e, req)
        self.assertEqual(req.system_prompt, "")
        self.assertFalse(self.ctx.provider.calls)
