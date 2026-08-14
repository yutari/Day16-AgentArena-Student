param(
    [string]$Brief = "",
    [string]$Out = "runs/real.json",
    [string]$Entry = "real-api",
    [string]$EnvFile = ".env",
    [switch]$NoFlaky
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $projectRoot

$envPath = if ([IO.Path]::IsPathRooted($EnvFile)) {
    $EnvFile
} else {
    Join-Path $projectRoot $EnvFile
}

if (-not (Test-Path -LiteralPath $envPath)) {
    throw "Không tìm thấy file cấu hình: $envPath"
}

foreach ($line in Get-Content -LiteralPath $envPath -Encoding UTF8) {
    $trimmed = $line.Trim()
    if (-not $trimmed -or $trimmed.StartsWith("#")) { continue }
    $equals = $trimmed.IndexOf("=")
    if ($equals -le 0) { continue }
    $name = $trimmed.Substring(0, $equals).Trim()
    $value = $trimmed.Substring($equals + 1).Trim()
    if (($value.StartsWith('"') -and $value.EndsWith('"')) -or
        ($value.StartsWith("'") -and $value.EndsWith("'"))) {
        $value = $value.Substring(1, $value.Length - 2)
    }
    [Environment]::SetEnvironmentVariable($name, $value, "Process")
}

$required = @("ARENA_BASE_URL", "ARENA_API_KEY", "ARENA_MODEL")
foreach ($name in $required) {
    $value = [Environment]::GetEnvironmentVariable($name, "Process")
    if (-not $value -or $value.StartsWith("YOUR_")) {
        throw "Hãy điền $name trong $envPath trước khi chạy."
    }
}

$python = Join-Path $projectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    $python = "python"
}

$arguments = @(
    "scripts\run_practice.py",
    "--model", "real",
    "--prompt-addendum",
    "--strict",
    "--entry", $Entry,
    "--out", $Out
)
if ($Brief) { $arguments += @("--brief", $Brief) }
if ($NoFlaky) { $arguments += "--no-flaky" }

$env:PYTHONUTF8 = "1"
Write-Host "Chạy Agent Arena bằng real API; kết quả: $Out"
& $python @arguments
exit $LASTEXITCODE
