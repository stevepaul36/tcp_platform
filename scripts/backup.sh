#!/bin/bash
# TCP Platform - Backup Script
# Usage: ./scripts/backup.sh [--restore FILENAME]

set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-./backups}"
TIMESTAMP=$(date +%Y%m%d_%H%M%S)
RETENTION_DAYS="${RETENTION_DAYS:-30}"

mkdir -p "$BACKUP_DIR"

backup_database() {
    echo "📦 Backing up database..."
    if command -v docker &> /dev/null && docker ps -q --filter name=tcp_db &> /dev/null; then
        docker exec tcp_db pg_dump -U tcp_user -Fc tcp_platform > "${BACKUP_DIR}/db_${TIMESTAMP}.dump"
    elif command -v pg_dump &> /dev/null; then
        pg_dump -Fc "$DATABASE_URL" > "${BACKUP_DIR}/db_${TIMESTAMP}.dump"
    else
        echo "⚠️  Neither Docker nor pg_dump available. Skipping DB backup."
        return
    fi
    echo "✅ Database backup: db_${TIMESTAMP}.dump"
}

backup_uploads() {
    echo "📦 Backing up uploads..."
    if [ -d "./uploads" ]; then
        tar -czf "${BACKUP_DIR}/uploads_${TIMESTAMP}.tar.gz" ./uploads/
        echo "✅ Uploads backup: uploads_${TIMESTAMP}.tar.gz"
    fi
}

backup_config() {
    echo "📦 Backing up configuration..."
    cp .env "${BACKUP_DIR}/env_${TIMESTAMP}.bak" 2>/dev/null || true
    cp docker-compose.yml "${BACKUP_DIR}/docker-compose_${TIMESTAMP}.bak" 2>/dev/null || true
    echo "✅ Config backup complete"
}

cleanup_old() {
    echo "🧹 Cleaning backups older than ${RETENTION_DAYS} days..."
    find "$BACKUP_DIR" -name "*.dump" -mtime +"$RETENTION_DAYS" -delete
    find "$BACKUP_DIR" -name "*.tar.gz" -mtime +"$RETENTION_DAYS" -delete
    find "$BACKUP_DIR" -name "*.bak" -mtime +"$RETENTION_DAYS" -delete
    echo "✅ Cleanup complete"
}

restore_database() {
    local FILE="$1"
    echo "⚠️  Restoring database from ${FILE}..."
    if command -v docker &> /dev/null; then
        docker exec -i tcp_db pg_restore -U tcp_user -d tcp_platform --clean --if-exists < "$FILE"
    else
        pg_restore -d "$DATABASE_URL" --clean --if-exists "$FILE"
    fi
    echo "✅ Database restored from ${FILE}"
}

# Main
if [ "${1:-}" = "--restore" ] && [ -n "${2:-}" ]; then
    restore_database "$2"
else
    echo "═══════════════════════════════════"
    echo "  TCP Platform Backup - ${TIMESTAMP}"
    echo "═══════════════════════════════════"
    backup_database
    backup_uploads
    backup_config
    cleanup_old
    echo ""
    echo "🎉 Full backup complete!"
    echo "   Location: ${BACKUP_DIR}/"
    ls -lh "${BACKUP_DIR}"/*${TIMESTAMP}* 2>/dev/null || true
fi
