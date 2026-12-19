param([switch]$Installer)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

if ($env:OS -ne "Windows_NT") {
  throw "This build must run on Windows with x64 Python."
}

function Invoke-Checked {
  param([string]$Executable, [string[]]$CommandArgs)
  & $Executable @CommandArgs
  if ($LASTEXITCODE -ne 0) {
    throw "Command failed with exit code ${LASTEXITCODE}: $Executable"
  }
}

$ProjectDir = Split-Path -Parent $PSScriptRoot
$AllParseErrors = @()
Get-ChildItem -LiteralPath $PSScriptRoot -Filter "*.ps1" | ForEach-Object {
  $Tokens = $null
  $ParseErrors = $null
  [void][System.Management.Automation.Language.Parser]::ParseFile($_.FullName, [ref]$Tokens, [ref]$ParseErrors)
  $AllParseErrors += $ParseErrors
}
if ($AllParseErrors.Count -gt 0) {
  $AllParseErrors | Format-List
  throw "PowerShell script parsing failed."
}
$Node = Get-Command node -ErrorAction SilentlyContinue
if (-not $Node) { throw "Install Node.js 22 or newer first." }
$NodeVersion = & $Node.Source --version
if ($LASTEXITCODE -ne 0 -or [int]($NodeVersion.TrimStart("v").Split(".")[0]) -lt 22) {
  throw "Node.js 22 or newer is required."
}

$Pnpm = Get-Command pnpm.cmd -ErrorAction SilentlyContinue
if (-not $Pnpm) { $Pnpm = Get-Command pnpm -ErrorAction SilentlyContinue }
$Corepack = Get-Command corepack -ErrorAction SilentlyContinue
if (-not $Pnpm -and -not $Corepack) { throw "Install pnpm 11.25.0 or enable Corepack first." }

$MakeNsis = $null
if ($Installer) {
  $NsisCommand = Get-Command makensis.exe -ErrorAction SilentlyContinue
  if ($NsisCommand) {
    $MakeNsis = $NsisCommand.Source
  } elseif (${env:ProgramFiles(x86)}) {
    $Candidate = Join-Path ${env:ProgramFiles(x86)} "NSIS\makensis.exe"
    if (Test-Path -LiteralPath $Candidate) { $MakeNsis = $Candidate }
  }
  if (-not $MakeNsis) { throw "Install NSIS first, or omit -Installer to build a portable application." }
}

