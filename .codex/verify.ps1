# Run from any directory. This wrapper never activates an environment in the caller.
[CmdletBinding()]
param(
    [Parameter(Position=0)]
    [ValidateSet('setup','doctor','launch','smoke','01','02','03','04','05','06','07','08','all','cleanup')]
    [string]$Stage = 'smoke',
    [ValidateSet('cuda','cpu')][string]$Device = 'cuda',
    [switch]$Fetch,
    [switch]$Native,
    [switch]$Acceptance,
    [string]$Take,
    [string]$RunId
)
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$skill = Join-Path $PSScriptRoot 'skills\verify-motioncapture'
$app = Join-Path $project '.venv\Scripts\python.exe'
$toolsRoot = Join-Path $project '.local\verification\tools'
$tools = Join-Path $toolsRoot 'Scripts\python.exe'
$browserPath = Join-Path $project '.local\verification\browsers'
$localBrowsers = Join-Path $env:LOCALAPPDATA 'ms-playwright'
$previous = @{}
foreach ($key in @('PYTHONUTF8','PYTHONDONTWRITEBYTECODE','PLAYWRIGHT_BROWSERS_PATH','UV_NO_PROGRESS')) {
    $previous[$key] = [Environment]::GetEnvironmentVariable($key,'Process')
}
function Invoke-VerificationInstall {
    param([string]$Program, [string[]]$Parameters)
    & $Program @Parameters
    if ($LASTEXITCODE -ne 0) { throw "Verification dependency setup failed ($LASTEXITCODE)" }
}
Push-Location -LiteralPath $project
try {
    $env:PYTHONUTF8 = '1'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:UV_NO_PROGRESS = '1'
    if ($Fetch -and $Stage -ne 'setup') { throw '-Fetch is only for setup.' }
    if ($Stage -eq 'setup') {
        if (-not (Test-Path -LiteralPath $app -PathType Leaf)) {
            if (Test-Path -LiteralPath (Join-Path $project '.venv')) { throw 'Incomplete existing .venv. Inspect before repairing it.' }
            Invoke-VerificationInstall 'uv' @('sync','--locked','--python','3.12','--extra',$Device,'--group','dev')
        }
        if (-not (Test-Path -LiteralPath $tools -PathType Leaf)) {
            if (Test-Path -LiteralPath $toolsRoot) { throw 'Incomplete verification venv. Inspect it before continuing.' }
            Invoke-VerificationInstall 'uv' @('venv','--no-project','--python',$app,$toolsRoot)
        }
        $pins = Join-Path $skill 'scripts\requirements.txt'
        Invoke-VerificationInstall 'uv' @('pip','install','--only-binary',':all:','--python',$tools,'-r',$pins)
        Invoke-VerificationInstall 'uv' @('pip','check','--python',$tools)
        Invoke-VerificationInstall 'uv' @('pip','check','--python',$app)
        $manifest = Join-Path $toolsRoot 'Lib\site-packages\playwright\driver\package\browsers.json'
        $browsers = (Get-Content -LiteralPath $manifest -Raw | ConvertFrom-Json).browsers
        $revision = ($browsers | Where-Object { $_.name -eq 'chromium-headless-shell' }).revision
        $shell = "chromium_headless_shell-$revision\chrome-headless-shell-win64\chrome-headless-shell.exe"
        $existing = if ($env:PLAYWRIGHT_BROWSERS_PATH) { $env:PLAYWRIGHT_BROWSERS_PATH } else { $localBrowsers }
        if (-not (Test-Path -LiteralPath (Join-Path $existing $shell) -PathType Leaf)) {
            $env:PLAYWRIGHT_BROWSERS_PATH = $browserPath
            Invoke-VerificationInstall $tools @('-B','-m','playwright','install','--only-shell','chromium')
        }
    }
    if (-not (Test-Path -LiteralPath $app -PathType Leaf)) { throw 'Run .\.codex\verify.ps1 setup first.' }
    if (Test-Path -LiteralPath $browserPath -PathType Container) { $env:PLAYWRIGHT_BROWSERS_PATH = $browserPath }
    $params = @('-B','-X','utf8',(Join-Path $skill 'scripts\verify.py'),$Stage,'--device',$Device)
    if ($Native) { $params += '--native' }
    if ($Fetch) { $params += '--fetch' }
    if ($Acceptance) { $params += '--acceptance' }
    if ($Take) { $params += @('--take',$Take) }
    if ($RunId) { $params += @('--run-id',$RunId) }
    & $app @params
    $rc = $LASTEXITCODE
} finally {
    Pop-Location
    foreach ($key in $previous.Keys) {
        if ($null -eq $previous[$key]) {
            [Environment]::SetEnvironmentVariable($key,[NullString]::Value,'Process')
        } else {
            [Environment]::SetEnvironmentVariable($key,$previous[$key],'Process')
        }
    }
}
exit $rc
