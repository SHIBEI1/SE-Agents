param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$root = Split-Path -Parent $PSScriptRoot
$python = 'D:\codexwork\se-agents-runtime\venv\Scripts\python.exe'
$env:PYTHONPATH = "$root\src;$root\vendor"
Set-Location -LiteralPath $root
& $python -m orchestrator @Arguments
exit $LASTEXITCODE

