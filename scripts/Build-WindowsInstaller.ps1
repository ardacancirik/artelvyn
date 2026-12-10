#requires -Version 7.0
[CmdletBinding()]
param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot '../dist/windows'),
    [string]$WorkDirectory = (Join-Path $PSScriptRoot '../.validation/windows-installer'),
    [string]$Uv = 'uv',
    [switch]$Offline,
    [switch]$ValidationInstaller
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if (-not $IsWindows -or [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne 'X64') {
    throw 'Build this installer with PowerShell 7 on Windows x64.'
}

$repository = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$installerSources = Join-Path $PSScriptRoot 'windows'
$buildRoot = (New-Item -ItemType Directory -Force $WorkDirectory).FullName
$destination = (New-Item -ItemType Directory -Force $OutputDirectory).FullName
$cache = (New-Item -ItemType Directory -Force (Join-Path $buildRoot 'cache')).FullName
$build = (New-Item -ItemType Directory (Join-Path $buildRoot ('build-' + [guid]::NewGuid().ToString('N')))).FullName
$payload = (New-Item -ItemType Directory (Join-Path $build 'payload')).FullName
$runtime = Join-Path $payload 'runtime'
$compilerRoot = Join-Path $build 'compiler'
$pythonVersion = '3.13.17'
$nsisVersion = '3.13'
$utf8 = [System.Text.UTF8Encoding]::new($false)
$csc = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
if (-not (Test-Path -LiteralPath $csc -PathType Leaf)) {
    throw 'The Windows .NET Framework compiler is required to build the launcher.'
}
$uvPath = (Get-Command $Uv -CommandType Application).Source
$uvArguments = @()
if ($Offline) { $uvArguments += '--offline' }

function Invoke-Uv {
    & $uvPath @uvArguments @args
    if ($LASTEXITCODE -ne 0) {
        throw "uv failed with code $LASTEXITCODE."
    }
}

function Get-PinnedArchive {
    param([string]$Name, [string]$Uri, [string]$Sha256)

    $archive = Join-Path $cache $Name
    if (Test-Path -LiteralPath $archive) {
        if ((Get-FileHash -LiteralPath $archive).Hash -ne $Sha256) {
            throw "The cached $Name has the wrong SHA-256. Replace it with the verified archive."
        }
        return $archive
    }
    if ($Offline) { throw "Offline build cache is missing $Name." }
    $incoming = Join-Path $build $Name
    & curl.exe --fail --silent --show-error --location --max-time 180 --output $incoming $Uri
    if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $incoming).Hash -ne $Sha256) {
        throw "Download or checksum verification failed for $Name."
    }
    Copy-Item -LiteralPath $incoming -Destination $archive
    return $archive
}

$pythonArchive = Get-PinnedArchive "python-$pythonVersion-embed-amd64.zip" `
    "https://www.python.org/ftp/python/$pythonVersion/python-$pythonVersion-embed-amd64.zip" `
    '9E35319BFFEDAB8B36AD44D8F377CB4F1733BCEC257A0B6D04D94F01486DDB38'
$nsisArchive = Get-PinnedArchive "nsis-$nsisVersion.zip" `
    "https://github.com/tauri-apps/binary-releases/releases/download/nsis-$nsisVersion/nsis-$nsisVersion.zip" `
    'BA63DFFC4410EE89193E1CB5A41989991BD77C61068DA17E3156D136B7B0B3D8'
Expand-Archive -LiteralPath $pythonArchive -DestinationPath $runtime
Expand-Archive -LiteralPath $nsisArchive -DestinationPath $compilerRoot
$python = Join-Path $runtime 'python.exe'
$sitePackages = Join-Path $runtime 'Lib/site-packages'
$makensis = Join-Path $compilerRoot "nsis-$nsisVersion/Bin/makensis.exe"
Set-Content -LiteralPath (Join-Path $runtime 'python313._pth') -Encoding Ascii `
    -Value @('python313.zip', '.', 'Lib/site-packages', 'import site')

$requirements = Join-Path $build 'requirements.txt'
$wheelDirectory = Join-Path $build 'wheel'
Push-Location $repository
try {
    Invoke-Uv export --locked --format requirements-txt --no-dev --extra desktop --extra mcp --no-emit-project --output-file $requirements | Out-Null
    Invoke-Uv build --wheel --out-dir $wheelDirectory
    $wheels = @(Get-ChildItem -LiteralPath $wheelDirectory -Filter '*.whl' -File)
    if ($wheels.Count -ne 1 -or -not ($wheels[0].Name -match '^artelvyn-(\d+\.\d+\.\d+)-py3-none-any\.whl$')) {
        throw 'Expected one Artelvyn wheel with a numeric major.minor.patch version.'
    }
    $version = $Matches[1]
    Invoke-Uv pip install --python $python --target $sitePackages --require-hashes --requirements $requirements
    Invoke-Uv pip install --python $python --target $sitePackages --no-deps $wheels[0].FullName
} finally {
    Pop-Location
}

$launcher = Join-Path $payload 'Artelvyn.exe'
& $csc /nologo /target:winexe /platform:x64 /optimize+ /reference:System.Windows.Forms.dll `
    "/out:$launcher" (Join-Path $installerSources 'Launcher.cs')
