# 冒烟测试（Windows 版，同 smoke_serve.sh）：用打好的 tc.exe 起网页版（tc ui --no-browser），访问首页、用一次性链接换会话、
# 调一个要登录的接口，然后停掉。用法：pwsh packaging\smoke_serve.ps1 <tc.exe 的路径>；成功退出码 0。
# 数据目录用 TC_DATA_DIR（没设时用临时目录），不碰用户目录。不打印一次性 token。
param([Parameter(Mandatory)][string]$Exe)
$ErrorActionPreference = "Stop"
$Exe = (Resolve-Path $Exe).Path

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("tc-smoke-" + [guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null
if (-not $env:TC_DATA_DIR) { $env:TC_DATA_DIR = Join-Path $tmp "data" }
$env:PYTHONIOENCODING = "utf-8"
$log = Join-Path $tmp "ui.log"
$p = Start-Process $Exe -ArgumentList "ui", "--no-browser" -PassThru -NoNewWindow `
  -RedirectStandardOutput $log -RedirectStandardError (Join-Path $tmp "ui.err")

function Fail([string]$msg) {
  Write-Host "失败：$msg"
  foreach ($f in $log, (Join-Path $tmp "ui.err")) {
    if (Test-Path $f) { (Get-Content $f -Raw) -replace "t=[A-Za-z0-9_-]+", "t=***" | Write-Host }
  }
  Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
  exit 1
}

try {
  $url = $null
  for ($i = 0; -not $url -and $i -lt 150; $i++) {
    if ($p.HasExited) { Fail "tc ui 退出了（退出码 $($p.ExitCode)）" }
    if ((Test-Path $log) -and ((Get-Content $log -Raw) -match "http://127\.0\.0\.1:\d+/#/auth\?t=[A-Za-z0-9_-]+")) { $url = $Matches[0] }
    else { Start-Sleep -Milliseconds 200 }
  }
  if (-not $url) { Fail "tc ui 30 秒内没打印出链接" }
  $base = $url -replace "/#.*$", ""
  $token = $url -replace "^.*t=", ""
  for ($i = 0; $i -lt 150; $i++) {
    try { Invoke-WebRequest "$base/" -UseBasicParsing -TimeoutSec 5 | Out-Null; break } catch { Start-Sleep -Milliseconds 200 }
  }

  $r = Invoke-WebRequest "$base/" -UseBasicParsing -SkipHttpErrorCheck
  if ($r.StatusCode -ne 200 -or $r.Content -notmatch 'id="app"') { Fail "GET / 返回 $($r.StatusCode)，不是构建好的前端" }
  $r = Invoke-WebRequest "$base/api/session" -UseBasicParsing -SkipHttpErrorCheck
  if ($r.StatusCode -ne 401) { Fail "没登录的 /api/session 应该是 401，实际 $($r.StatusCode)" }
  $r = Invoke-WebRequest "$base/api/auth" -Method Post -UseBasicParsing -SkipHttpErrorCheck -SessionVariable s `
    -Headers @{ Origin = $base } -ContentType "application/json" -Body (@{ token = $token } | ConvertTo-Json)
  if ($r.StatusCode -ne 200) { Fail "POST /api/auth 换会话返回 $($r.StatusCode)" }
  foreach ($path in "/api/session", "/api/accounts") {
    $r = Invoke-WebRequest "$base$path" -UseBasicParsing -SkipHttpErrorCheck -WebSession $s
    if ($r.StatusCode -ne 200) { Fail "有会话的 $path 返回 $($r.StatusCode)" }
  }
  Write-Host "网页版正常：$base（首页、换会话、/api/session、/api/accounts）"
} finally {
  Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
  Wait-Process -Id $p.Id -Timeout 10 -ErrorAction SilentlyContinue
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
exit 0
