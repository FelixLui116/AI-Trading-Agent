# 阿聞／米米每日研究：以最小權限呼叫獨立版 claude CLI（未設排程）。
# 前提：PATH 上有 claude，且已執行過 `claude` 登入。
$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$LogDir = Join-Path $Root 'logs\awen-mimi'
New-Item -ItemType Directory -Force $LogDir | Out-Null
$London = [TimeZoneInfo]::ConvertTimeBySystemTimeZoneId([DateTime]::UtcNow, 'GMT Standard Time')
$Log = Join-Path $LogDir ($London.ToString('yyyyMMdd-HHmmss') + '.log')

if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
    "claude CLI not found on PATH; skipped" | Out-File -Encoding utf8 $Log
    exit 4
}

$Py = 'tools/stock-monitor/worker-env/Scripts/python.exe'
$Allowed = @(
    'WebSearch', 'WebFetch', 'Read',
    'Write(reports/**)',
    "Bash($Py -B -m scanner.news_handoff:*)",
    "Bash($Py -B -m scanner.research_cycle:*)",
    "Bash($Py -B -m scanner.social_sources:*)",
    'Edit(reports/**)'
) -join ','
$Prompt = Get-Content -Raw -Encoding utf8 (Join-Path $Root 'scripts\awen-mimi-prompt.md')

$Prompt | & claude -p --allowedTools $Allowed --max-turns 60 2>&1 | Out-File -Encoding utf8 $Log
exit $LASTEXITCODE