$SavedEncoding = [Environment]::GetEnvironmentVariable("PYTHONUTF8", "Process")
Push-Location $ProjectDir
try {
  $env:PYTHONUTF8 = "1"
  $VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
  if (-not (Test-Path -LiteralPath $VenvPython)) {
    $PythonLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($PythonLauncher) {
      Invoke-Checked -Executable $PythonLauncher.Source -CommandArgs @("-3.12", "-m", "venv", ".venv")
    } else {
      $Python = Get-Command python -ErrorAction Stop
      Invoke-Checked -Executable $Python.Source -CommandArgs @("-m", "venv", ".venv")
    }
  }
  Invoke-Checked -Executable $VenvPython -CommandArgs @("-c", "import sys, sysconfig; assert sys.version_info >= (3, 11), 'Python 3.11+ required'; assert sysconfig.get_platform() == 'win-amd64', 'Windows x64 Python required'")
  Invoke-Checked -Executable $VenvPython -CommandArgs @("-m", "pip", "install", "-r", "server/requirements-dev.txt", "-r", "server/requirements-packaging.txt")

  if ($Pnpm) {
    Invoke-Checked -Executable $Pnpm.Source -CommandArgs @("install", "--frozen-lockfile")
    Invoke-Checked -Executable $Pnpm.Source -CommandArgs @("test:source-text")
    Invoke-Checked -Executable $Pnpm.Source -CommandArgs @("typecheck")
    Invoke-Checked -Executable $Pnpm.Source -CommandArgs @("build")
  } else {
    Invoke-Checked -Executable $Corepack.Source -CommandArgs @("pnpm", "install", "--frozen-lockfile")
    Invoke-Checked -Executable $Corepack.Source -CommandArgs @("pnpm", "test:source-text")
    Invoke-Checked -Executable $Corepack.Source -CommandArgs @("pnpm", "typecheck")
    Invoke-Checked -Executable $Corepack.Source -CommandArgs @("pnpm", "build")
  }

  $BuildId = (Get-Date -Format "yyyyMMdd-HHmmss") + "-" + [guid]::NewGuid().ToString("N").Substring(0, 8)
  $BuildRoot = Join-Path $ProjectDir "build\windows\test-$BuildId"
  [void](New-Item -ItemType Directory -Path $BuildRoot)
  $SavedDataDir = [Environment]::GetEnvironmentVariable("MINGYAN_DATA_DIR", "Process")
  try {
    $env:MINGYAN_DATA_DIR = Join-Path $BuildRoot "unit-test-data"
    Invoke-Checked -Executable $VenvPython -CommandArgs @("-m", "pytest", "-q", "server/tests")
  } finally {
    [Environment]::SetEnvironmentVariable("MINGYAN_DATA_DIR", $SavedDataDir, "Process")
  }

  Invoke-Checked -Executable $VenvPython -CommandArgs @("-m", "PyInstaller", "--noconfirm", "--distpath", (Join-Path $BuildRoot "dist"), "--workpath", (Join-Path $BuildRoot "work"), "packaging/mingyan-ai.spec")
  $AppDir = Join-Path $BuildRoot "dist\MingyanAI"
  $AppExe = Join-Path $AppDir "MingyanAI.exe"
  if (-not (Test-Path -LiteralPath $AppExe)) { throw "The Windows executable was not produced." }
  $Version = (Get-Content -LiteralPath "package.json" -Raw | ConvertFrom-Json).version
  $BuildInfo = [ordered]@{ version = $Version; buildId = $BuildId; platform = "windows-x64"; testBuild = $true; builtAt = (Get-Date).ToString("o") }
  $BuildInfo | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $AppDir "WindowsBuild.json") -Encoding UTF8

  $ReleaseDir = Join-Path $BuildRoot "pending"
  [void](New-Item -ItemType Directory -Path $ReleaseDir)
  $PortableZip = Join-Path $ReleaseDir "MingyanAI-$Version-test-$BuildId-Windows-x64.zip"
  $UninstallList = Join-Path $BuildRoot "uninstall-files.nsh"
  Invoke-Checked -Executable $VenvPython -CommandArgs @("-m", "scripts.windows_payload", $AppDir, $BuildId, $PortableZip, $UninstallList)
  $Extracted = Join-Path $BuildRoot "便携版 验收"
  Expand-Archive -LiteralPath $PortableZip -DestinationPath $Extracted
  $ExtractedExe = Join-Path $Extracted "MingyanAI\MingyanAI.exe"
  & (Join-Path $PSScriptRoot "test-windows-offline.ps1") -ExePath $ExtractedExe -ExpectedVersion $Version

  if ($Installer) {
    $VersionMatch = [regex]::Match($Version, '^(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?$')
    if (-not $VersionMatch.Success) { throw "Add an explicit NSIS version mapping for this version format." }
    $Fourth = if ($VersionMatch.Groups[4].Success) { $VersionMatch.Groups[4].Value } else { "0" }
    $NumericVersion = "$($VersionMatch.Groups[1].Value).$($VersionMatch.Groups[2].Value).$($VersionMatch.Groups[3].Value).$Fourth"
    $Setup = Join-Path $ReleaseDir "MingyanAI-$Version-test-$BuildId-Setup.exe"
    Invoke-Checked -Executable $MakeNsis -CommandArgs @("/DAPP_VERSION=$Version", "/DAPP_VERSION_NUM=$NumericVersion", "/DBUILD_DIR=$AppDir", "/DUNINSTALL_LIST=$UninstallList", "/DOUTPUT_FILE=$Setup", "packaging/windows/installer.nsi")
  }
  foreach ($Artifact in @(Get-ChildItem -LiteralPath $ReleaseDir -File)) {
    $Hash = (Get-FileHash -LiteralPath $Artifact.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    "$Hash  $($Artifact.Name)" | Set-Content -LiteralPath ($Artifact.FullName + ".sha256") -Encoding ASCII
  }
  Rename-Item -LiteralPath $ReleaseDir -NewName "release"
  $ReleaseDir = Join-Path $BuildRoot "release"
  Write-Host "Windows test build ready: $ReleaseDir" -ForegroundColor Green
  Write-Host "This script does not commit, push, publish, or call paid models."
} finally {
  [Environment]::SetEnvironmentVariable("PYTHONUTF8", $SavedEncoding, "Process")
  Pop-Location
}
