$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
  throw "请先双击 安装依赖-Windows.cmd"
}

if (-not (Test-Path (Join-Path $ProjectDir "dist\index.html"))) {
  throw "网页文件尚未生成，请重新双击 安装依赖-Windows.cmd"
}

Push-Location $ProjectDir
try {
  & $VenvPython -m server.windows_launcher
  if ($LASTEXITCODE -ne 0) { throw "明琰AI平台启动失败，请检查上方提示。" }
} finally {
  Pop-Location
}
