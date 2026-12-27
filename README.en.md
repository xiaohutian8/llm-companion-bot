# AstrBot companion plugins

[简体中文](README.md) · [Download the repository](https://github.com/xiaohutian8/llm-companion-bot/archive/refs/heads/main.zip) · [AGPL-3.0](LICENSE)

What happens to a private reminder if the bot restarts before it is due? This set of three Python plugins keeps reminders on disk, limits personal tools to one verified direct chat, and can answer questions about files and short videos. The chat prompts and examples are in Chinese.

## Try a restart in a few seconds

From a complete checkout, run the following command with Python 3.12 or newer. You can skip installing AstrBot and all third-party packages for this demo.

```sh
python demo.py
```

The [demo](demo.py) calls the actual reminder tool with a fictional account, temporary storage, a simulated clock and an in-memory chat platform. It skips natural-language parsing and makes no model requests.

| Simulated time | What the demo checks |
| --- | --- |
| 14:00 | A reminder to pick up a parcel is created for 14:25. |
| 14:01 | A new plugin instance reads the same reminder ID from disk. |
| 14:02 | A group chat requests the list and is denied access. |
| 14:25 | The private chat receives the reminder once. A second check 30 seconds later produces no duplicate. |

## Install from ZIP files

Use the [AstrBot file installer](https://docs.astrbot.app/use/plugin.html) to upload each package separately. Install the core first. The full repository download contains three plugins and cannot be imported as one.

1. [companion_core.zip](https://github.com/xiaohutian8/llm-companion-bot/raw/refs/heads/main/downloads/companion_core.zip) includes private reminders, proactive messages, the diary and shared code.
2. [file_reader.zip](https://github.com/xiaohutian8/llm-companion-bot/raw/refs/heads/main/downloads/file_reader.zip) adds optional document reading.
3. [video_digest.zip](https://github.com/xiaohutian8/llm-companion-bot/raw/refs/heads/main/downloads/video_digest.zip) adds optional video summaries and requires FFmpeg and ffprobe.

For reminders alone, install just the first ZIP. Continue with steps 4–6 below after using the dashboard. The manual installation instructions cover all three plugins.

To rebuild all three uploads from a clean checkout with Python 3.12+, run `python package_plugins.py`. The script writes to `dist/`. Run `python -m unittest tests.test_package` to compare the contents of the downloadable ZIPs against the source. Neither command needs AstrBot or third-party packages.

## Install in AstrBot

1. Set up an isolated [AstrBot](https://docs.astrbot.app/) instance. The plugins have been tested against [4.29.4](https://pypi.org/project/astrbot/4.29.4/) and use its session lock.
2. Copy all three directories inside [plugins](plugins) into `data/plugins/` without renaming them. The document and video plugins import shared helpers from [companion_core](plugins/companion_core/common.py).
3. In the Python environment used by AstrBot, run the following command from this repository.

```sh
python -m pip install -r plugins/companion_core/requirements.txt -r plugins/file_reader/requirements.txt -r plugins/video_digest/requirements.txt
```

4. Use the official DeepSeek endpoint `https://api.deepseek.com/v1` for the default and current conversation. Configure the key in AstrBot. Use a compatible model such as `deepseek-flash` for frame analysis. Check any fallback providers in AstrBot before using personal data.
5. Supply the same `owner_id` and `owner_platform_id` in every installed plugin. These are the platform's user ID and the AstrBot platform instance ID. For example, the instance in `demo:FriendMessage:abc` is `demo`. Missing either value disables private features.
6. Reload the plugins and send the bot a direct message as the configured owner. The optional [sample persona](persona.example.md) is for check-ins and video replies. Set the main chat personality in AstrBot.

## What to try

- **Reminders.** Send `25 分钟后提醒我去取快递` to ask for a reminder in 25 minutes. Use `/提醒列表` to list pending items and `/取消提醒 <id>` to cancel one. Delivery needs a running bot and a platform that accepts proactive messages. Turn off `proactive` to silence check-ins and `diary_enabled` to disable diary generation and retrieval.
- **Documents.** Upload two different files with the same name. The reader distinguishes versions by content and lets you request pages by ID. Files are parsed locally. Scanned PDFs may have no extractable text.
- **Video.** Install FFmpeg and ffprobe on PATH or set `ffmpeg_dir`. Ask about a video received within the past 15 minutes. The plugin samples up to eight frames, so brief events may be missed. Optional local Whisper transcription covers up to the first three minutes when `local_audio` is enabled.

## Data and verification

Private files are stored as plaintext under `data/plugin_data/<plugin>/private/`. Protect that directory and its backups. The model may receive chat context, document excerpts, sampled frames and transcripts. Other plugins, platform logs and provider routing are controlled separately by AstrBot.

Before upgrading, back up your data and write down pending reminders. Older files with no reliable owner identity are left in place and are not imported automatically.

Run `python -m unittest discover -v` after installing the dependencies. With AstrBot 4.29.4 installed, `python -m tests.check_sdk` also extracts each ZIP with the AstrBot installer and checks registration and core operations in a temporary instance. Neither check requires a live bot account.
