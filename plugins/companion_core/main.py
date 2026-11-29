"""companion_core：让聊天机器人像一个会主动找你、记得事情的朋友。

- 主动找主人聊天：每天随机几个时间点、热聊突然中断后、或者到了自己定的闹钟（remind_me）
- 每天睡前把当天的聊天写成几行“日记”，以后每次对话都带上，形成长期记忆
- 私聊和群聊是同一个人：每个会话能看到其他会话最近聊了什么
- 群里不被点名时由模型自己决定说不说话（回 [沉默] 就不发）
- 注入的系统提示词保持稳定，命中 DeepSeek 的前缀缓存，长对话不重复全价计费

只用 AstrBot 的通用接口（会话管理、send_message、LLM provider），不依赖具体聊天平台。
"""

import asyncio
import datetime as dt
import difflib
import json
import random
import re
from pathlib import Path
from zoneinfo import ZoneInfo

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star, StarTools, register

FALLBACK_PERSONA = "你是一个说话简短、有自己看法的朋友。"


@register("companion_core", "Junyi Shi", "主动聊天 + 日记记忆 + 跨会话上下文", "0.2.0")
class CompanionCore(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.owner = str(config.get("owner_id", "")).strip()
        self.names = [n.strip() for n in str(config.get("bot_names", "")).split(",") if n.strip()]
        self.tz = ZoneInfo(config.get("timezone", "Asia/Shanghai"))
        self.sleep_at = config.get("sleep_at", "03:00")
        self.wake_at = config.get("wake_at", "11:00")
        self.data = Path(StarTools.get_data_dir("companion_core"))
        self.state_path = self.data / "state.json"
        try:
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            self.state = {}
        self.other_wakes: dict[str, list[float]] = {}
        self.cross_cache: dict[str, tuple[float, str]] = {}
        self.owner_times: list[dt.datetime] = []  # owner DM times this run, for "chat went quiet"
        self._task = asyncio.create_task(self._loop())

    # ── helpers ──────────────────────────────────────────

    def _now(self) -> dt.datetime:
        return dt.datetime.now(self.tz)

    def _asleep(self, now: dt.datetime) -> bool:
        hm = now.strftime("%H:%M")
        return self.sleep_at <= hm < self.wake_at

    def _save(self):
        self.state_path.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")

    def _persona(self) -> str:
        f = self.data / "persona.md"
        return f.read_text(encoding="utf-8") if f.exists() else FALLBACK_PERSONA

    def _video_log(self) -> Path:
        # written by the video_digest plugin, if installed
        return self.data.parent / "video_digest" / "watched.md"

    # ── incoming events ──────────────────────────────────

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_any(self, event: AstrMessageEvent):
        if event.get_group_id() and event.get_sender_id() != event.get_self_id():
            # every group works the same: the bot sees every message and decides itself whether to
            # speak (answers [沉默] otherwise). @ / its name / the owner always get an answer.
            # Wakes from other people are capped so two bots in one group can't ping-pong forever.
            umo = event.unified_msg_origin
            now = asyncio.get_running_loop().time()
            named = event.is_at_or_wake_command or any(w in event.message_str for w in self.names)
            if event.get_sender_id() == self.owner:
                event.is_at_or_wake_command = True
                if not named:
                    event.set_extra("free_talk", True)
            elif not event.is_at_or_wake_command:
                recent = [t for t in self.other_wakes.get(umo, []) if now - t < 600]
                if len(recent) < 10:
                    event.is_at_or_wake_command = True
                    self.other_wakes[umo] = recent + [now]
                    if not named:
                        event.set_extra("free_talk", True)
        if event.get_group_id():
            groups = self.state.setdefault("group_umos", [])
            if event.unified_msg_origin not in groups:
                groups.append(event.unified_msg_origin)
                self._save()
        if event.is_private_chat() and event.get_sender_id() == self.owner:
            self.state["owner_umo"] = event.unified_msg_origin
            self.state["owner_last"] = self._now().isoformat()
            self.owner_times = self.owner_times[-20:] + [self._now()]
            self._save()

    async def _recent(self, umo: str, n: int, me: str = "你", other: str = "对方") -> list[str]:
        """Last n text lines of one chat's conversation, oldest first."""
        conv_mgr = self.context.conversation_manager
        cid = await conv_mgr.get_curr_conversation_id(umo)
        conv = await conv_mgr.get_conversation(umo, cid) if cid else None
        if not conv or not conv.history:
            return []
        history = json.loads(conv.history) if isinstance(conv.history, str) else list(conv.history)
        out = []
        for m in history:
            if m.get("role") not in ("user", "assistant"):
                continue
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(p.get("text", "") for p in c if isinstance(p, dict) and p.get("type") == "text")
            if not isinstance(c, str):
                continue
            c = re.sub(r"<system_reminder>.*?</system_reminder>", "", c, flags=re.S).strip()
            if c and "[沉默]" not in c:
                out.append(f"{me if m.get('role') == 'assistant' else other}：{c[:80]}")
        return out[-n:]

    @filter.on_llm_request()
    async def stable_context(self, event: AstrMessageEvent, req):
        # Everything added here goes into the system prompt and must stay stable between turns:
        # a system prompt that changes every message breaks DeepSeek's prefix cache, and then the
        # whole chat history is billed at full price. (Adding it to the user message instead would
        # get saved into the history and pile up.) So the group rule is constant text, the diary
        # changes once a day, and the cross-chat snapshot is only refreshed every 30 minutes.
        extra = ""
        if event.get_group_id():
            extra += ("\n\n群聊规矩：消息没点名叫你时，像群里的普通人一样，跟你有关、有话想接、"
                      "或者主人在跟你说话才回；否则只回 [沉默] 这几个字，别硬插话。")
        extra += "\n\n你的日记（最近几天发生的事，你都记得）：\n" + self._diary_tail(7)
        extra += await self._cross_chat(event)
        req.system_prompt = (req.system_prompt or "") + extra

    async def _cross_chat(self, event: AstrMessageEvent) -> str:
        """One person across chats: each chat sees a little of the others (cached 30 min)."""
        umo = event.unified_msg_origin
        now = asyncio.get_running_loop().time()
        cached = self.cross_cache.get(umo)
        if cached and now - cached[0] < 1800:
            return cached[1]
        text = ""
        try:
            if event.get_group_id():
                owner = self.state.get("owner_umo")
                lines = await self._recent(owner, 8, other="主人") if owner else []
                if lines:
                    text = ("\n\n你和主人最近的私聊（你自己记得的事；私聊内容别在群里直接说出来）：\n"
                            + "\n".join(lines))
            elif event.is_private_chat():
                for g in self.state.get("group_umos", [])[-2:]:
                    lines = await self._recent(g, 6, other="群友")
                    if lines:
                        text += "\n\n你最近在群里聊的：\n" + "\n".join(lines)
        except Exception as e:
            logger.info(f"[companion_core] cross-chat context skipped: {e}")
        self.cross_cache[umo] = (now, text)
        return text

    @filter.llm_tool(name="remind_me")
    async def remind_me(self, event: AstrMessageEvent, minutes: int, note: str) -> str:
        """给自己定个闹钟：过一会儿再主动找主人。比如主人说待会儿去吃饭、晚点再聊、在忙，或者你想过阵子问问某件事的结果。到点后你会被叫醒，自己决定发不发。

        Args:
            minutes(number): 多少分钟后，5 到 1440
            note(string): 到时候想干嘛，比如 问问面试怎么样了
        """
        m = max(5, min(int(minutes or 30), 1440))
        at = (self._now() + dt.timedelta(minutes=m)).isoformat()
        self.state.setdefault("reminders", []).append({"at": at, "note": note[:100]})
        self._save()
        return f"好，{m} 分钟后叫你"

    @filter.on_decorating_result()
    async def drop_silence(self, event: AstrMessageEvent):
        result = event.get_result()
        if not result or not result.chain:
            return
        text = "".join(getattr(c, "text", "") for c in result.chain if isinstance(c, Comp.Plain))
        if "[沉默]" in text or text.strip() in ("沉默", "【沉默】"):
            result.chain = []

    # ── background loop ─────────────────────────────────

    async def _loop(self):
        await asyncio.sleep(90)
        while True:
            try:
                await self._tick()
            except Exception as e:
                logger.warning(f"[companion_core] tick failed: {e}")
            await asyncio.sleep(30)

    async def _tick(self):
        now = self._now()
        asleep = self._asleep(now)
        # first run with no diary yet: backfill one from the chat history so far
        if not (self.data / "diary.md").exists() and self.state.get("owner_umo") and not self.state.get("diary_backfilled"):
            self.state["diary_backfilled"] = True
            self._save()
            try:
                await self._write_diary(now, label="之前", lines_back=200)
            except Exception as e:
                logger.warning(f"[companion_core] diary backfill failed: {e}")
        # going to bed: write today's diary once
        diary_day = (now - dt.timedelta(hours=4)).strftime("%Y-%m-%d")
        if asleep and self.state.get("diary_day") != diary_day:
            self.state["diary_day"] = diary_day
            self._save()
            try:
                await self._write_diary(now)
            except Exception as e:
                logger.warning(f"[companion_core] diary failed: {e}")
        # a lively chat that suddenly went quiet: follow up once, like a person would
        if not asleep and self._chat_went_quiet(now):
            await self._checkin(now, reason="刚才你们聊得好好的，主人突然没声了", force=True)
            return
        # reminders it set itself (remind_me) fire whenever they're due, even at night
        due = [r for r in self.state.get("reminders", []) if dt.datetime.fromisoformat(r["at"]) <= now]
        if due:
            self.state["reminders"] = [r for r in self.state["reminders"] if r not in due]
            self._save()
            await self._checkin(now, reason="；".join(r["note"] for r in due), force=True, unanswered_ok=True)
            return
        if asleep:
            return
        # otherwise no fixed clock: a few random moments a day
        today = now.strftime("%Y-%m-%d")
        if self.state.get("plan_day") != today:
            start = now.replace(hour=int(self.wake_at[:2]), minute=30, second=0, microsecond=0)
            slots = sorted(start + dt.timedelta(minutes=random.randint(0, 14 * 60)) for _ in range(random.randint(2, 4)))
            self.state["plan_day"] = today
            self.state["plan"] = [s.isoformat() for s in slots if s > now]
            self._save()
        plan = [p for p in self.state.get("plan", []) if dt.datetime.fromisoformat(p) <= now]
        if plan:
            self.state["plan"] = [p for p in self.state["plan"] if p not in plan]
            self._save()
            await self._checkin(now)

    # ── diary (long-term memory) ─────────────────────────

    def _diary_tail(self, days: int) -> str:
        f = self.data / "diary.md"
        if not f.exists():
            return "（还没写过）"
        return "\n".join(f.read_text(encoding="utf-8").splitlines()[-days * 4:])

    async def _write_diary(self, now: dt.datetime, label: str = "", lines_back: int = 60):
        """Before bedtime: a few lines about the day, so tomorrow's bot remembers what happened."""
        provider = self.context.get_using_provider()
        if not provider:
            return
        day = label or (now - dt.timedelta(hours=4)).strftime("%m-%d")  # 03:00 still belongs to yesterday
        chat = await self._recent(self.state.get("owner_umo", ""), lines_back, other="主人") if self.state.get("owner_umo") else []
        groups = []
        for g in self.state.get("group_umos", [])[-2:]:
            groups += await self._recent(g, 20, other="群友")
        log = self._video_log()
        videos = [l for l in log.read_text(encoding="utf-8").splitlines() if l.startswith(day)] if log.exists() else []
        if not chat and not groups and not videos:
            return
        resp = await provider.text_chat(
            prompt=f"今天是 {day}。下面是你今天的聊天和看视频记录。用 2 到 5 行写今天的日记，每行一件事，"
                   "写清发生了什么、主人说了什么重要的（考试、计划、心情、喜好、约定），以后要记得的事重点写。"
                   "不要写感想套话。\n\n私聊：\n" + "\n".join(chat) + "\n\n群里：\n" + "\n".join(groups)
                   + "\n\n看过的视频：\n" + "\n".join(videos),
            system_prompt="你在帮聊天机器人写日记，用第一人称，简短客观。")
        lines = [l.strip(" -•") for l in (resp.completion_text or "").splitlines() if l.strip()][:5]
        if lines:
            with (self.data / "diary.md").open("a", encoding="utf-8") as f:
                for l in lines:
                    f.write(f"{day} {l}\n")
            logger.info(f"[companion_core] diary written for {day}")

    # ── proactive check-in ───────────────────────────────

    async def _groups_snapshot(self) -> str:
        out = ""
        for g in self.state.get("group_umos", [])[-1:]:
            lines = await self._recent(g, 6, other="群友")
            if lines:
                out += "\n你最近在群里聊的：\n" + "\n".join(lines)
        return out

    def _chat_went_quiet(self, now: dt.datetime) -> bool:
        """True once, 25-70 min after an active DM exchange (3+ owner lines in 30 min) stopped."""
        last = self.state.get("owner_last")
        if not last:
            return False
        last_dt = dt.datetime.fromisoformat(last)
        burst = [t for t in self.owner_times if (last_dt - t).total_seconds() < 1800]
        wait = self.state.setdefault("quiet_wait_min", random.randint(25, 70))
        if (len(burst) >= 3 and (now - last_dt).total_seconds() > wait * 60
                and self.state.get("quiet_followed") != last):
            self.state["quiet_followed"] = last
            self.state["quiet_wait_min"] = random.randint(25, 70)
            self._save()
            return True
        return False

    async def _checkin(self, now: dt.datetime, reason: str = "", force: bool = False, unanswered_ok: bool = False):
        umo = self.state.get("owner_umo")
        provider = self.context.get_using_provider()
        if not umo or not provider:
            return
        last = self.state.get("owner_last")
        # its last proactive message is still unanswered: don't pile on (its own alarms excepted)
        prev = (self.state.get("proactive_log") or [{}])[-1].get("at")
        if not unanswered_ok and prev and (not last or dt.datetime.fromisoformat(last) < dt.datetime.fromisoformat(prev)):
            return
        if not force and last and (now - dt.datetime.fromisoformat(last)).total_seconds() < 3600:
            return  # they were just talking; no need to poke in
        conv_mgr = self.context.conversation_manager
        cid = await conv_mgr.get_curr_conversation_id(umo)
        conv = await conv_mgr.get_conversation(umo, cid) if cid else None
        history = []
        if conv and conv.history:
            history = json.loads(conv.history) if isinstance(conv.history, str) else list(conv.history)
        recent = await self._recent(umo, 30, other="主人")
        sent_before = "\n".join(f"{p['at'][5:16].replace('T', ' ')} {p['text']}"
                                for p in self.state.get("proactive_log", [])[-8:])
        # user profile kept by the (third-party) astrbot_plugin_memory, if installed
        profile_path = self.data.parent / "astrbot_plugin_memory" / self.owner / "profile.md"
        profile = profile_path.read_text(encoding="utf-8") if profile_path.exists() else ""
        log = self._video_log()
        watched = "\n".join(log.read_text(encoding="utf-8").splitlines()[-3:]) if log.exists() else ""
        silent_h = (now - dt.datetime.fromisoformat(last)).total_seconds() / 3600 if last else None
        prompt = (
            f"现在是 {now.strftime('%m-%d %H:%M')}。你可以主动给主人发条消息。\n"
            + (f"这次想起来找主人的原因：{reason}（如果最近聊天里已经聊过这事，就别再提）\n" if reason else "")
            + (f"主人已经 {silent_h:.0f} 小时没说话了。\n" if silent_h and silent_h >= 2 else "")
            + f"关于主人：\n{profile}\n你的日记（最近几天）：\n{self._diary_tail(5)}\n"
            + "最近聊天：\n" + ("\n".join(recent) or "（很久没聊）")
            + (f"\n\n你之前主动发过的（别重复问同样的事，别重复同样的话）：\n{sent_before}" if sent_before else "")
            + (f"\n你最近看的视频：\n{watched}" if watched else "")
            + await self._groups_snapshot() +
            "\n\n想说就像平时发消息那样写一两行（接着之前的话题、关心一下、随口吐槽、分享点什么都行），"
            "要分开发就换行。已经问过、主人已经回答过的事不要再问。想发到群里（比如接群里的话）"
            "就第一行只写 群 两个字，下面写要发到群里的话。没什么新鲜想说的就只回 不发 两个字。"
        )
        resp = await provider.text_chat(prompt=prompt, system_prompt=self._persona())
        text = (resp.completion_text or "").strip()
        if not text or "不发" in text[:4]:
            return
        lines = [x.strip() for x in text.splitlines() if x.strip()]
        # don't say the same thing twice (it once shared the same video in two check-ins)
        joined = " / ".join(l for l in lines if l != "群")
        for p in self.state.get("proactive_log", [])[-10:]:
            if difflib.SequenceMatcher(None, joined, p["text"]).ratio() >= 0.45:
                logger.info(f"[companion_core] check-in skipped, repeats {p['text'][:30]}")
                return
        log_ = self.state.setdefault("proactive_log", [])
        log_.append({"at": now.isoformat(), "text": " / ".join(lines)[:120]})
        del log_[:-20]
        self._save()
        groups = self.state.get("group_umos", [])
        if lines and lines[0] == "群" and groups:
            for line in lines[1:4]:
                await self.context.send_message(groups[-1], MessageChain().message(line))
                await asyncio.sleep(2)
            return
        for line in lines[:3]:
            await self.context.send_message(umo, MessageChain().message(line))
            await asyncio.sleep(2)
        if conv is not None and cid:
            history.append({"role": "assistant", "content": text})
            await conv_mgr.update_conversation(umo, cid, history=history)

    async def terminate(self):
        if self._task:
            self._task.cancel()
