# NexaVault — Database Backup and Recovery

**Scripts & Workflows:**
- `backend/scripts/backup_postgres.sh`
- `backend/scripts/restore_postgres.sh`
- `.github/workflows/nightly-backup.yml` (runs daily at `02:00 UTC` + manual `workflow_dispatch`)

---

## 1. Backup Procedure

`backend/scripts/backup_postgres.sh` creates a compressed custom-format PostgreSQL dump:
- **Naming:** `nexavault_<ENVIRONMENT>_<YYYYMMDDTHHMMSSZ>.dump` + `.sha256` checksum file.
- **Verification:** Runs `pg_restore --list` immediately after `pg_dump` to confirm archive readability.
- **Retention:** Deletes backups older than `RETENTION_DAYS` (default `14` days).

```bash
DATABASE_URL="postgresql://..." BACKUP_DIR="/var/backups/nexavault" ENVIRONMENT="production" RETENTION_DAYS=14 \
  ./backend/scripts/backup_postgres.sh
```

---

## 2. Restore Procedure

`backend/scripts/restore_postgres.sh` verifies checksum + archive TOC, restores into `TARGET_DATABASE_URL`, and validates table counts + `alembic_version`:

```bash
TARGET_DATABASE_URL="postgresql://..." ./backend/scripts/restore_postgres.sh /path/to/nexavault_production_20261220T020000Z.dump
```

---

## 3. Verified Isolated Restore Test Evidence (2026-12-20)

Executed against local PostgreSQL 18 (`nexavault_db` → temporary `nexavault_restore_verify_tmp`):
- **Dump Created:** `839,933 bytes`, `414` TOC entries (`pg_dump -F c -Z 9`).
- **Restore Exit Code:** `0` (`pg_restore --no-owner --no-privileges`).
- **Verified Row Counts in Restored DB:** `users=5489`, `workspaces=1710`, `groups=1241`, `projects=1058`, `result_entries=1802`.
- **Verified Schema Revision:** `alembic_version = p6q7r8s9t0u1`.
- **Referential Integrity Check:** `orphan_results = 0` (`result_entries` joined to `users`).
- **Cleanup:** Dropped `nexavault_restore_verify_tmp` and removed temporary `.dump` file; source `nexavault_db` untouched.

## 4. Known Limitations
- Local/container backups require off-host storage (S3/R2 or managed Neon/Render snapshots) for disaster recovery if the host disk fails.
