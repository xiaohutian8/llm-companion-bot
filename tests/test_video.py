import asyncio
import json
import shutil
import sys
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

from .fixtures import DM, Event, Fixture, Video, common, video


class VideoJobs(Fixture):
    async def start_job(self, file="sample.mp4"):
        e = Event(parts=[Video(self.root / file)])
        await self.v.remember_video(e)
        self.assertIn("排队", await self.v.watch_video(e))
        return self.v.jobs[DM]

    async def test_groups_other_people_and_platforms_denied(self):
        for event in self.others:
            event.parts = [Video("test.mp4")]
            await self.v.remember_video(event)
            self.assertEqual(await self.v.watch_video(event), common.DENIED)
        self.assertFalse(self.v.last_video)
        self.assertFalse(self.v.jobs)

    async def test_unknown_provider_and_non_visual_model(self):
        self.e.parts = [Video("test.mp4")]
        await self.v.remember_video(self.e)
        self.ctx.provider.model = "deepseek-v4-pro"
        self.assertIn("deepseek-flash", await self.v.watch_video(self.e))
        self.ctx.provider.model = "other"
        self.assertEqual(await self.v.watch_video(self.e), common.MODEL_MISSING)
        self.assertFalse(self.ctx.provider.calls)
        self.assertEqual(self.e.parts[0].reads, 0)

    async def test_remote_transcription_never_used(self):
        self.v.audio = True
        self.ctx.stt = Obj(provider_config={"type": "cloud_whisper"}, get_text=AsyncMock())
        self.assertIsNone(self.v._local_stt(DM))
        self.ctx.stt.get_text.assert_not_called()

    async def test_duplicate_in_progress_and_after_success(self):
        self.v._analyze = AsyncMock(return_value=("已看", "画面"))
        task = await self.start_job()
        self.assertIn("已有", await self.v.watch_video(self.e))
        await task
        await self.v.remember_video(Event(parts=[Video("test.mp4")], mid="m1"))
        self.assertIn("不再重复", await self.v.watch_video(self.e))
        self.assertEqual(self.ctx.sent, [(DM, "已看")])
        self.assertEqual(self.v._analyze.await_count, 1)
        await self.c.on_any(self.e)
        self.assertIn("画面", self.c._video_log().read_text(encoding="utf8"))
        self.assertFalse((self.v.data / "watched.md").exists())

    async def test_replaced_and_expired_video(self):
        started = asyncio.Event()
        gate = asyncio.Event()

        async def delayed(*args):
            started.set()
            await gate.wait()
            return "旧视频的回复", "内容"

        self.v._analyze = delayed
        task = await self.start_job()
        await started.wait()
        await self.v.remember_video(Event(parts=[Video("new.mp4")], mid="m2"))
        gate.set()
        await task
        self.assertFalse(self.ctx.sent)
        self.v.last_video[DM].received -= 901
        self.assertIn("重新发送", await self.v.watch_video(self.e))
        self.assertFalse(self.v.last_video)

    async def test_failed_send_or_empty_summary_does_not_log(self):
        self.ctx.success = False
        self.v._analyze = AsyncMock(return_value=("摘要", "记录"))
        await (await self.start_job())
        self.assertFalse(self.v.last_video[DM].sent)
        self.ctx.success = True
        self.v._analyze = AsyncMock(side_effect=video.VideoError("没有可用数据"))
        await (await self.start_job())
        self.assertEqual(self.ctx.sent[-1][1], "没有可用数据")
        self.assertFalse(self.v.last_video[DM].sent)
        self.assertFalse(list(self.v.data.rglob("watched.md")))

    async def test_unload_cancels_inflight_job(self):
        started = asyncio.Event()

        async def wait(*args):
            started.set()
            await asyncio.Event().wait()

        self.v._analyze = wait
        task = await self.start_job()
        await started.wait()
        await self.v.terminate()
        self.assertTrue(task.cancelled())
        self.assertFalse(self.ctx.sent)
        self.assertFalse(self.v.jobs)
        self.assertFalse(self.v.last_video)

    async def test_media_limits_before_model(self):
        media = self.root / "movie.mp4"
        media.write_bytes(b"fake")
        for duration in ("nan", "601", "0", "-1"):
            raw = json.dumps(
                {"format": {"duration": duration}, "streams": [{"codec_type": "video"}]}
            ).encode()
            with (
                patch.object(video, "run_tool", new=AsyncMock(return_value=raw)),
                self.assertRaises(video.VideoError),
            ):
                await self.v._probe(media)
        self.assertFalse(self.ctx.provider.calls)

    async def test_local_tool_timeout(self):
        with self.assertRaises(TimeoutError):
            await common.run_tool(
                getattr(sys, "_base_executable", sys.executable),
                "-I",
                "-c",
                "import time;time.sleep(3)",
                timeout=0.2,
            )

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "需 ffmpeg 和 ffprobe")
    async def test_real_ffmpeg_synthetic_clip_and_cleanup(self):
        # 仅生成纯色画面和静音音轨。语音识别和模型均用本地替身。
        file = self.root / "sample.mp4"
        await common.run_tool(
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=320x240:r=24:d=2",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=16000:cl=mono",
            "-t",
            "2",
            "-c:v",
            "mpeg4",
            "-c:a",
            "aac",
            "-y",
            str(file),
            timeout=15,
        )

        async def local_stt(path):
            with wave.open(path, "rb") as audio:
                self.assertEqual(audio.getframerate(), 16000)
                self.assertEqual(audio.getnchannels(), 1)
            return "仅作流程测试的转写片段"

        self.ctx.stt = Obj(
            provider_config={"type": "openai_whisper_selfhost"}, get_text=AsyncMock(side_effect=local_stt)
        )
        self.v.audio = True
        await (await self.start_job())
        self.ctx.stt.get_text.assert_awaited_once()
        self.assertEqual(len(self.ctx.provider.calls), 1)
        call = self.ctx.provider.calls[0]
        self.assertIn("流程测试", call["prompt"])
        self.assertEqual(len(call["image_urls"]), 8)
        self.assertFalse(any(Path(f).exists() for f in call["image_urls"]))
        self.assertFalse(list(self.v.data.glob("frames_*")))
        self.assertIn("8 张抽帧、语音转写", self.ctx.sent[0][1])
        self.assertTrue(file.is_file())
