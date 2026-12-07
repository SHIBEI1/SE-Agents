$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = "$root\src;$root\vendor"
$env:PYTHONUTF8 = '1'
Set-Location -LiteralPath $root
& $(if ($env:HOMEWORK2_PYTHON) { $env:HOMEWORK2_PYTHON } else { "python" }) -m orchestrator.dashboard
