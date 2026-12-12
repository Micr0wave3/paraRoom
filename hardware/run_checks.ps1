# Regenerate everything and run every check. Usage (from the repo root):
#   powershell -ExecutionPolicy Bypass -File hardware\run_checks.ps1 [-NoRoute]
param([switch]$NoRoute)
$ErrorActionPreference = "Stop"
$py  = "C:\Program Files\KiCad\10.0\bin\python.exe"
$cli = "C:\Program Files\KiCad\10.0\bin\kicad-cli.exe"
$hw  = $PSScriptRoot

function Invoke-Step($name, [scriptblock]$body) {
    Write-Host "== $name" -ForegroundColor Cyan
    & $body
    if ($LASTEXITCODE -ne 0) { throw "$name failed (exit $LASTEXITCODE)" }
}

Invoke-Step "BOM"       { & $py "$hw\checks\check_bom.py" }
Invoke-Step "libraries" { & $py "$hw\gen\libgen.py" }
Invoke-Step "lib check" { & $py "$hw\checks\check_lib.py" }
Invoke-Step "circuit"   { & $py "$hw\checks\check_circuit.py" }
Invoke-Step "schematic" { & $py "$hw\gen\schgen.py" }
Invoke-Step "ERC"       { & $py "$hw\checks\check_erc.py" }
Invoke-Step "netlist"   { & $py "$hw\checks\check_netlist.py" }
Invoke-Step "3D models" { & $py "$hw\gen\models3d.py" }
Invoke-Step "PCB"       { & $py "$hw\gen\pcbgen.py" }
Invoke-Step "heights"   { & $py "$hw\gen\heights.py" }
Invoke-Step "case + fit check" { & $py "$hw\gen\case.py" }
if (-not $NoRoute) {
    Invoke-Step "route" { & $py "$hw\gen\router.py" }
}
Invoke-Step "DRC"       { & $py "$hw\checks\check_drc.py" }
Write-Host "ALL CHECKS PASSED" -ForegroundColor Green
