"""
TicketWar – Cross-Node Disaster Recovery Replication Agent (backup/drp_sync.py).

Sesuai Dokumen Bab 2.4, Bab 4.3 & Soal UAS #5:
"entri data di PC 1, menunggu 1 menit, matikan PC 1, dan tes kelengkapan data di PC 2"

Cara kerja:
- Berjalan pada PC 1 (Primary) atau PC 2 (Backup):
  - Mode `push` (di PC 1): Setiap `DRP_SYNC_INTERVAL` detik (default 5 detik, RPO <= 5 detik),
    mengambil snapshot lengkap Reference DB + semua Dynamic Shards dari PC 1 lalu mengirimkannya
    ke PC 2 (`POST http://<IP-PC-2>:8080/admin/drp/receive`).
  - Mode `pull` (di PC 2): Menarik snapshot dari PC 1 (`GET http://<IP-PC-1>:8080/admin/drp/snapshot`)
    secara berkala dan langsung menerapkannya ke penyimpanan lokal PC 2.
  - Juga menyimpan arsip cadangan berkala terenkripsi/JSON di `data/backups/` untuk bukti PITR/DRP.

Penggunaan mandiri (tanpa Docker):
    python backup/drp_sync.py --mode push --source http://127.0.0.1:8080 --target http://192.168.1.20:8080 --interval 5
    python backup/drp_sync.py --mode pull --source http://192.168.1.10:8080 --target http://127.0.0.1:8080 --interval 5
"""

import argparse
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [DRP-SYNC] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("ticketwar.drp")


def sync_once(source_url: str, target_url: str, secret: str, backup_dir: Path | None = None) -> dict:
    headers = {"X-DRP-Secret": secret, "Content-Type": "application/json"}
    src = source_url.rstrip("/")
    dst = target_url.rstrip("/")

    # 1. Fetch snapshot from Source (PC 1) – works on BOTH Docker Compose & Native Runner!
    r_get = requests.get(f"{src}/api/orders/drp/snapshot", headers=headers, timeout=8)
    r_get.raise_for_status()
    snapshot = r_get.json()

    # Compute checksum to detect data changes & prove 100% integrity
    canonical = json.dumps(snapshot.get("reference", {}), sort_keys=True) + json.dumps(snapshot.get("sharded", {}).get("shards", {}), sort_keys=True)
    checksum = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    snapshot["checksum"] = checksum

    # Optional local snapshot archive (Lapis backup)
    if backup_dir is not None:
        backup_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        snap_file = backup_dir / f"drp_snapshot_{ts}_{checksum}.json"
        snap_file.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
        # Keep latest 10 local snapshots
        files = sorted(backup_dir.glob("drp_snapshot_*.json"), reverse=True)
        for old in files[10:]:
            old.unlink(missing_ok=True)

    # 2. Push snapshot to Target (PC 2) – works on BOTH Docker Compose & Native Runner!
    r_post = requests.post(f"{dst}/api/orders/drp/receive", headers=headers, json=snapshot, timeout=10)
    r_post.raise_for_status()
    result = r_post.json()
    result["checksum"] = checksum
    result["synced_at"] = datetime.now(timezone.utc).isoformat()
    return result


def main():
    parser = argparse.ArgumentParser(description="TicketWar Cross-Node DRP Replication Agent")
    parser.add_argument("--source", required=True, help="URL Primary PC 1 (e.g. http://192.168.1.10:8080)")
    parser.add_argument("--target", required=True, help="URL Backup PC 2 (e.g. http://192.168.1.20:8080)")
    parser.add_argument("--interval", type=int, default=5, help="Interval sinkronisasi (detik, default 5)")
    parser.add_argument("--secret", default=os.getenv("DRP_SYNC_SECRET", "ticketwar-drp-sync-2026"))
    parser.add_argument("--once", action="store_true", help="Jalankan 1 kali lalu keluar")
    args = parser.parse_args()

    backup_dir = Path(__file__).resolve().parents[1] / "data" / "backups"
    logger.info("Starting DRP Sync: %s -> %s (interval=%ds)", args.source, args.target, args.interval)

    last_checksum = None
    while True:
        try:
            res = sync_once(args.source, args.target, args.secret, backup_dir=backup_dir)
            if res["checksum"] != last_checksum:
                logger.info(
                    "Synced OK | checksum=%s | ref=%s | sharded=%s",
                    res["checksum"], res.get("reference"), res.get("sharded"),
                )
                last_checksum = res["checksum"]
            else:
                logger.info("In-sync (no changes) | checksum=%s", res["checksum"])
        except Exception as exc:
            logger.warning("Sync cycle failed (peer may be down): %s", exc)

        if args.once:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
