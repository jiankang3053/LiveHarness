param(
    [switch]$WithJavaGateway = $false,
    [int]$BackendPort = 8000,
    [int]$GatewayPort = 8088
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root

$PyExe = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $PyExe)) {
    throw "Virtual environment missing. Run: uv venv --python 3.12; uv pip install -e '.[dev]'"
}

$WebDist = Join-Path $Root "web\dist\index.html"
if (-not (Test-Path $WebDist)) {
    Write-Host "Building frontend bundle (web/dist)..."
    Push-Location (Join-Path $Root "web")
    pnpm build
    Pop-Location
}

$JavaProc = $null
if ($WithJavaGateway) {
    $GwClass = Join-Path $Root "gateway-java\out\io\liveharness\gateway\Main.class"
    if (-not (Test-Path $GwClass)) {
        powershell -ExecutionPolicy Bypass -File (Join-Path $Root "gateway-java\build.ps1")
    }
    Write-Host "Starting JDK 17 NIO Gateway Sidecar on http://127.0.0.1:$GatewayPort -> :$BackendPort..."
    $JavaProc = Start-Process -FilePath "java" -ArgumentList @(
        "-cp", (Join-Path $Root "gateway-java\out"),
        "io.liveharness.gateway.Main",
        "--port", "$GatewayPort",
        "--upstream", "http://127.0.0.1:$BackendPort"
    ) -PassThru -NoNewWindow
}

try {
    Write-Host "Starting LiveHarness Studio at http://127.0.0.1:$BackendPort ..."
    & $PyExe -m liveharness.cli serve --host 127.0.0.1 --port $BackendPort
} finally {
    if ($JavaProc -and -not $JavaProc.HasExited) {
        Stop-Process -Id $JavaProc.Id -Force -ErrorAction SilentlyContinue
    }
}
