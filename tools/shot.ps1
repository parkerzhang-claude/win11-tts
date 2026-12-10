# Capture only the Win11TTS window (not the desktop) for UI verification.
# Claude 2026-12-09 12:10 +08
# Usage: powershell -ExecutionPolicy Bypass -File tools\shot.ps1 [-Wait 8] [-Out path.png]
param(
    [int]$Wait = 8,
    [int]$TargetPid = 0,
    [string]$Out = "$env:LOCALAPPDATA\Win11TTS\data\shots\ui.png",
    [switch]$NoStart
)
$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'Win11TTS'
New-Item -ItemType Directory -Force -Path (Split-Path $Out) | Out-Null

if (-not $NoStart) {
    $exe = Join-Path $dir '.venv\Scripts\pythonw.exe'
    Start-Process -FilePath $exe -ArgumentList ('"' + (Join-Path $dir 'app.pyw') + '"') -WorkingDirectory $dir
}
Start-Sleep -Seconds $Wait

Add-Type -AssemblyName System.Drawing
Add-Type @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public class Win {
  [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr h, IntPtr hdc, uint f);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr p);
  [DllImport("user32.dll")] public static extern int GetWindowTextW(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  public static IntPtr Find(string needle) {
    IntPtr found = IntPtr.Zero;
    EnumWindows(delegate(IntPtr h, IntPtr p) {
      if (!IsWindowVisible(h)) return true;
      StringBuilder sb = new StringBuilder(512);
      GetWindowTextW(h, sb, 512);
      if (sb.ToString().Contains(needle)) { found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
}
'@

# Locate by process main window: the Tk title is non-ASCII and title search is unreliable
$h = [IntPtr]::Zero
# 取最近启动的那个实例，避免截到用户自己开着的旧窗口
if ($TargetPid -gt 0) {
    # 进程刚起来时 MainWindowHandle 还是 0，要轮询等窗口真正建好
    for ($i = 0; $i -lt 20; $i++) {
        $p = Get-Process -Id $TargetPid -ErrorAction SilentlyContinue
        if ($p -and $p.MainWindowHandle -ne 0) { break }
        Start-Sleep -Milliseconds 800
    }
} else {
    $p = Get-Process pythonw -ErrorAction SilentlyContinue |
         Where-Object { $_.MainWindowHandle -ne 0 } |
         Sort-Object StartTime -Descending | Select-Object -First 1
}
if ($p) { $h = $p.MainWindowHandle } else { $h = [Win]::Find('TTS') }
if ($h -eq [IntPtr]::Zero) { Write-Output 'WINDOW NOT FOUND'; exit 2 }
[Win]::SetForegroundWindow($h) | Out-Null
Start-Sleep -Milliseconds 600
$r = New-Object Win+RECT
$w = 0; $ht = 0
for ($i = 0; $i -lt 10; $i++) {
    [Win]::GetWindowRect($h, [ref]$r) | Out-Null
    $w = $r.R - $r.L; $ht = $r.B - $r.T
    if ($w -gt 100 -and $ht -gt 100) { break }
    Start-Sleep -Milliseconds 800   # 窗口可能还没画出来，等一下再量
}
if ($w -le 100 -or $ht -le 100) { Write-Output "WINDOW NOT READY ${w}x${ht}"; exit 3 }
$bmp = New-Object System.Drawing.Bitmap $w, $ht
$g = [System.Drawing.Graphics]::FromImage($bmp)
$hdc = $g.GetHdc()
[Win]::PrintWindow($h, $hdc, 2) | Out-Null
$g.ReleaseHdc($hdc)
$g.Dispose()
$bmp.Save($Out, [System.Drawing.Imaging.ImageFormat]::Png)
$bmp.Dispose()
Write-Output ("SAVED {0} {1}x{2}" -f $Out, $w, $ht)
