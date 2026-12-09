param(
  [Parameter(Mandatory = $true)][string]$ExePath,
  [string]$ExpectedVersion = "",
  [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
if ($env:OS -ne "Windows_NT") { throw "Run this verification on Windows." }
$ExePath = (Resolve-Path -LiteralPath $ExePath).Path
$RunDir = Join-Path ([IO.Path]::GetTempPath()) ("Mingyan-Windows-QA-" + [guid]::NewGuid().ToString("N"))
[void](New-Item -ItemType Directory -Path $RunDir)
$DataDir = Join-Path $RunDir ([string][char]0x660E + [char]0x7430 + "-QA-Data")
$Listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$Listener.Start()
$Port = $Listener.LocalEndpoint.Port
$Listener.Stop()
$BaseUrl = "http://127.0.0.1:$Port"
$Saved = @{}
foreach ($Name in @("MINGYAN_DATA_DIR", "MINGYAN_NO_BROWSER", "MINGYAN_PORT")) {
  $Saved[$Name] = [Environment]::GetEnvironmentVariable($Name, "Process")
}
$OwnedProcess = $null
$Checks = [System.Collections.Generic.List[string]]::new()

function Assert-Equal {
  param($Actual, $Expected, [string]$Message)
  if ($Actual -cne $Expected) { throw $Message }
}

function Invoke-LocalApi {
  param([string]$Path, [string]$Method = "GET", $Payload = $null)
  if ($null -eq $Payload) {
    return Invoke-RestMethod -Uri ($BaseUrl + $Path) -Method $Method -TimeoutSec 10
  }
  $Body = [Text.Encoding]::UTF8.GetBytes(($Payload | ConvertTo-Json -Depth 20 -Compress))
  return Invoke-RestMethod -Uri ($BaseUrl + $Path) -Method $Method -Body $Body -ContentType "application/json; charset=utf-8" -TimeoutSec 10
}

function Start-OwnedApplication {
  param([string]$Suffix)
  $Process = Start-Process -FilePath $ExePath -PassThru -RedirectStandardOutput (Join-Path $RunDir "$Suffix.stdout.log") -RedirectStandardError (Join-Path $RunDir "$Suffix.stderr.log")
  $script:OwnedProcess = $Process
  $Deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $Deadline) {
    $Process.Refresh()
    if ($Process.HasExited) { throw "Application exited early ($($Process.ExitCode)); logs: $RunDir" }
    try {
      $Health = Invoke-LocalApi -Path "/api/health"
      if ($Health.status -eq "ok") { return $Health }
    } catch {
      Start-Sleep -Milliseconds 250
    }
  }
  throw "Application startup timed out; logs: $RunDir"
}

function Stop-OwnedApplication {
  if ($script:OwnedProcess) {
    $script:OwnedProcess.Refresh()
    if (-not $script:OwnedProcess.HasExited) {
      Stop-Process -Id $script:OwnedProcess.Id -Force -ErrorAction Stop
      [void]$script:OwnedProcess.WaitForExit(10000)
    }
    $script:OwnedProcess = $null
  }
}

try {
  $env:MINGYAN_DATA_DIR = $DataDir
  $env:MINGYAN_NO_BROWSER = "1"
  $env:MINGYAN_PORT = [string]$Port
  $Health = Start-OwnedApplication -Suffix "first-start"
  if ($ExpectedVersion) { Assert-Equal $Health.version $ExpectedVersion "Application version mismatch." }
  $HomeResponse = Invoke-WebRequest -UseBasicParsing -Uri "$BaseUrl/" -TimeoutSec 10
  Assert-Equal $HomeResponse.StatusCode 200 "The application homepage did not load."
  if ($HomeResponse.Content -notmatch '<div id="root">') { throw "The homepage is not the expected frontend bundle." }
  $Checks.Add("application and frontend startup")
  $Initial = Invoke-LocalApi -Path "/api/projects"
  if ($Initial) { throw "The temporary test database was not empty." }
  $Checks.Add("fresh isolated data directory with Unicode path")

  $Projects = @()
  foreach ($Index in @(1, 2)) {
    $Name = "Windows-QA-$Index"
    $Project = Invoke-LocalApi -Path "/api/projects" -Method "POST" -Payload @{ name = $Name; description = "Offline isolation verification" }
    $Text = "$Name original text " + [char]0x539F + [char]0x6587
    $Source = Invoke-LocalApi -Path "/api/projects/$($Project.id)/source" -Method "PUT" -Payload @{ title = $Name; content = $Text }
    Assert-Equal $Source.content $Text "Source Unicode text did not round-trip."
    $Analysis = Invoke-LocalApi -Path "/api/projects/$($Project.id)/analysis" -Method "POST"
    Assert-Equal $Analysis.projectId $Project.id "Local analysis crossed project boundaries."
    $Tasks = Invoke-LocalApi -Path "/api/projects/$($Project.id)/tasks"
    if ($Tasks) { throw "A fresh project unexpectedly contains generation tasks." }
    $Assets = Invoke-LocalApi -Path "/api/projects/$($Project.id)/assets"
    if ($Assets) { throw "A fresh project unexpectedly contains assets." }
    $Projects += @{ id = $Project.id; title = $Name; content = $Text }
  }
  $AllProjects = @(Invoke-LocalApi -Path "/api/projects")
  Assert-Equal $AllProjects.Count 2 "Project creation failed."
  foreach ($Project in $Projects) {
    $Source = Invoke-LocalApi -Path "/api/projects/$($Project.id)/source"
    Assert-Equal $Source.content $Project.content "Project sources were mixed."
  }
  $Checks.Add("two projects, Unicode source persistence, and local analysis")
  $Checks.Add("new projects have no inherited assets or generation tasks")
  Stop-OwnedApplication
  [void](Start-OwnedApplication -Suffix "restart")
  foreach ($Project in $Projects) {
    $Source = Invoke-LocalApi -Path "/api/projects/$($Project.id)/source"
    Assert-Equal $Source.content $Project.content "Project data did not survive restart."
  }
  $Checks.Add("restart persistence")
  $Sync = Invoke-LocalApi -Path "/api/sync/status"
  Assert-Equal $Sync.enabled $false "Synchronization must be disabled for offline tests."
  $Checks.Add("synchronization remains disabled")
  $Summary = [ordered]@{ status = "passed"; version = $Health.version; executable = $ExePath; dataDirectory = $DataDir; generatedTasks = 0; paidModelCalls = 0; checks = $Checks.ToArray(); testedAt = (Get-Date).ToString("o") }
  $Summary | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $RunDir "result.json") -Encoding UTF8
  Write-Host "Offline Windows verification passed. Results and logs: $RunDir" -ForegroundColor Green
} catch {
  [ordered]@{ status = "failed"; message = $_.Exception.Message; executable = $ExePath; dataDirectory = $DataDir; completedChecks = $Checks.ToArray() } | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $RunDir "result.json") -Encoding UTF8
  throw
} finally {
  try {
    Stop-OwnedApplication
  } finally {
    foreach ($Name in $Saved.Keys) {
      [Environment]::SetEnvironmentVariable($Name, $Saved[$Name], "Process")
    }
  }
}
