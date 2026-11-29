"""video_digest：让聊天机器人“真的看完”别人发来的视频再聊。

流程：ffmpeg 均匀抽 8 帧 → ffmpeg 提取音轨（16kHz 单声道）→ AstrBot 的语音转文字服务（如自部署 Whisper）
→ 画面 + 字幕一起交给多模态大模型总结 → 机器人用自己的人设口吻接着聊，并把这次观看写进 watched.md
（companion_core 写日记、主动聊天时会读到）。

看一个视频要一两分钟，比工具调用的超时还长，也会卡住聊天，所以放到后台任务里做，做完再主动发消息。
"""

import asyncio
import json
import shutil
import subprocess
import tempfile
import datetime as dt
from pathlib import Path

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star, StarTools, register

FRAMES = 8


@register("video_digest", "Junyi Shi", "看视频：抽帧 + 语音转文字 + 多模态总结", "0.1.0")
class VideoDigest(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        ff = str(config.get("ffmpeg_dir", "")).strip()
        self.ffmpeg = str(Path(ff) / "ffmpeg") if ff else "ffmpeg"
        self.ffprobe = str(Path(ff) / "ffprobe") if ff else "ffprobe"
        self.data = Path(StarTools.get_data_dir("video_digest"))
        self.diary = self.data / "watched.md"
        self.last_video: dict[str, Comp.Video] = {}
        self.lock = asyncio.Lock()

    def _persona(self) -> str:
        f = self.data.parent / "companion_core" / "persona.md"
        return f.read_text(encoding="utf-8") if f.exists() else "你在和朋友聊天，说话简短自然。"

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def remember_video(self, event: AstrMessageEvent):
        for comp in event.get_messages():
            if isinstance(comp, Comp.Video):
                self.last_video[event.unified_msg_origin] = comp

    @filter.llm_tool(name="watch_video")
    async def watch_video(self, event: AstrMessageEvent) -> str:
        """真正看一遍对方在这个聊天里最近发的视频：看画面、听里面说的话，看完后你会自己接着聊。对方发了视频想听你的看法时调用。没看过就别假装看过。"""
        video = self.last_video.get(event.unified_msg_origin)
        if not video:
            return "这个聊天里还没有收到视频"
        asyncio.create_task(self._job(event.unified_msg_origin, video))
        return "开始看了，要一两分钟。看完你会自己接着跟对方说，现在先随口回一句，别说已经看完"

    async def _job(self, umo: str, video: Comp.Video):
        async with self.lock:
            work = Path(tempfile.mkdtemp(prefix="vd_", dir=self.data))
            try:
                path = await video.convert_to_file_path()
                frames, has_audio = await asyncio.to_thread(self._frames_and_audio, Path(path), work)
                transcript = await self._transcribe(work / "a.wav") if has_audio else ""
                summary = await self._summarize(frames, transcript)
            except Exception as e:
                logger.warning(f"[video_digest] failed: {e}")
                await self.context.send_message(umo, MessageChain().message("视频没打开 换个格式再发一次？"))
                return
            finally:
                shutil.rmtree(work, ignore_errors=True)
        how = "看了视频（画面+声音）" if transcript else "看了视频（只有画面）"
        with self.diary.open("a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now().strftime('%m-%d %H:%M')} {how} — {summary[:80]}\n")
        await self._react(umo, summary)

    def _frames_and_audio(self, video_file: Path, work: Path) -> tuple[list[str], bool]:
        """Returns (frame paths, whether an audio track was extracted to work/a.wav)."""
        streams = subprocess.run([self.ffprobe, "-v", "error", "-show_entries", "stream=codec_type",
                                  "-of", "csv=p=0", str(video_file)], capture_output=True, text=True).stdout
        dur_s = subprocess.run([self.ffprobe, "-v", "error", "-show_entries", "format=duration",
                                "-of", "csv=p=0", str(video_file)], capture_output=True, text=True).stdout.strip()
        try:
            dur = float(dur_s) or 30
        except ValueError:
            dur = 30
        frames: list[str] = []
        if "video" in streams:
            for k in range(FRAMES):
                ts = dur * (k + 0.5) / FRAMES
                out = work / f"f{k}.jpg"
                subprocess.run([self.ffmpeg, "-v", "error", "-ss", f"{ts:.2f}", "-i", str(video_file),
                                "-frames:v", "1", "-vf", "scale=512:-2", str(out), "-y"])
                if out.exists():
                    frames.append(str(out))
        has_audio = False
        if "audio" in streams:
            wav = work / "a.wav"
            subprocess.run([self.ffmpeg, "-v", "error", "-i", str(video_file), "-t", "180", "-vn",
                            "-ac", "1", "-ar", "16000", str(wav), "-y"])
            has_audio = wav.exists()
        return frames, has_audio

    async def _transcribe(self, wav: Path) -> str:
        stt = self.context.get_using_stt_provider()
        if not stt or not wav.exists():
            return ""
        try:
            return (await stt.get_text(str(wav))).strip()
        except Exception as e:
            logger.info(f"[video_digest] stt failed: {e}")
            return ""

    async def _summarize(self, frames: list[str], transcript: str) -> str:
        provider = self.context.get_using_provider()
        if not provider:
            return ""
        prompt = (
            f"视频里说的话（语音转文字，可能有错字）：{transcript or '（没有声音或没听到）'}\n\n"
            "附图是按时间顺序截的画面。用三四句话说清这个视频讲了什么、看点或梗在哪。只描述，不评价。"
        )
        resp = await provider.text_chat(prompt=prompt, image_urls=frames, system_prompt="你在帮朋友看视频，客观描述内容。")
        return (resp.completion_text or "").strip()

    async def _react(self, umo: str, summary: str):
        """Tell the chat what it watched, in its own voice, and keep that in the chat history."""
        provider = self.context.get_using_provider()
        if not provider or not summary:
            return
        resp = await provider.text_chat(
            prompt=f"你刚看完对方发的视频，内容是：\n{summary}\n\n像平时发消息一样说说你的看法，挑有意思的说，"
                   "两三行，要分开发就换行。别复述整个视频。",
            system_prompt=self._persona())
        text = (resp.completion_text or "").strip()
        if not text:
            return
        for line in [x.strip() for x in text.splitlines() if x.strip()][:4]:
            await self.context.send_message(umo, MessageChain().message(line))
            await asyncio.sleep(2)
        try:
            conv_mgr = self.context.conversation_manager
            cid = await conv_mgr.get_curr_conversation_id(umo)
            conv = await conv_mgr.get_conversation(umo, cid) if cid else None
            if conv is not None:
                history = json.loads(conv.history) if isinstance(conv.history, str) else list(conv.history or [])
                history.append({"role": "assistant", "content": f"（刚看完视频）{text}"})
                await conv_mgr.update_conversation(umo, cid, history=history)
        except Exception as e:
            logger.info(f"[video_digest] history append skipped: {e}")
