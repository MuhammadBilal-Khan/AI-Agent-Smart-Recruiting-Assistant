$ErrorActionPreference = 'Stop'

param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('backup', 'restore')]
    [string]$Action,
    [Parameter(Mandatory = $true)]
    [string]$ConnectionUrl,
    [Parameter(Mandatory = $true)]
    [string]$File
)

$dump = Get-Command pg_dump -ErrorAction SilentlyContinue
$restore = Get-Command pg_restore -ErrorAction SilentlyContinue
$psql = Get-Command psql -ErrorAction SilentlyContinue

if (-not $dump -or -not $restore -or -not $psql) {
    throw 'PostgreSQL 17 pg_dump, pg_restore, and psql tools must be installed and on PATH.'
}

switch ($Action) {
    'backup' {
        & pg_dump --format=custom --no-owner --no-acl --dbname=$ConnectionUrl --file=$File
        if ($LASTEXITCODE -ne 0) { throw "PostgreSQL backup failed with exit code $LASTEXITCODE." }
        Write-Host "Backup written to $File"
    }
    'restore' {
        if (-not (Test-Path -LiteralPath $File)) {
            throw "Restore file not found: $File"
        }
        & pg_restore --clean --if-exists --no-owner --no-acl --dbname=$ConnectionUrl --exit-on-error $File
        if ($LASTEXITCODE -ne 0) { throw "PostgreSQL restore failed with exit code $LASTEXITCODE." }
        Write-Host "Restore completed from $File"
        Write-Host 'Run migrations, RLS checks, readiness checks, and a synthetic end-to-end smoke test.'
    }
}
