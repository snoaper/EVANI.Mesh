# E.Mesh: get the pinned uv (Astral, MIT/Apache-2.0) into vendor\uv, checked before anything from it is unpacked or run.
#
# emesh.cmd runs this text as a script block (so Windows' script policy is not involved):
#   powershell -NoProfile -NonInteractive -Command "& ([scriptblock]::Create([IO.File]::ReadAllText($env:EMESH_GETUV)))"
#
# 1. vendor\uv\uv.exe already there with the pinned SHA-256: nothing to do.
# 2. Otherwise the pinned release zip is downloaded into a new, empty folder and hashed. A zip whose SHA-256 is not the
#    pinned one is deleted unopened and the script stops with exit code 1. Only a matching zip is unpacked (into another
#    new folder), and its uv.exe is checked again before it is copied into vendor\uv.
# -CheckOnly: step 1 only (exit 0 when the pinned uv.exe is in place, else 1); never downloads.
#
# The same three values are in backend\emesh\pins.py (tests\test_pins.py checks they agree).
# How to move the pin: docs\server-control.md, "Moving a pin".
param(
    [string]$Dest = $(Join-Path $env:EMESH_ROOT 'vendor\uv'),
    [string]$Url = 'https://github.com/astral-sh/uv/releases/download/0.11.23/uv-x86_64-pc-windows-msvc.zip',
    [string]$ZipSha256 = '02ad29f07e674d68726ba3bb1ff25b335d83515756e2b1a194bb56c3cc30e07c',
    [string]$ExeSha256 = '2a406d26f0f696d47314e5940006d99a3c450890383a0463ca776f3e47bbcf22',
    [switch]$CheckOnly
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Get-Sha256([string]$Path) { (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant() }

$exe = Join-Path $Dest 'uv.exe'
if ((Test-Path -LiteralPath $exe) -and ((Get-Sha256 $exe) -eq $ExeSha256.ToLowerInvariant())) {
    Write-Output "uv ok: $exe"
    exit 0
}
if ($CheckOnly) { exit 1 }

$work = Join-Path ([IO.Path]::GetTempPath()) ('emesh-uv-' + [guid]::NewGuid().ToString('N'))
$dl = Join-Path $work 'download'
$unz = Join-Path $work 'unpacked'
try {
    New-Item -ItemType Directory -Force $dl, $unz | Out-Null
    $zip = Join-Path $dl 'uv.zip'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $zip
    $got = Get-Sha256 $zip
    if ($got -ne $ZipSha256.ToLowerInvariant()) {
        Remove-Item -LiteralPath $zip -Force
        Write-Output "E.Mesh refused the uv download: it is not the pinned file (SHA-256 $got, expected $ZipSha256). Nothing from it was unpacked or run."
        exit 1
    }
    Expand-Archive -LiteralPath $zip -DestinationPath $unz -Force
    $newExe = Get-ChildItem -LiteralPath $unz -Recurse -Filter 'uv.exe' | Select-Object -First 1
    if (-not $newExe -or ((Get-Sha256 $newExe.FullName) -ne $ExeSha256.ToLowerInvariant())) {
        Write-Output "E.Mesh refused the uv download: its uv.exe is not the pinned one. Nothing from it was run."
        exit 1
    }
    New-Item -ItemType Directory -Force $Dest | Out-Null
    Get-ChildItem -LiteralPath $newExe.DirectoryName -Filter '*.exe' | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $Dest -Force }
    Write-Output "uv ok: $exe"
    exit 0
} catch {
    Write-Output "E.Mesh could not get uv: $($_.Exception.Message)"
    exit 1
} finally {
    if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue }
}
