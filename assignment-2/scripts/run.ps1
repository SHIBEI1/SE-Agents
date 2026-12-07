param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)
$ErrorActionPreference = 'Stop'
$env:PYTHONUTF8 = '1'
$root = Split-Path -Parent $PSScriptRoot
$python = $(if ($env:HOMEWORK2_PYTHON) { $env:HOMEWORK2_PYTHON } else { "python" })
$env:PYTHONPATH = "$root\src;$root\vendor"
Set-Location -LiteralPath $root
& $python -m orchestrator @Arguments
exit $LASTEXITCODE
