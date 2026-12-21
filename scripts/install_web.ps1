$ErrorActionPreference = 'Stop'
$web = Join-Path (Split-Path -Parent $PSScriptRoot) 'web'
$scratch = Join-Path $web '.install-temp'
New-Item -ItemType Directory -Force -Path $scratch | Out-Null
$env:TEMP = $scratch
$env:TMP = $scratch
Push-Location $web
try {
    pnpm install --frozen-lockfile --store-dir .pnpm-store --config.fetch-retries=1 --config.fetch-timeout=600000
    if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
} finally {
    Pop-Location
}
