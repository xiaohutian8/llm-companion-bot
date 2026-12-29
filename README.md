# AstrBot 陪伴机器人 · 私聊提醒、文档阅读和视频摘要

[English](README.en.md)　·　[下载源码](https://github.com/xiaohutian8/llm-companion-bot/archive/refs/heads/main.zip)　·　[安装包](#安装包)　·　[数据与边界](#数据与边界)

**“25 分钟后提醒我取快递。”如果中途重启机器人，这件事还记得吗？**

用 Python 3.12 或更高版本，在解压后的仓库根目录运行下面一行。演示用真实的提醒插件、虚拟时钟和模拟聊天平台，几秒内走完一次重启。无需安装 AstrBot、填写密钥或登录聊天账号。

```sh
python demo.py
```

| 模拟时间 | 你能在终端里看到什么 |
| --- | --- |
| 14:00 | 主人私聊创建提醒，返回时间和编号 |
| 14:01 | 插件重启，从临时目录读回同一条提醒 |
| 14:02 | 群里查看提醒列表，插件拒绝展示私聊事项 |
| 14:03 | 把原定 14:20 的提醒改到 14:25，编号不变 |
| 14:25 | 模拟平台收到一条提醒。30 秒后再次检查，没有重复投递 |

[演示源码](demo.py)直接调用创建和改期命令，跳过模型解析。真实使用时需要机器人在线，平台也要允许主动发消息。

Three AstrBot plugins for private reminders, proactive check-ins, document Q&A and video summaries. [Setup in English →](README.en.md)

## 用起来是什么样

这三个插件基于 [AstrBot 4.29.4](https://pypi.org/project/astrbot/4.29.4/) 和 DeepSeek。我独立设计、开发和部署了它们。仓库只提供通用功能和配置示例。以下对话使用虚构内容。

| 主人私聊 | 插件行为 |
| --- | --- |
| `/提醒 25 去取快递` | 从现在起等 25 分钟。直接存到本机，无需等模型回复 |
| `/提醒 18:30 复习 TOPIK 第三课` | 按插件时区选择下一个 18:30。若今天的时间已到，就设在明天。回复里会写明日期 |
| `/改提醒 3a9f01dc 19:00` | 变更时间，保留事项和编号。换成 `30` 就是从现在起 30 分钟后 |
| 25 分钟后提醒我去取快递 | 请模型调用提醒工具。收到编号后可以用同样的命令改时间或取消 |
| `/提醒列表` | 直接从本机查看时间、事项和编号 |
| `/取消提醒 3a9f01dc` | 只取消该编号对应的待办。编号以实际列表为准 |
| 发两份都叫「笔记.docx」的文件 | 内容不同就分配不同编号。使用 `read_file` 时遇到重名会先列出候选 |
| 这个视频演示了哪几步？ | 由 `watch_video` 在后台抽帧处理，答复会标明抽帧数量和是否使用了语音转写 |

## 安装包

从表格下载需要的 ZIP。在 AstrBot 里选择[从文件安装](https://docs.astrbot.app/use/plugin.html)，先上传核心包，再按需添加其他两个。下面三个文件都经过 AstrBot 4.29.4 的解包与注册检查。

| 顺序 | 直接下载 | 用途 |
| --- | --- | --- |
| 先安装 | [companion_core.zip](https://github.com/xiaohutian8/llm-companion-bot/raw/refs/heads/main/downloads/companion_core.zip) | 私聊提醒、日记与问候，也提供共用代码 |
| 可选 | [file_reader.zip](https://github.com/xiaohutian8/llm-companion-bot/raw/refs/heads/main/downloads/file_reader.zip) | PDF、Office 和文本阅读，支持同名文件选择 |
| 可选 | [video_digest.zip](https://github.com/xiaohutian8/llm-companion-bot/raw/refs/heads/main/downloads/video_digest.zip) | 视频抽帧摘要，另需 FFmpeg 和 ffprobe |

安装后按下方第 3～5 步配置。只用提醒时，装核心包即可。**仓库首页的 Code → Download ZIP 是三套插件的源码合集，不能整体导入。**

<details>
<summary>从源码重新打包或检查这些 ZIP</summary>

解压[项目源码](https://github.com/xiaohutian8/llm-companion-bot/archive/refs/heads/main.zip)，在根目录用 Python 3.12+ 运行下方命令。打包脚本只使用标准库，按文件清单生成三个独立 ZIP，保存在 `dist/` 中。

```sh
python package_plugins.py
python -m unittest tests.test_package
```

测试会逐个比对项目中提供下载的文件与本机打包内容。更新插件源码后，重新构建并将对应的 ZIP 从 `dist/` 复制到 `downloads/`，再运行测试。

</details>

## 运行

使用 Python 3.12 或更高版本。在独立环境按 [AstrBot 安装说明](https://docs.astrbot.app/) 部署框架。插件使用了 4.29.4 的会话锁，升级框架后建议先在测试实例验证。

1. 如果选择手动安装，将 [plugins](plugins) 下的 `companion_core`、`file_reader`、`video_digest` 三个文件夹一起复制到 AstrBot 的 `data/plugins/`，保留目录名称。后两个插件会导入 [common.py](plugins/companion_core/common.py)，可以不启用主动问候。
2. 在运行 AstrBot 的 Python 环境中，进入本仓库根目录执行下方命令。使用视频功能时还需安装 FFmpeg 和 ffprobe，确保两者在 PATH 中，或在插件里填写 `ffmpeg_dir`。

   ```sh
   python -m pip install -r plugins/companion_core/requirements.txt -r plugins/file_reader/requirements.txt -r plugins/video_digest/requirements.txt
   ```

3. 在 AstrBot 本机后台添加 **DeepSeek**，填写自己的 API Key。服务地址使用 `https://api.deepseek.com/v1`，模型建议选 `deepseek-flash`。把当前会话和默认模型都设为 DeepSeek，不配置其他云端候选。密钥无需写入本仓库。
4. 在所有已安装的插件配置中填写相同的 `owner_id` 和 `owner_platform_id`。前者是主人在平台上的用户 ID，后者是 AstrBot 中的平台实例 ID。比如私聊标识为 `demo:FriendMessage:abc` 时，实例 ID 为 `demo`。请从实际平台核对用户 ID，不能用昵称代替。
5. 重载插件并由主人发来一条私聊，完成绑定。可将 [示例人设](persona.example.md) 复制到 `data/plugin_data/companion_core/persona.md`，用于问候和视频回复。常规聊天的人格在 AstrBot 后台设置。

> **升级提示**　旧版的 `state.json`、`diary.md`、文件索引和视频记录没有可靠的会话归属。新版本保留原文件，不自动导入。升级前请备份本机数据并记下待办，升级后在主人私聊重新设置。缺少任一身份字段时，私人功能保持关闭。

## 三个插件如何配合

### [companion_core](plugins/companion_core) · 主动问候与提醒

- 按时区和起床、入睡时间安排每天 2 到 4 个候选时段。跨过零点仍是同一个作息周期。睡眠期间只投递明确设置的提醒。设置 `proactive=false` 可以关闭日常问候和热聊跟进。
- 半小时内收到主人至少 3 条消息，随后安静 25 到 70 分钟，可以跟进一次。上一条问候未获回复、正在聊天或内容过于相似时跳过。生成期间主人发来新消息也会撤掉过时的问候。
- 核心包 0.4.0 支持直接设置和修改提醒。分钟数限 5 到 1440，时刻用 24 小时制，事项最多 100 字，最多同时保留 20 条。用 `/提醒列表` 查八位编号。插件约每 30 秒检查一次，平台未接收时保留提醒，约 5 分钟后重试。重启后从本机恢复。需要机器人在线且平台支持主动发送，平台接收并不保证用户已读。
- 睡前从最近的主人私聊和同一私聊的视频记录整理日记，日常聊天只取最近 7 个有记录的日期。关闭 `diary_enabled` 即停止生成和引用。第三方画像读取默认关闭。
- 群聊不读取主人日记、私聊、文件或观看记录。未点名时的自由接话默认关闭。开启 `group_free_talk` 后，每群每 10 分钟最多额外唤醒 10 次。只有回复完整等于沉默标记时才会被丢弃。

### [file_reader](plugins/file_reader) · 本地文档处理

- 支持 PDF、DOCX、PPTX、XLSX、XLS、CSV、TXT、Markdown、HTML 和 JSON。纯文本使用 UTF-8。每条消息最多处理 3 份文件，每份上限 30 MiB、18 万字。加密文件、扫描版 PDF 和只有图片的文档可能无法提取文字。
- 在独立的本地进程解析，每份限时 40 秒。向模型展示前 3000 字，超长文档可按编号每页读取 6000 字。收件、拼接提示和翻页分别核对身份。
- 文件按平台、主人和私聊分目录保存。编号来自文件名和内容，重复上传相同版本只保留一条索引。转换失败时不会把二进制内容当作文字发给模型。

### [video_digest](plugins/video_digest) · 有依据的视频摘要

- 只分析当前主人私聊最近 15 分钟内收到的视频。每段上限 100 MiB、10 分钟，同一私聊不能重复排队。后台最多保留两个任务，逐个执行。切换对话或替换视频后，不会把旧摘要发到新对话。
- 使用 [DeepSeek Flash 图像理解](https://api-docs.deepseek.com/zh-cn/guides/vision/) 分析最多 8 张抽帧。抽样可能漏掉短暂画面。未取得声音时只依据画面回答。
- 如需分析声音，可在 AstrBot 部署本地 Whisper 并启用 `local_audio`，只提取前 3 分钟音轨。未配置本地识别时跳过声音。文字模型只能使用成功转写的文字。
- 视频处理完毕、超时或插件卸载后，清理本次产生的临时画面和音轨。原始文件仍由平台管理。

## 数据与边界

三个插件只在识别到官方 DeepSeek 配置时使用模型功能。人物设定、相关上下文、文档片段、视频抽帧和语音转写可能随请求发送给 DeepSeek。普通对话的路由、其他插件、平台日志与模型回退由 AstrBot 配置决定。

私人数据以明文保存在本机 `data/plugin_data/<插件名>/private/`。目录使用指纹区分会话，请用系统文件权限保护原文件和备份。不要将运行目录、真实聊天、身份配置和密钥提交到 Git。仓库中 [Windows 启动示例](deploy) 仅供已有部署参考，运行插件无需安装计划任务。

## 验证

在安装上述依赖后的仓库根目录执行以下命令。

```sh
python -m unittest discover -v
```

测试使用临时目录、虚构账号和本地模型替身，不需要真实密钥或聊天账号。覆盖跨平台同名用户、重启、跨午夜作息、到点提醒、文件重名、视频重复提交和任务取消。安装 FFmpeg 与 ffprobe 时，还会在本机生成纯色静音视频测试抽帧、音轨与清理。

如果测试环境已经安装 AstrBot 4.29.4，可再执行 `python -m tests.check_sdk`。它会在临时目录中生成三个 ZIP，用框架的解包器和元数据检查逐个读取，再检查三个插件能否注册，并验证私聊身份、提醒管理、文档翻页和后台任务退出。它不会连接聊天平台或调用真实模型。

## 相关项目

如果你想在网页上接着聊飞书里的话题，可以试试我的 [飞书 AI 助理](https://github.com/xiaohutian8/ai-assistant-feishu)，同样提供无需密钥的本地演示。
