# Win11TTS 一键安装/修复脚本
# Claude 2026-12-09 11:55 +08
# 作用：定位 Python -> 复制源码到 %LOCALAPPDATA%\Win11TTS -> 建 venv 装依赖
#       -> 下载神经音色模型（可跳过）-> 建桌面快捷方式 -> 启动
# 可重复执行；不删 data、不改系统策略、不装系统组件。
# 日志：data\logs\install.log（含错误），控制台同时显示。
# 回滚：删除整个 %LOCALAPPDATA%\Win11TTS 目录和桌面「语音朗读.lnk」即可，
#       不写注册表、不留服务、不改系统设置。

[CmdletBinding()]
param(
    [switch]$SkipModel,   # 不下载 310MB 神经模型，只用在线 + 系统语音
    [switch]$NoLaunch     # 装完不自动启动
)

$ErrorActionPreference = 'Stop'
$InstallDir = Join-Path $env:LOCALAPPDATA 'Win11TTS'
$DataDir    = Join-Path $InstallDir 'data'
$LogDir     = Join-Path $DataDir 'logs'
$ModelDir   = Join-Path $InstallDir 'models'
$SrcDir     = Split-Path -Parent $MyInvocation.MyCommand.Path

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir 'install.log'

function Write-Log {
    param([string]$Message, [string]$Level = 'INFO')
    $line = "{0} {1} {2}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
    Add-Content -Path $LogFile -Value $line -Encoding UTF8
    if ($Level -eq 'ERROR') { Write-Host $line -ForegroundColor Red }
    elseif ($Level -eq 'WARN') { Write-Host $line -ForegroundColor Yellow }
    else { Write-Host $line }
}

function Fail {
    param([string]$Message)
    Write-Log $Message 'ERROR'
    Write-Log "安装中止，未创建快捷方式。日志：$LogFile" 'ERROR'
    exit 1
}

Write-Log "=== 开始安装 Win11TTS ==="
Write-Log "源目录：$SrcDir"
Write-Log "安装目录：$InstallDir"

# ---- 1. 找 Python（优先 3.12/3.11，其次任意可用 3.x，需要 x64 + Tk）
$candidates = @()
foreach ($v in @('3.12', '3.11', '3.13')) {
    try {
        $p = (& py "-$v" -c "import sys; print(sys.executable)" 2>$null)
        if ($LASTEXITCODE -eq 0 -and $p) { $candidates += $p.Trim() }
    } catch { }
}
try {
    $p = (& python -c "import sys; print(sys.executable)" 2>$null)
    if ($LASTEXITCODE -eq 0 -and $p) { $candidates += $p.Trim() }
} catch { }

$python = $null
foreach ($c in ($candidates | Select-Object -Unique)) {
    $probe = & $c -c "import sys,platform,tkinter; print(platform.architecture()[0]); print(sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -ne 0) { Write-Log "跳过 $c（缺 Tk 或无法运行）" 'WARN'; continue }
    if ($probe[0] -notlike '64bit*') { Write-Log "跳过 $c（不是 x64）" 'WARN'; continue }
    $python = $c
    Write-Log "使用 Python：$c  $($probe -join ' ')"
    break
}
if (-not $python) {
    Fail "没找到可用的 64 位 Python（需带 tkinter）。请到 https://www.python.org/downloads/windows/ 安装 Python 3.12 x64 后重跑本脚本。"
}

# ---- 2. 复制源码（不覆盖 data / models / .venv）
if ($SrcDir -ne $InstallDir) {
    New-Item -ItemType Directory -Force -Path $InstallDir, (Join-Path $InstallDir 'tools') | Out-Null
    foreach ($f in @('app.pyw', 'tts_engine.py', 'tts_neural.py', 'requirements.txt', 'install.ps1', 'README.md')) {
        $s = Join-Path $SrcDir $f
        if (Test-Path $s) { Copy-Item $s $InstallDir -Force }
    }
    $toolsSrc = Join-Path $SrcDir 'tools'
    if (Test-Path $toolsSrc) { Copy-Item "$toolsSrc\*" (Join-Path $InstallDir 'tools') -Force }
    Write-Log "源码已复制到 $InstallDir（data 和 models 未改动）"
} else {
    Write-Log "已在安装目录内运行，跳过复制"
}

