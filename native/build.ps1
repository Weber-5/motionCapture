# Build the small Windows UVC worker with the installed Visual C++ toolchain.
$ErrorActionPreference = 'Stop'
$locator = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$vs = & $locator -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'Install Visual Studio C++ Build Tools with the Windows SDK.' }
& (Join-Path $vs 'Common7\Tools\Launch-VsDevShell.ps1') -Arch amd64 -HostArch amd64 -SkipAutomaticLocation
$target = Join-Path (Split-Path $PSScriptRoot -Parent) '.local\native'
New-Item -ItemType Directory -Force -Path $target | Out-Null
Push-Location -LiteralPath $target
try {
    & cl.exe /nologo /std:c++17 /utf-8 /O2 /EHsc /W4 /permissive- /DUNICODE /D_UNICODE /Fe:uvc.exe (Join-Path $PSScriptRoot 'uvc.cpp') /link mf.lib mfplat.lib mfreadwrite.lib mfuuid.lib ole32.lib strmiids.lib
    if ($LASTEXITCODE -ne 0) { throw 'UVC build failed' }
    Write-Output (Join-Path $target 'uvc.exe')
} finally {
    Pop-Location
}
