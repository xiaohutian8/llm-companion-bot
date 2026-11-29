# 看门狗：由 Windows 计划任务每 5 分钟运行一次。AstrBot 不在运行就重新拉起来。
# 只在“启动循环窗口和进程都不在”时才启动，避免同一个机器人账号开两个实例。
$root = Split-Path -Parent $PSScriptRoot     # 项目根目录（deploy 的上一级）
$log  = Join-Path $root 'watchdog.log'

function Write-Log($msg) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $msg" | Out-File -FilePath $log -Append -Encoding utf8
}

function Start-Loop($bat) {
    # own classic console window (not a Windows Terminal tab, which can take several bots down when closed)
    Start-Process conhost.exe -ArgumentList "cmd /c `"$root\deploy\$bat`"" -WindowStyle Minimized
}

$procs = Get-CimInstance Win32_Process
# match only this folder's processes, so other bots on the same machine are left alone
$astrbotUp = $procs | Where-Object { $_.ExecutablePath -like "$root\astrbot\.venv\*" -or $_.CommandLine -like "*$root\deploy\start-astrbot*" }

if (-not $astrbotUp) {
    Write-Log 'AstrBot not running, starting it'
    Start-Loop 'start-astrbot.bat'
}
