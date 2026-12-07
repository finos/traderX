---
title: Demo disk recovery and retention
---

# Demo disk recovery and retention

The December 2026 advanced-demo outage was caused by a full root filesystem. NGINX returned HTTP 200 but truncated large frontend assets at approximately 65 KB. Host logs confirmed `No space left on device`. A health endpoint alone did not detect this failure.

## Recovery evidence

- Initially: 20 KB available on a 21.4 GB filesystem; 19 running containers, 110 volumes.
- Archived journal vacuum plus protected removal of 60 old TraderX images recovered about 6 GB without stopping containers.
- Applying log rotation and removing duplicate collector console exports increased free space to about 8.8 GB.
- All 110 volumes remained present. PostgreSQL retained `traderx-009-order-management-matcher-ghcr_postgres_state_009_data`, with a private SQL backup created before migration.
- Browser verification showed the trading page, stored trades and positions, and “Message Bus Connected”; no browser console errors were captured.

## Retention policy

| Data | Policy |
|---|---|
| Container console logs | JSON logging, 10 MB per file, three files per service |
| Prometheus blocks | Three days or 1 GB, whichever is reached first; additional WAL/head space is needed |
| Loki | 24-hour retention, compactor deletion enabled, two-hour deletion delay |
| Tempo | Existing 24-hour trace retention |
| Collector | Export to telemetry backends without duplicate console payloads |
| System journal | 256 MB, seven days, 2 GB filesystem reserve |
| NGINX logs | Packaged rotation retained, daily, seven archives, 20 MB rotation trigger |
| TraderX images | Remove only unreferenced identifiable TraderX images older than seven days; protect running/container images and the two latest successful deployment records |
| Database and other volumes | Never automatically delete, prune or truncate |

Time-based telemetry retention is asynchronous, not a hard filesystem quota. Database growth and the deliberately preserved detached volumes still require capacity planning. Investigate at 75% utilization; treat 85% as critical. Add capacity if protected data and rollback images leave insufficient headroom.

## Operator workflow

Use **Redeploy Live Demo** with `disk_maintenance`:

- `diagnose`: bounded disk usage, NGINX error categories and log settings; no changes.
- `recover`: supported journal vacuum and protected image cleanup; no container or volume deletion.
- `configure`: state-009 live migration. Validate telemetry configs with running images, create a private PostgreSQL backup, pin all existing images and volumes, recreate services with retention limits, and install the daily host maintenance timer.

The migration writes its runtime override and rollback configuration under `~/traderx/.traderx-deploy/storage-policy/`. It does not modify generated source files. SQL backups and resolved Compose files remain private on the host and must not be uploaded as diagnostic artifacts. The canonical `pipeline/runtime_storage.py` policy is applied to newly generated Compose snapshots and verified deployments.

The daily `traderx-disk-maintenance.timer` runs protected cleanup. It never invokes container/system/volume prune. Post-deployment cleanup uses the same policy. The generated `cleanup.sh` no longer stops the stack; use `stop-env.sh` when shutdown is intended.

Verified deployments require at least 5 GiB free plus a conservative 2 GiB allowance per missing image, and at least 5% free inodes, before scanning/pulling. This allowance is a conservative estimate rather than an exact layer-size prediction. Recheck reserve after image pulls and before database backup. A refusal requires targeted cleanup or capacity expansion; do not bypass it with volume deletion.

**Demo Storage and Assets** runs hourly from GitHub Actions, checking host disk/inodes and downloading public JS/CSS assets in full. Warning/critical utilization fails the run; delivery of notifications follows repository/user GitHub Actions notification settings. Scheduled workflows activate after the source branch is merged into the default branch.

## Verification

Run `scripts/test-runtime-storage.py`, `scripts/test-disk-maintenance.py`, generated CI asset tests and repository quality gates. Generate state 009 in an isolated `TRADERX_GENERATED_ROOT`; storage transforms run only at the final generation depth. Verify the public frontend, database health, volume inventory, log options and maintenance timer after live changes.
