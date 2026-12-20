#!/usr/bin/env bash
set -euo pipefail

# NexaVault PostgreSQL Scheduled Backup Script
# Creates a compressed custom-format pg_dump, verifies integrity, writes SHA-256,
# and prunes backups older than RETENTION_DAYS.

BACKUP_DIR="${BACKUP_DIR:-/var/backups/nexavault}"
ENV_NAME="${ENVIRONMENT:-production}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
DATABASE_URL="${DATABASE_URL:?DATABASE_URL environment variable is required}"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="${BACKUP_DIR}/nexavault_${ENV_NAME}_${TIMESTAMP}.dump"
CHECKSUM_FILE="${BACKUP_FILE}.sha256"

log_json() {
  local level="$1"
  local msg="$2"
  printf '{"timestamp":"%s","level":"%s","logger":"nexavault.backup","message":"%s"}\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$level" "$msg"
}

mkdir -p "$BACKUP_DIR"

log_json "INFO" "Starting PostgreSQL backup to ${BACKUP_FILE}"
if ! pg_dump --dbname="$DATABASE_URL" --format=custom --compress=9 --no-owner --no-privileges --file="$BACKUP_FILE"; then
  log_json "ERROR" "pg_dump failed for environment ${ENV_NAME}"
  exit 1
fi

if ! pg_restore --list "$BACKUP_FILE" >/dev/null 2>&1; then
  log_json "ERROR" "Backup integrity verification (pg_restore --list) failed for ${BACKUP_FILE}"
  exit 1
fi

if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$BACKUP_FILE" > "$CHECKSUM_FILE"
elif command -v shasum >/dev/null 2>&1; then
  shasum -a 256 "$BACKUP_FILE" > "$CHECKSUM_FILE"
fi

# Enforce retention policy
find "$BACKUP_DIR" -type f -name "nexavault_${ENV_NAME}_*.dump*" -mtime +"$RETENTION_DAYS" -delete

log_json "INFO" "Backup completed and verified: ${BACKUP_FILE}"
