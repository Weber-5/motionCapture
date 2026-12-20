param([Parameter(Mandatory = $true)][string]$Work)
$ErrorActionPreference = 'Stop'
$Work = (Resolve-Path -LiteralPath $Work).Path
$gitRoot = Split-Path (Split-Path (Get-Command git.exe).Source -Parent) -Parent
$bash = Join-Path $gitRoot 'usr\bin\bash.exe'
$locator = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = & $locator -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'Install Visual Studio C++ Build Tools and Windows SDK.' }
& (Join-Path $vs 'Common7\Tools\Launch-VsDevShell.ps1') -Arch amd64 -HostArch amd64 -SkipAutomaticLocation
$env:PATH = $Work + ';' + $env:PATH + ';' + (Join-Path $gitRoot 'usr\bin')
$env:MSYS2_ARG_CONV_EXCL = '-NM;-def:'
$env:CHERE_INVOKING = '1'
$flags = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'ffmpeg.flags') -Raw).Trim() -split '\s+'
Push-Location (Join-Path $Work 'ffmpeg-final')
try {
    & $bash --noprofile --norc -c './configure --prefix="$PWD/../ffmpeg-sdk" "$@"' configure @flags
    if ($LASTEXITCODE) { throw 'FFmpeg configure failed. Inspect ffbuild/config.log.' }
    & $bash --noprofile --norc -c 'make -j6 && make install'
    if ($LASTEXITCODE) { throw 'FFmpeg shared library build failed.' }
} finally {
    Pop-Location
}
$sdk = Join-Path $Work 'ffmpeg-sdk'
Get-ChildItem -LiteralPath (Join-Path $sdk 'bin') -Filter '*.lib' | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $sdk 'lib')
}