if ($LASTEXITCODE -ne 0) { throw 'The Artelvyn launcher failed to compile.' }
Copy-Item -LiteralPath (Join-Path $installerSources 'artelvyn.cmd') -Destination $payload
Copy-Item -LiteralPath (Join-Path $repository 'LICENSE') -Destination (Join-Path $payload 'LICENSE.txt')
Copy-Item -LiteralPath (Join-Path $compilerRoot "nsis-$nsisVersion/COPYING") -Destination (Join-Path $payload 'LICENSE-NSIS.txt')

$receipt = [ordered]@{
    product = 'Artelvyn'
    version = $version
    python = $pythonVersion
    architecture = 'x64'
    wheel_sha256 = (Get-FileHash -LiteralPath $wheels[0].FullName).Hash.ToLowerInvariant()
    lock_sha256 = (Get-FileHash -LiteralPath (Join-Path $repository 'uv.lock')).Hash.ToLowerInvariant()
}
[System.IO.File]::WriteAllText((Join-Path $payload 'artelvyn-install.json'), ($receipt | ConvertTo-Json), $utf8)

& $python -B -c "import struct, webview, mcp; import artelvyn; assert struct.calcsize('P') == 8"
if ($LASTEXITCODE -ne 0) { throw 'The standalone Python runtime could not import the desktop application.' }

$prefixLength = $payload.Length + 1
$files = Get-ChildItem -LiteralPath $payload -Recurse -Force -File | Sort-Object FullName
$folders = Get-ChildItem -LiteralPath $payload -Recurse -Force -Directory | Sort-Object @{Expression={$_.FullName.Length};Descending=$true}
$longestFile = ($files | ForEach-Object {$_.FullName.Length - $payload.Length} | Measure-Object -Maximum).Maximum
$longestDirectory = ($folders | ForEach-Object {$_.FullName.Length - $payload.Length} | Measure-Object -Maximum).Maximum
$maxInstallDirectory = 259 - [Math]::Max($longestFile, $longestDirectory + 12)
$removal = @(
    '!macro RemovePayload'
    '  StrCpy $2 "0"'
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($prefixLength)
        if ($relative -eq 'artelvyn-install.json') { continue }
        '  ClearErrors'
        '  Delete "$INSTDIR\' + $relative.Replace('$','$$') + '"'
        '  IfErrors 0 +2'
        '  StrCpy $2 "1"'
    }
    foreach ($folder in $folders) {
        '  RMDir "$INSTDIR\' + $folder.FullName.Substring($prefixLength).Replace('$','$$') + '"'
    }
    '!macroend'
)
$removalFile = Join-Path $build 'uninstall-files.nsh'
[System.IO.File]::WriteAllLines($removalFile, $removal, $utf8)

function Compile-Setup {
    param([string]$Output, [string[]]$Defines = @())
    & $makensis /WX /V2 "/DAPP_VERSION=$version" "/DPAYLOAD=$payload" "/DPAYLOAD_REMOVAL=$removalFile" `
        "/DMAX_INSTALL_DIRECTORY=$maxInstallDirectory" "/DSETUP_FILE=$Output" @Defines (Join-Path $installerSources 'installer.nsi')
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $Output -PathType Leaf)) {
        throw 'NSIS failed to compile the installer.'
    }
}

$setup = Join-Path $destination "Artelvyn-$version-win-x64-setup.exe"
Compile-Setup $setup
$hash = (Get-FileHash -LiteralPath $setup).Hash.ToLowerInvariant()
[System.IO.File]::WriteAllText("$setup.sha256", "$hash  $([System.IO.Path]::GetFileName($setup))`n", $utf8)
$result = [ordered]@{ setup = $setup; work = $build }
if ($ValidationInstaller) {
    $validation = Join-Path $build 'Artelvyn-validation-setup.exe'
    Compile-Setup $validation @('/DAPP_NAME=Artelvyn Validation', '/DAPP_KEY=Artelvyn.Validation')
    $result['validation_setup'] = $validation
}
$result | ConvertTo-Json
