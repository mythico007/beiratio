#!/usr/bin/env bash
# Konsistentes Backup: PostgreSQL-Dump, Uploads, AuditprÃ¼fpunkte.
# Aufruf im Projektordner: scripts/backup.sh [Zielordner]
# Mit COMPOSE="podman compose" fÃ¼r Podman. Archiv enthÃ¤lt vertrauliche Daten;
# .env/SECRET_KEY/AUDIT_SIGNING_KEY separat und verschlÃ¼sselt sichern.
set -euo pipefail
cd "$(dirname "$0")/.."
COMPOSE=${COMPOSE:-docker compose}
OUT=${1:-backups}
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
DEST="$OUT/beiratio-$STAMP"
mkdir -p "$DEST"
umask 077

set -a; . ./.env; set +a
$COMPOSE exec -T db pg_dump -U "${POSTGRES_USER:-beiratio}" -d "${POSTGRES_DB:-beiratio}" -Fc > "$DEST/db.dump"
$COMPOSE exec -T api tar -C /data -cf - uploads > "$DEST/uploads.tar"
$COMPOSE exec -T api tar -C /data -cf - audit-checkpoints > "$DEST/audit-checkpoints.tar"

# Dump auf Lesbarkeit prÃ¼fen, bevor das Backup als gÃ¼ltig gilt.
$COMPOSE exec -T db pg_restore --list < "$DEST/db.dump" > /dev/null
tar -tf "$DEST/uploads.tar" > /dev/null
(cd "$DEST" && sha256sum db.dump uploads.tar audit-checkpoints.tar > SHA256SUMS)
echo "Backup erstellt: $DEST"
