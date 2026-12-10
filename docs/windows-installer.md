# Install Artelvyn on Windows

1. Get the x64 setup executable and its SHA-256 file from the same release. Check the executable with PowerShell `Get-FileHash -Algorithm SHA256` before running it. The development installer is unsigned.
2. Run setup on Windows 10 or 11 x64. Use the default location or choose a short, empty installation path. Setup creates a Start Menu shortcut and an uninstall entry for the current Windows user. Install Microsoft Edge WebView2 Evergreen Runtime if Windows does not already have it. [Windows path limits](https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation) · [Microsoft WebView2 Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/)
3. Open **Artelvyn** from Start. Open a game folder from the **Project** menu. To use the CLI or the project-scoped MCP server, invoke `artelvyn.cmd` from the installation folder. Run `artelvyn.cmd doctor --json` to see the Studio home and available hardware.
4. Install Blender and configure the optional ComfyUI or TripoSR runtime for workflows that require them. The Studio registry and settings live in `%LOCALAPPDATA%/Artelvyn` by default, and each game folder keeps its own project configuration and exports.
5. To update, close the Studio and any running Artelvyn commands, uninstall the application in Windows Settings, and run the new setup. Uninstall removes its tracked program files, Start Menu shortcut, and uninstall registration. Settings, projects, exports, and other files have their own locations and remain available.

## Build the setup executable

From a source checkout on Windows x64, open PowerShell 7 with `uv`, a local Python installation for the build, and the Windows .NET Framework compiler available. The build verifies the downloaded Python and NSIS archives, packages the desktop and MCP dependencies from `uv.lock`, and writes the executable and checksum to `dist/windows`. Run with `-Offline` when the archives and dependency wheels or source distributions are already cached. [Python 3.13.17 release](https://www.python.org/downloads/release/python-31317/) · [NSIS 3.13](https://sourceforge.net/projects/nsis/files/NSIS%203/3.13/)

```powershell
./scripts/Build-WindowsInstaller.ps1
```

## Validate the installer locally

Build the separately named validation setup and run it with the smoke script. The validation setup uses its own Windows registration and Start Menu shortcut. The smoke test installs to an isolated directory, exercises the packaged CLI and a generated asset export, and uninstalls the validation build.

```powershell
$release = ./scripts/Build-WindowsInstaller.ps1 -ValidationInstaller | ConvertFrom-Json
./scripts/Test-WindowsInstaller.ps1 -Installer $release.validation_setup
```

The manual **Package Artelvyn for Windows** GitHub Actions workflow runs the same installer smoke test and stores the setup executable, its checksum, the source archive, and the wheel as workflow artifacts.
