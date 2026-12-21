$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$secretFile = Join-Path $repoRoot '.db-secrets.env'
$composeFile = Join-Path $repoRoot 'compose.rls-test.yaml'

if (-not (Test-Path -LiteralPath $secretFile)) {
    throw 'Create .db-secrets.env from .db-secrets.env.example and set four unique URL-safe passwords first.'
}

$secrets = @{}
foreach ($line in Get-Content -LiteralPath $secretFile) {
    if ($line -match '^\s*([A-Z0-9_]+)=(.*)$') { $secrets[$Matches[1]] = $Matches[2] }
}
foreach ($name in @('POSTGRES_PASSWORD', 'POSTGRES_APP_PASSWORD', 'POSTGRES_RETENTION_PASSWORD', 'POSTGRES_PROVISIONING_PASSWORD')) {
    if (-not $secrets[$name] -or $secrets[$name] -match '^replace-with-') { throw "Set a real value for $name in .db-secrets.env." }
}

$env:RLS_TEST_MIGRATION_DATABASE_URL = "postgresql+psycopg://recruitrag:$($secrets.POSTGRES_PASSWORD)@127.0.0.1:55432/recruitrag_test"
$env:RLS_TEST_APP_DATABASE_URL = "postgresql+psycopg://recruitrag_app:$($secrets.POSTGRES_APP_PASSWORD)@127.0.0.1:55432/recruitrag_test"
$env:RLS_TEST_PROVISIONING_DATABASE_URL = "postgresql+psycopg://recruitrag_provisioner:$($secrets.POSTGRES_PROVISIONING_PASSWORD)@127.0.0.1:55432/recruitrag_test"
$env:UV_CACHE_DIR = Join-Path $env:TEMP 'recruitrag-uv-cache'

Push-Location $repoRoot
try {
    docker compose --env-file .db-secrets.env -f $composeFile up --detach --wait
    uv run --extra postgres python scripts/check_postgres_rls.py
}
finally {
    docker compose --env-file .db-secrets.env -f $composeFile down --remove-orphans
    Pop-Location
}
