param([string]$EnvironmentFile = 'deployment/.env.local')

$ErrorActionPreference = 'Stop'
$drillId = [guid]::NewGuid().ToString('N')
Push-Location (Split-Path $PSScriptRoot -Parent)
try {
    docker compose --env-file $EnvironmentFile exec -T postgres sh -eu -c '
        target="survey_drill_$1"
        archive="/tmp/$target.dump"
        pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f "$archive"
        trap "rm -f $archive" EXIT
        createdb -U "$POSTGRES_USER" "$target"
        trap "dropdb -U \"$POSTGRES_USER\" $target; rm -f $archive" EXIT
        pg_restore --exit-on-error --no-owner -U "$POSTGRES_USER" -d "$target" "$archive"
        restored=$(psql -X -v ON_ERROR_STOP=1 -At -U "$POSTGRES_USER" -d "$target" -c "SELECT count(*) FROM django_migrations")
        test "$restored" -gt 0
        echo "Restore verified with $restored migration records."
    ' sh $drillId
    if ($LASTEXITCODE) { throw 'Isolated backup restore failed.' }
} finally {
    Pop-Location
}
