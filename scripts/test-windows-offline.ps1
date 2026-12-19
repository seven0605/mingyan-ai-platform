param(
  [Parameter(Mandatory = $true)][string]$ExePath,
  [string]$ExpectedVersion = "",
  [int]$TimeoutSeconds = 60
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
if ($env:OS -ne "Windows_NT") { throw "Run this verification on Windows." }
$ExePath = (Resolve-Path -LiteralPath $ExePath).Path
$VerifyId = [guid]::NewGuid().ToString("N")
$TempRoot = [IO.Path]::GetTempPath()
$RunDir = Join-Path $TempRoot ("Mingyan-Windows-QA-" + $VerifyId)
[void](New-Item -ItemType Directory -Path $RunDir)
$DataDir = Join-Path $RunDir ([string][char]0x660E + [char]0x7430 + "-QA-Data")
$Listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$Listener.Start()
$Port = $Listener.LocalEndpoint.Port
$Listener.Stop()
$BaseUrl = "http://127.0.0.1:$Port"
$Saved = @{}
foreach ($Name in @("MINGYAN_DATA_DIR", "MINGYAN_NO_BROWSER", "MINGYAN_PORT", "MINGYAN_VERIFY_ID", "TMPDIR")) {
  $Saved[$Name] = [Environment]::GetEnvironmentVariable($Name, "Process")
}
Add-Type -AssemblyName System.Net.Http
$Handler = [System.Net.Http.HttpClientHandler]::new()
$Handler.UseProxy = $false
$Handler.AllowAutoRedirect = $false
$Http = [System.Net.Http.HttpClient]::new($Handler)
$Http.Timeout = [TimeSpan]::FromSeconds(10)
$OwnedProcess = $null
$Checks = [System.Collections.Generic.List[string]]::new()

function Assert-Equal {
  param($Actual, $Expected, [string]$Message)
  if ($Actual -cne $Expected) { throw $Message }
}

function Invoke-LocalResponse {
  param([Uri]$Uri, [string]$Method = "GET", $Payload = $null, [string]$Accept = "application/json", [string]$ETag = "")
  if ($Uri.Scheme -ne "http" -or $Uri.Host -ne "127.0.0.1" -or $Uri.UserInfo) {
    throw "Verification only supports direct IPv4 loopback requests."
  }
  $Request = [System.Net.Http.HttpRequestMessage]::new([System.Net.Http.HttpMethod]::new($Method), $Uri)
  $Response = $null
  try {
    $Request.Headers.Accept.ParseAdd($Accept)
    if ($ETag) { $Request.Headers.IfNoneMatch.ParseAdd($ETag) }
    if ($null -ne $Payload) {
      $Request.Content = [System.Net.Http.StringContent]::new(($Payload | ConvertTo-Json -Depth 20 -Compress), [Text.Encoding]::UTF8, "application/json")
    }
    $Response = $Http.SendAsync($Request).GetAwaiter().GetResult()
    $Content = $Response.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()
    $Headers = @{}
    foreach ($Entry in $Response.Headers) { $Headers[$Entry.Key] = $Entry.Value -join ", " }
    return @{ StatusCode = [int]$Response.StatusCode; Text = [Text.Encoding]::UTF8.GetString($Content); Headers = $Headers }
  } finally {
    if ($null -ne $Response) { $Response.Dispose() }
    $Request.Dispose()
  }
}

function Invoke-LocalApi {
  param([string]$Path, [string]$Method = "GET", $Payload = $null)
  $Reply = Invoke-LocalResponse -Uri ($BaseUrl + $Path) -Method $Method -Payload $Payload
  if ($Reply.StatusCode -ne 200 -and $Reply.StatusCode -ne 201) { throw "Unexpected status $($Reply.StatusCode) for $Path." }
  $Value = ConvertFrom-Json -InputObject $Reply.Text
  return $Value
}

function Read-OwnedHealth {
  $Reply = Invoke-LocalResponse -Uri "$BaseUrl/api/health"
  Assert-Equal $Reply.StatusCode 200 "Startup returned an unexpected HTTP status."
  Assert-Equal ($Reply.Headers["X-Mingyan-Pid"]) ([string]$script:OwnedProcess.Id) "A different process owns this port."
  Assert-Equal ($Reply.Headers["X-Mingyan-Verify"]) $VerifyId "This is not the isolated verification service."
  Assert-Equal ($Reply.Headers["X-Mingyan-Blocked"]) "0" "Unexpected model request during verification."
  $Marker = Join-Path $DataDir ".desktop-$Port.id"
  Assert-Equal ($Reply.Headers["X-Mingyan-Instance"]) ([IO.File]::ReadAllText($Marker)) "Wrong profile for this port."
  return (ConvertFrom-Json -InputObject $Reply.Text)
}

function Start-OwnedApplication {
  param([string]$Suffix)
  $Process = Start-Process -FilePath $ExePath -WorkingDirectory $RunDir -PassThru -RedirectStandardOutput (Join-Path $RunDir "$Suffix.stdout.log") -RedirectStandardError (Join-Path $RunDir "$Suffix.stderr.log")
  $script:OwnedProcess = $Process
  $Deadline = (Get-Date).AddSeconds($TimeoutSeconds)
  while ((Get-Date) -lt $Deadline) {
    $Process.Refresh()
    if ($Process.HasExited) { throw "Application exited early ($($Process.ExitCode)); logs: $RunDir" }
    try {
      $Health = Read-OwnedHealth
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
      if (-not $script:OwnedProcess.WaitForExit(10000)) { throw "The verification process did not exit." }
    }
    $script:OwnedProcess = $null
  }
}

try {
  $env:TMPDIR = $TempRoot
  $env:MINGYAN_VERIFY_ID = $VerifyId
  $env:MINGYAN_DATA_DIR = $DataDir
  $env:MINGYAN_NO_BROWSER = "1"
  $env:MINGYAN_PORT = [string]$Port
  $Health = Start-OwnedApplication -Suffix "first-start"
  if ($ExpectedVersion) { Assert-Equal $Health.version $ExpectedVersion "Application version mismatch." }
  $HomeResponse = Invoke-LocalResponse -Uri "$BaseUrl/" -Accept "text/html"
  Assert-Equal $HomeResponse.StatusCode 200 "The application homepage did not load."
  if ($HomeResponse.Text -notmatch '<div id="root">') { throw "The homepage is not the expected frontend bundle." }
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
    $ReviewPath = "/api/projects/$($Project.id)/director"
    $Review = Invoke-LocalApi -Path $ReviewPath
    Assert-Equal $Review.current 0 "A new project inherited director progress."
    $Confirmation = @{
      step = 0
      revision = $Review.revision
      action = "confirm"
      version = $Review.steps[0].version
      note = $Name
    }
    $Review = Invoke-LocalApi -Path $ReviewPath -Method "POST" -Payload $Confirmation
    Assert-Equal $Review.current 1 "Director review checkpoint was not saved."
    $Conflict = Invoke-LocalResponse -Uri ($BaseUrl + $ReviewPath) -Method "POST" -Payload $Confirmation
    Assert-Equal $Conflict.StatusCode 409 "Stale director review overwrote the new one."
    Assert-Equal $Review.localVoice $false "Windows must not advertise macOS system speech."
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
  $Checks.Add("stale director edits refused and no macOS speech on Windows")
  [void](Read-OwnedHealth)
  Stop-OwnedApplication
  $Restarted = Start-OwnedApplication -Suffix "restart"
  Assert-Equal $Restarted.version $Health.version "Application version changed across restart."
  foreach ($Project in $Projects) {
    $Source = Invoke-LocalApi -Path "/api/projects/$($Project.id)/source"
    Assert-Equal $Source.content $Project.content "Project data did not survive restart."
  }
  foreach ($Project in $Projects) {
    $Review = Invoke-LocalApi -Path "/api/projects/$($Project.id)/director"
    Assert-Equal $Review.current 1 "Director progress lost after restart."
    Assert-Equal $Review.steps[0].note $Project.title "Director notes crossed project boundaries."
  }
  $Checks.Add("restart persistence of sources, director checkpoints and notes")
  $Sync = Invoke-LocalApi -Path "/api/sync/status"
  Assert-Equal $Sync.enabled $false "A fresh installation inherited sync settings."
  if ($Sync.PSObject.Properties.Name -contains "apiKey" -or $Sync.PSObject.Properties.Name -contains "baseUrl") {
    throw "Sync status exposed model configuration."
  }
  foreach ($Path in @("/api/operator/session", "/api/settings/video-model", "/api/settings/text-model", "/api/settings/image-model")) {
    $Forbidden = Invoke-LocalResponse -Uri ($BaseUrl + $Path)
    Assert-Equal $Forbidden.StatusCode 403 "Expected owner-only access at $Path."
    Assert-Equal ($Forbidden.Headers["Cache-Control"]) "no-store" "Private response may be cached."
  }
  $Checks.Add("user build exposes sync status and denies private model configuration")
  $Ports = @($Port)
  foreach ($Edition in @("studio", "classic")) {
    $Canvas = Invoke-LocalApi -Path "/api/creative-canvas/$Edition"
    $CanvasUri = [Uri]$Canvas.url
    if ($CanvasUri.Host -ne "127.0.0.1" -or $CanvasUri.Scheme -ne "http" -or $CanvasUri.AbsolutePath -ne "/canvas") {
      throw "Unexpected canvas address."
    }
    if ($Ports -contains $CanvasUri.Port) { throw "Canvas ports must be isolated." }
    $Ports += $CanvasUri.Port
    $Editor = Invoke-LocalResponse -Uri $CanvasUri -Accept "text/html"
    Assert-Equal $Editor.StatusCode 200 "Canvas did not load."
    if (-not ($Editor.Headers["ETag"])) { throw "Canvas ETag missing." }
    $Cached = Invoke-LocalResponse -Uri $CanvasUri -Accept "text/html" -ETag ($Editor.Headers["ETag"])
    Assert-Equal $Cached.StatusCode 304 "Canvas cache validation failed."
    Assert-Equal $Cached.Text "" "Unexpected response body for a cached page."
    if ($Editor.Headers["Content-Security-Policy"] -notmatch "connect-src 'self'") { throw "Canvas network policy missing." }
  }
  $Checks.Add("both canvas editions served locally with restricted connections")
  $Checks.Add("both canvas editions validate unchanged resources via HTTP 304")
  [void](Read-OwnedHealth)
  foreach ($Project in $Projects) {
    if (Invoke-LocalApi -Path "/api/projects/$($Project.id)/tasks") { throw "Unexpected generation after restart." }
  }
  Stop-OwnedApplication
  $Summary = [ordered]@{ status = "passed"; version = $Health.version; executable = $ExePath; dataDirectory = $DataDir; generatedTasks = 0; modelTransport = "blocked"; attemptedModelRequests = 0; checks = $Checks.ToArray(); testedAt = (Get-Date).ToString("o") }
  $Summary | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $RunDir "result.json") -Encoding UTF8
  Write-Host "Offline Windows verification passed. Results and logs: $RunDir" -ForegroundColor Green
} catch {
  [ordered]@{ status = "failed"; message = $_.Exception.Message; executable = $ExePath; dataDirectory = $DataDir; completedChecks = $Checks.ToArray() } | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath (Join-Path $RunDir "result.json") -Encoding UTF8
  throw
} finally {
  try {
    Stop-OwnedApplication
  } finally {
    $Http.Dispose()
    foreach ($Name in $Saved.Keys) {
      [Environment]::SetEnvironmentVariable($Name, $Saved[$Name], "Process")
    }
  }
}
