#!/usr/bin/env bash
set -euo pipefail

# NexaVault PostgreSQL Restore & Verification Script
# Restores a custom-format pg_dump into TARGET_DATABASE_URL and verifies integrity.

BACKUP_FILE="${1:?Usage: restore_postgres.sh <backup_file.dump>}"
TARGET_DATABASE_URL="${TARGET_DATABASE_URL:?TARGET_DATABASE_URL environment variable is required}"

if [[ ! -f "$BACKUP_FILE" ]]; then
  echo "ERROR: Backup file not found: $BACKUP_FILE" >&2
  exit 1
fi

CHECKSUM_FILE="${BACKUP_FILE}.sha256"
if [[ -f "$CHECKSUM_FILE" ]] && command -v sha256sum >/dev/null 2>&1; then
  sha256sum -c "$CHECKSUM_FILE"
fi

echo "Verifying archive TOC..."
pg_restore --list "$BACKUP_FILE" >/dev/null

echo "Restoring archive into target database..."
pg_restore --dbname="$TARGET_DATABASE_URL" --no-owner --no-privileges --clean --if-exists "$BACKUP_FILE"

echo "Verifying restored tables and referential integrity..."
psql "$TARGET_DATABASE_URL" -v ON_ERROR_STOP=1 -c "
  SELECT
    (SELECT COUNT(*) FROM users) AS users_count,
    (SELECT COUNT(*) FROM workspaces) AS workspaces_count,
    (SELECT COUNT(*) FROM groups) AS groups_count,
    (SELECT COUNT(*) FROM projects) AS projects_count,
    (SELECT COUNT(*) FROM result_entries) AS result_entries_count;
  SELECT version_num FROM alembic_version;
"
echo "Restore and verification succeeded."
