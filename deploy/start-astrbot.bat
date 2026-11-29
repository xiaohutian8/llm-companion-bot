@echo off
chcp 65001 >nul
rem 启动 AstrBot。后台网页：http://127.0.0.1:6185
rem 退出后 10 秒自动重启。关掉这个窗口就停止。
title AstrBot
set "PYTHONIOENCODING=utf-8"
rem ffmpeg 用于语音消息和 video_digest；把 ffmpeg 所在文件夹加进 PATH
rem set "PATH=C:\path\to\ffmpeg\bin;%PATH%"
rem 让 Whisper 模型缓存放在项目目录里
set "XDG_CACHE_HOME=%~dp0..\cache"
cd /d "%~dp0..\astrbot"
:loop
".venv\Scripts\astrbot.exe" run
echo AstrBot stopped at %date% %time%, restarting in 10 seconds...
timeout /t 10 /nobreak >nul
goto loop
