#!/usr/bin/env bash
# Stellt ein mit scripts/backup.sh erstelltes Backup wieder her.
# Aufruf: scripts/restore.sh <Backupordner> [--yes]
# Ersetzt bestehende Datenbank- und Upload-Inhalte! Die API wird wÃ¤hrenddessen gestoppt.
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE=${COMPOSE:-docker compose}
SRC=${1:?Backupordner angeben}
[ -f "$SRC/db.dump" ] || { echo "db.dump fehlt in $SRC" >&2; exit 1; }
(cd "$SRC" && sha256sum -c SHA256SUMS)

if [ "${2:-}" != "--yes" ]; then
  read -r -p "Bestehende Daten werden Ã¼berschrieben. Fortfahren? [j/N] " answer
  [ "$answer" = "j" ] || exit 1
fi

set -a; . ./.env; set +a
$COMPOSE stop web api
$COMPOSE up -d db
$COMPOSE exec -T db pg_restore -U "${POSTGRES_USER:-beiratio}" -d "${POSTGRES_DB:-beiratio}" \
  --clean --if-exists --no-owner < "$SRC/db.dump"
$COMPOSE run --rm --no-deps -T --user 0 --entrypoint sh api -c \
  'rm -rf /data/uploads/* && tar -C /data -xf - && chown -R 1000:1000 /data/uploads' < "$SRC/uploads.tar"
if [ -f "$SRC/audit-checkpoints.tar" ]; then
  $COMPOSE run --rm --no-deps -T --user 0 --entrypoint sh api -c \
    'tar -C /data -xf - && chown -R 1000:1000 /data/audit-checkpoints' < "$SRC/audit-checkpoints.tar"
fi
$COMPOSE up -d
echo "Wiederherstellung abgeschlossen. Anmeldung und HistorienprÃ¼fung kontrollieren."