# ---- 3. venv + 依赖
$venvPy = Join-Path $InstallDir '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    Write-Log "创建虚拟环境…"
    & $python -m venv (Join-Path $InstallDir '.venv')
    if ($LASTEXITCODE -ne 0) { Fail "创建 .venv 失败" }
}
Write-Log "安装依赖（首次约需几分钟）…"
& $venvPy -m pip install --upgrade pip 2>&1 | Tee-Object -Append -FilePath $LogFile | Out-Null
& $venvPy -m pip install -r (Join-Path $InstallDir 'requirements.txt') 2>&1 | Tee-Object -Append -FilePath $LogFile | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "依赖安装失败，详见 $LogFile" }

$probe = & $venvPy -c "import edge_tts, customtkinter, pygame, win32com.client; from winrt.windows.media.speechsynthesis import SpeechSynthesizer; print('deps ok')" 2>&1
if ($LASTEXITCODE -ne 0) { Fail "依赖自检失败：$probe" }
Write-Log "依赖自检：$probe"

# ---- 4. 神经音色模型（310MB + 27MB，缺失时程序仍可用在线和系统语音）
if ($SkipModel) {
    Write-Log "按参数跳过神经模型下载（界面里神经音色会显示未安装）" 'WARN'
} else {
    New-Item -ItemType Directory -Force -Path $ModelDir | Out-Null
    & $venvPy -m pip install "kokoro-onnx" "misaki[zh]" soundfile 2>&1 | Tee-Object -Append -FilePath $LogFile | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Log "神经引擎依赖安装失败，离线将只用系统语音" 'WARN' }
    $base = 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0'
    foreach ($f in @('kokoro-v1.0.onnx', 'voices-v1.0.bin')) {
        $dst = Join-Path $ModelDir $f
        if (Test-Path $dst) { Write-Log "模型已存在：$f"; continue }
        Write-Log "下载 $f …"
        & curl.exe -L --fail --retry 2 -o "$dst.part" "$base/$f" 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) { Move-Item "$dst.part" $dst -Force; Write-Log "下载完成：$f" }
        else { Remove-Item "$dst.part" -ErrorAction SilentlyContinue; Write-Log "下载失败：$f（离线将只用系统语音，可稍后重跑本脚本）" 'WARN' }
    }
}

# ---- 5. 桌面快捷方式（pythonw.exe，无控制台黑框）
$desktop = [Environment]::GetFolderPath('Desktop')
$lnk = Join-Path $desktop '语音朗读.lnk'
try {
    $shell = New-Object -ComObject WScript.Shell
    $sc = $shell.CreateShortcut($lnk)
    $sc.TargetPath = Join-Path $InstallDir '.venv\Scripts\pythonw.exe'
    $sc.Arguments = '"' + (Join-Path $InstallDir 'app.pyw') + '"'
    $sc.WorkingDirectory = $InstallDir
    $sc.IconLocation = (Join-Path $InstallDir '.venv\Scripts\pythonw.exe') + ',0'
    $sc.Description = '语音朗读（在线 Edge TTS / 离线神经 / 系统语音 三引擎）'
    $sc.Save()
    Write-Log "桌面快捷方式：$lnk"
} catch {
    Write-Log "创建快捷方式失败：$($_.Exception.Message)" 'WARN'
}

Write-Log "=== 安装完成 ==="
Write-Log "安装目录：$InstallDir"
Write-Log "日志目录：$LogDir（app.log / app.error.log / install.log）"
Write-Log "自检命令：& `"$venvPy`" `"$InstallDir\tools\selftest.py`""

if (-not $NoLaunch) {
    Write-Log "启动程序…"
    $exe = Join-Path $InstallDir '.venv\Scripts\pythonw.exe'
    $arg = '"' + (Join-Path $InstallDir 'app.pyw') + '"'
    Start-Process -FilePath $exe -ArgumentList $arg -WorkingDirectory $InstallDir
}
