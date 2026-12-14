param(
  [Parameter(Mandatory=$true)][string]$TaskId,
  [string]$WorkRoot = 'C:\temp\traework',
  [string]$SessionDir = '',
  [string]$PromptFile = 'prompt.md',
  [string]$OutRoot = '',
  [string]$Artifact = 'result-note.md',
  [int]$WaitSec = 150
)

$ErrorActionPreference = 'Continue'
$lines = New-Object System.Collections.ArrayList
function L($m) { [void]$lines.Add($m) }
function Dump {
  ($lines -join "`r`n") | Out-File -LiteralPath ("C:\temp\trae_handoff_" + $TaskId + ".log") -Encoding utf8
  ($lines -join "`r`n")
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class W {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint x, uint y, uint d, uint e);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT r);
  public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
}
"@

$traeCmd = 'C:\Users\zjx\AppData\Local\Programs\Trae CN\bin\trae-cn.cmd'
# 会话复用：给了 SessionDir 就用这个固定工作区，所有派单都落在同一个 Trae 会话里，
# 上下文能接着用，也不用每单重新打开工作区、重新点信任。
$dir = if ($SessionDir -ne '') { $SessionDir } else { Join-Path $WorkRoot $TaskId }
$todo = Join-Path $dir $PromptFile
L ('TASK=' + $TaskId)
L ('DIR=' + $dir)
L ('PROMPT=' + $todo)
if (-not (Test-Path -LiteralPath $todo)) { L 'FAIL=no_prompt_md'; Dump; exit 1 }

function Start-Trae {
  try {
    Start-Process -FilePath $traeCmd -ArgumentList ('"' + $dir + '"') -WorkingDirectory $dir -WindowStyle Hidden
    L 'LAUNCH_CALL=ok'
  } catch {
    L ('LAUNCH_CALL=err ' + $_.Exception.Message)
  }
}

function Find-TraeWindow {
  $p = Get-Process 'Trae CN' -ErrorAction SilentlyContinue |
       Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1
  if ($p) { return $p.MainWindowHandle } else { return [IntPtr]::Zero }
}

function Wait-TraeWindow([int]$Sec) {
  $deadline = (Get-Date).AddSeconds($Sec)
  while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 3
    $w = Find-TraeWindow
    if ($w -ne [IntPtr]::Zero) { return $w }
  }
  return [IntPtr]::Zero
}

# 先看有没有已经开着的 Trae：有就直接用这个窗口，不再启动、不再点信任。
$h = Find-TraeWindow
$reuse = ($h -ne [IntPtr]::Zero)
if ($reuse) {
  L 'REUSE=1（接着已有会话做）'
} else {
  Start-Trae
  $h = Wait-TraeWindow 45
  if ($h -eq [IntPtr]::Zero) {
    L 'SELFHEAL=kill_and_relaunch'
    Get-Process 'Trae CN' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 4
    Start-Trae
    $h = Wait-TraeWindow 45
    L ('HWND2=' + $h.ToInt64())
  }
}
L ('HWND=' + $h.ToInt64())
if ($h -eq [IntPtr]::Zero) { L 'FAIL=no_window'; Dump; exit 2 }

[void][W]::ShowWindow($h, 3)
[void][W]::SetForegroundWindow($h)
Start-Sleep -Seconds 3

$r = New-Object W+RECT
[void][W]::GetWindowRect($h, [ref]$r)
L ('RECT=' + $r.Left + ',' + $r.Top + ',' + $r.Right + ',' + $r.Bottom)

$tx = [int]($r.Left + 0.444 * ($r.Right - $r.Left))
$ty = [int]($r.Top + 0.572 * ($r.Bottom - $r.Top))
if ($reuse) {
  # 复用的窗口早就信任过这个工作区了，再点一次会点到别的地方去
  L 'TRUST_CLICK=skip'
} else {
  L ('TRUST_CLICK=' + $tx + ',' + $ty)
  [void][W]::SetCursorPos($tx, $ty)
  Start-Sleep -Milliseconds 400
  [void][W]::mouse_event(0x0002, 0, 0, 0, 0)
  Start-Sleep -Milliseconds 120
  [void][W]::mouse_event(0x0004, 0, 0, 0, 0)
  Start-Sleep -Seconds 2
}

$cx = [int]($r.Left + 0.28 * ($r.Right - $r.Left))
$cy = [int]($r.Top + 0.885 * ($r.Bottom - $r.Top))
L ('CLICK=' + $cx + ',' + $cy)

[void][W]::SetCursorPos($cx, $cy)
Start-Sleep -Milliseconds 400
[void][W]::mouse_event(0x0002, 0, 0, 0, 0)
Start-Sleep -Milliseconds 120
[void][W]::mouse_event(0x0004, 0, 0, 0, 0)
Start-Sleep -Milliseconds 800

# 指令里写绝对路径：复用的窗口有可能停在别的工作区，靠相对路径它找不到文件
$target = Join-Path $dir $Artifact
$instr = 'Read "' + $todo + '" and follow it strictly, then write the result to "' + $target + '" and stop.'
Set-Clipboard -Value $instr
Start-Sleep -Milliseconds 300
[System.Windows.Forms.SendKeys]::SendWait('^v')
Start-Sleep -Seconds 1
[System.Windows.Forms.SendKeys]::SendWait('{ENTER}')
L 'SENT'

$deadline = (Get-Date).AddSeconds($WaitSec)
$hit = $false
while ((Get-Date) -lt $deadline) {
  Start-Sleep -Seconds 3
  if (Test-Path -LiteralPath $target) {
    $f = Get-Item -LiteralPath $target
    if ($f.Length -gt 0) { $hit = $true; L ('ARTIFACT_BYTES=' + $f.Length); break }
  }
}
if (-not $hit) { L 'FAIL=artifact_timeout'; Dump; exit 3 }

if ($OutRoot -ne '') {
  if (-not (Test-Path -LiteralPath $OutRoot)) { New-Item -ItemType Directory -Path $OutRoot -Force | Out-Null }
  Copy-Item -LiteralPath $target -Destination (Join-Path $OutRoot $Artifact) -Force
  L ('COPIED_TO=' + (Join-Path $OutRoot $Artifact))
}

L 'RESULT=ok'
Dump
exit 0
