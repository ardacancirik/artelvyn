#requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Installer,
    [string]$WorkDirectory = (Join-Path $PSScriptRoot '../.validation/windows-installer'),
    [string]$NativeSmokeScript
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$setup = Get-Item -LiteralPath $Installer
$application = 'Artelvyn Validation'
$key = 'HKCU:/Software/Microsoft/Windows/CurrentVersion/Uninstall/Artelvyn.Validation'
if ($setup.VersionInfo.ProductName -ne $application) {
    throw 'Supply the separate validation installer emitted by Build-WindowsInstaller.ps1 -ValidationInstaller.'
}
if (Test-Path -LiteralPath $key) {
    throw 'The validation product already has an uninstall record. Finish uninstalling that validation build first.'
}
if ($NativeSmokeScript) {
    $NativeSmokeScript = (Resolve-Path -LiteralPath $NativeSmokeScript).Path
}
$root = (New-Item -ItemType Directory -Force $WorkDirectory).FullName
$test = (New-Item -ItemType Directory (Join-Path $root ('setup ' + [guid]::NewGuid().ToString('N').Substring(0, 12)))).FullName
$installation = Join-Path $test 'Installed Studio'
$studio = Join-Path $test 'Studio Data'
$game = (New-Item -ItemType Directory (Join-Path $test 'Game Project')).FullName
$occupied = (New-Item -ItemType Directory (Join-Path $test 'Existing Folder')).FullName
$programs = [Environment]::GetFolderPath([Environment+SpecialFolder]::Programs)
$shortcut = Join-Path $programs "$application.lnk"
$uninstaller = Join-Path $installation 'Uninstall.exe'

function Invoke-SilentProcess {
    param([string]$Executable, [string]$Arguments)
    $running = Start-Process -FilePath $Executable -ArgumentList $Arguments -WindowStyle Hidden -PassThru
    if (-not $running.WaitForExit(90000)) {
        $running.Kill()
        throw "Installer process timed out: $Executable"
    }
    return $running.ExitCode
}

function Remove-ValidationInstallation {
    if (-not (Test-Path -LiteralPath $key) -or -not (Test-Path -LiteralPath $uninstaller)) { return }
    if ((Get-ItemPropertyValue -LiteralPath $key -Name InstallLocation) -ne $installation) {
        throw 'The validation uninstall record points to a different installation.'
    }
    $status = Invoke-SilentProcess $uninstaller '/S'
    if ($status -ne 0) { throw "Could not start the validation uninstaller (exit $status)." }
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while ((Test-Path -LiteralPath $key) -or (Test-Path -LiteralPath $uninstaller)) {
        if ($timer.Elapsed.TotalSeconds -ge 40) { throw 'The validation uninstaller did not finish.' }
        Start-Sleep -Milliseconds 200
    }
}

$unrelated = Join-Path $occupied 'keep-me.txt'
Set-Content -LiteralPath $unrelated -Value 'existing fixture'
$status = Invoke-SilentProcess $setup.FullName "/S /D=$occupied"
if ($status -ne 2 -or (Get-Content -LiteralPath $unrelated -Raw).Trim() -ne 'existing fixture') {
    throw 'The installer changed or accepted a directory with existing content.'
}
$tooLong = Join-Path $test ('x' * 130)
if ((Invoke-SilentProcess $setup.FullName "/S /D=$tooLong") -ne 2 -or (Test-Path -LiteralPath $tooLong)) {
    throw 'Setup did not reject a destination that would exceed Windows path limits.'
}

try {
    $status = Invoke-SilentProcess $setup.FullName "/S /D=$installation"
    if ($status -ne 0) { throw "Clean validation installation failed (exit $status)." }
    $record = Get-ItemProperty -LiteralPath $key
    $quotedUninstaller = '"' + $uninstaller + '"'
    if ($record.DisplayName -ne $application -or $record.InstallLocation -ne $installation -or
        $record.UninstallString -ne $quotedUninstaller -or $record.QuietUninstallString -ne "$quotedUninstaller /S") {
        throw 'The per-user uninstall record is incomplete.'
    }
    if (-not (Test-Path -LiteralPath $shortcut)) { throw 'The Start Menu shortcut is missing.' }
    $shortcutTarget = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut).TargetPath
    if ($shortcutTarget -ne (Join-Path $installation 'Artelvyn.exe')) {
        throw 'The Start Menu shortcut does not target the installed launcher.'
    }
    if ((Invoke-SilentProcess $setup.FullName "/S /D=$installation") -ne 2) {
        throw 'Setup allowed a second installation over the registered application.'
    }

    $cli = Join-Path $installation 'artelvyn.cmd'
    $diagnostics = & $cli --home $studio doctor --json
    if ($LASTEXITCODE -ne 0 -or ($diagnostics | ConvertFrom-Json).home -ne $studio) {
        throw 'The installed CLI did not run correctly from a path containing spaces.'
    }
    $python = Join-Path $installation 'runtime/python.exe'
    & $python -B (Join-Path $PSScriptRoot 'windows/smoke-installed.py') $studio $game
    if ($LASTEXITCODE -ne 0) { throw 'The installed asset generation and export smoke test failed.' }
    if ($NativeSmokeScript) {
        & $python -B $NativeSmokeScript
        if ($LASTEXITCODE -ne 0) { throw 'The installed runtime did not pass the native WebView2 smoke test.' }
    }

    $fileLock = [IO.File]::Open($python, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $status = Invoke-SilentProcess $uninstaller "/S _?=$installation"
        if ($status -ne 3 -or -not (Test-Path -LiteralPath $cli) -or -not (Test-Path -LiteralPath $key)) {
            throw 'Uninstall did not stop while an installed runtime file was in use.'
        }
    } finally {
        $fileLock.Dispose()
    }

    $added = Join-Path $installation 'keep-me.txt'
    Set-Content -LiteralPath $added -Value 'untracked fixture'
    Remove-ValidationInstallation
    $remaining = @(Get-ChildItem -LiteralPath $installation -Force)
    if ((Test-Path -LiteralPath $shortcut) -or $remaining.Count -ne 1 -or $remaining[0].FullName -ne $added -or
        -not (Test-Path -LiteralPath (Join-Path $studio 'registry.sqlite3')) -or
        -not (Test-Path -LiteralPath (Join-Path $game 'generated/installed-ripple/r000001/artelvyn-manifest.json'))) {
        throw 'Uninstall did not remove the tracked program files while preserving project and user data.'
    }
    Write-Output "Setup, installed CLI, asset export, and uninstall passed. Evidence: $test"
} finally {
    Remove-ValidationInstallation
}
