#!/bin/sh
# ==============================================================================
# backup.sh – Pencadangan Berlapis & Enkripsi AES-256-CBC
# Sesuai Dokumen Bab 2.6 & Lampiran A.3
# ==============================================================================
set -e

TS=$(date +%Y%m%d_%H%M%S)
BACKUP_DIR="${BACKUP_DIR:-/backups}"
PG_HOST="${DB_COORDINATOR_HOST:-pg-coordinator}"
PG_USER="${POSTGRES_USER:-ticketwar}"
PG_DB="${POSTGRES_DB:-ticketwar_db}"
BACKUP_KEY_FILE="${BACKUP_KEY_FILE:-/run/secrets/backup_key}"

mkdir -p "$BACKUP_DIR"

# 1. Dump Logis SQL (Lapis 2 – Tiap 6 Jam)
echo "[DRP] Creating logical SQL dump: ticketwar_${TS}.dump"
pg_dump -h "$PG_HOST" -U "$PG_USER" -Fc "$PG_DB" > "${BACKUP_DIR}/ticketwar_${TS}.dump"

# 2. Enkripsi AES-256-CBC sebelum sinkronisasi off-site (Lapis 4)
if [ -f "$BACKUP_KEY_FILE" ]; then
    openssl enc -aes-256-cbc -pbkdf2 -salt \
        -in "${BACKUP_DIR}/ticketwar_${TS}.dump" \
        -out "${BACKUP_DIR}/ticketwar_${TS}.dump.enc" \
        -pass "file:${BACKUP_KEY_FILE}"
else
    openssl enc -aes-256-cbc -pbkdf2 -salt \
        -in "${BACKUP_DIR}/ticketwar_${TS}.dump" \
        -out "${BACKUP_DIR}/ticketwar_${TS}.dump.enc" \
        -pass "pass:${DRP_SYNC_SECRET:-ticketwar-drp-sync-2026}"
fi

# 3. Retensi arsip lokal 7 hari
find "$BACKUP_DIR" -type f -mtime +7 -delete
echo "[DRP] Backup & AES-256 encryption complete: ticketwar_${TS}.dump.enc"
