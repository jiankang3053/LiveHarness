param(
    [switch]$RunTests = $true
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$OutDir = Join-Path $Root "out"
$SrcDir = Join-Path $Root "src"

if (Test-Path $OutDir) {
    Remove-Item -Recurse -Force $OutDir
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$JavaFiles = Get-ChildItem -Path $SrcDir -Recurse -Filter "*.java" | ForEach-Object { $_.FullName }
Write-Host "Compiling $($JavaFiles.Count) Java sources with javac --release 17..."
& javac --release 17 -encoding UTF-8 -d $OutDir @JavaFiles
if ($LASTEXITCODE -ne 0) {
    throw "javac failed with exit code $LASTEXITCODE"
}

if ($RunTests) {
    Write-Host "Running GatewaySelfTest..."
    & java -cp $OutDir io.liveharness.gateway.GatewaySelfTest
    if ($LASTEXITCODE -ne 0) {
        throw "GatewaySelfTest failed with exit code $LASTEXITCODE"
    }
}

Write-Host "JDK 17 NIO Gateway build complete -> $OutDir"
