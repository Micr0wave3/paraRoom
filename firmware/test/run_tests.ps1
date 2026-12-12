# Build and run the firmware core host tests with MSYS2 GCC (ucrt64).
# Usage: powershell -File firmware/test/run_tests.ps1 [-Gcc C:\msys64\ucrt64\bin\gcc.exe]
param([string]$Gcc = "C:\msys64\ucrt64\bin\gcc.exe")
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$core = Join-Path $here "..\src\core"
$out = Join-Path $here "build"
New-Item -ItemType Directory -Force $out | Out-Null
$env:PATH = (Split-Path -Parent $Gcc) + ";" + $env:PATH
$srcs = @("$core\pr_config.c", "$core\pr_fir.c", "$core\pr_dsp.c", "$core\pr_ui.c", "$core\pr_store.c", "$here\test_core.c")
& $Gcc -std=c11 -O2 -Wall -Wextra -Wpedantic -Wconversion -Wno-sign-conversion -Werror `
    -ftrapv "-I$core" @srcs -o "$out\test_core.exe" -lm
if ($LASTEXITCODE -ne 0) { exit 1 }
& "$out\test_core.exe"
exit $LASTEXITCODE
