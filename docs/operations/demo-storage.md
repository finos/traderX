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

## Default retention policy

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

## State 004 and 009 capacity checks

In **Redeploy Live Demo**, select `demo.traderx.finos.org` for 004 or `demo-advanced.traderx.finos.org` for 009. Use the same snapshot SHA for each step.

1. Set `capacity_only` to verify the snapshot and estimate peak usage. The runner downloads the pinned linux/amd64 image layers and verifies their digests and sizes. The host reads its Docker cache and available space. This preview does not pull images on the host, check out a snapshot there or change running services.
2. Run again with only `preflight_only` selected to stage the verified images and run the normal scans. The image cache persists. Scanner databases and scratch files are temporary.
3. After a successful preflight, run with both options off to deploy. The workflow repeats authorization, capacity checks and scans. It verifies every local image and starts Compose with `--pull never` to prevent a second parallel download.

**State 004 recreates its H2 demo data on deployment.** The schema script drops and rebuilds the demo tables. Neither preview mode replaces running services. Normal deployments also run the existing protected retention job after success.

The measured path requires Docker's [classic overlay2 storage driver](https://docs.docker.com/engine/storage/containerd/). The containerd image store also retains compressed layers and requires different accounting. Missing measurements, unsupported formats or a different snapshot or image set block deployment.

The host counts each missing unpacked layer once per parent chain. The scanner runs first, then services in descending download size. At each step the estimate includes all expanded layers to date, a filesystem block per entry and the active image's compressed download. The maximum across steps must fit alongside **5 GiB reserved free space**, a write allowance of **384 MiB for 004 or 654 MiB for 009**, and a **5% free inode floor**. Available storage and cached layers are checked again before each service pull. Only a matching immutable digest with the same ordered layers avoids a download. Every image still receives a fresh scan.

Allow another 6 GiB for the scanner databases and temporary files. If disk space is insufficient, the workflow can use a private directory on the existing `/dev/shm` tmpfs when at least 6 GiB is free there and at least 10 GiB of RAM is available. Scanner containers on that path have a 6 GiB memory limit. No mount, swap or filesystem settings change. If neither location fits, stop and review the capacity log. Do not remove volumes or bypass the reserve.

By default, state 009 also reserves the apparent size of the PostgreSQL 16 volume plus 512 MiB for a backup. The workflow checks the existing database mount against the expected GHCR volume, checks the size again before stopping services and verifies free space after the private backup. A mismatch or insufficient capacity blocks rollout. The existing recovery procedure resumes eligible prior containers if backup verification fails. Direct deployments without runner measurements retain the 2 GiB allowance per missing image.

While authorization is blocked, use `disk_maintenance=diagnose` on 009 to gather host measurements without pulling or deploying. The additional `capacity-inventory.json` records free space, inode counts, RAM, tmpfs, database size and SHA-256 fingerprints of cached layer chains and immutable image references with their chains. The inventory is for offline estimates only. The disk report also previews the number and logical size of images eligible for protected cleanup. Shared layers and duplicate tags can reduce actual savings. The workflow credits only measured free space. The workflow accepts only a verified snapshot for a capacity preview and measures the host again during deployment.

**Demo Storage and Assets** runs hourly from GitHub Actions, checking host disk/inodes and downloading public JS/CSS assets in full. Warning/critical utilization fails the run; delivery of notifications follows repository/user GitHub Actions notification settings. Scheduled workflows activate after the source branch is merged into the default branch.

## Optional fresh start for the advanced demo

Use this only when all current demo data is disposable. A fresh start takes 009 offline during image pulls and scans. **It permanently deletes the current 009 database, container logs and attached Prometheus data without a backup.** A failed pull, scan or startup can leave the demo offline. Existing backups, unrelated detached volumes, bind mounts, host logs and images outside the scoped plan are preserved.

For both preview and reset, the workflow creates a private staging directory under `/home/ec2-user` beside the checkout. The host can mount `/tmp` separately. The capacity check still requires the checkout, reports and Docker data to share one filesystem. The workflow removes its staging directory on exit.

1. In **Redeploy Live Demo**, choose `demo-advanced.traderx.finos.org`, enter the full current generated 009 commit SHA, and set both `fresh_start` and `capacity_only`. This preview reads the host without stopping services or pulling images. Review the projected free space and the 5 GiB reserve. The snapshot must pass the normal authorization checks even for this preview.
2. To perform the destructive reset, start a **new** manual run with the same target and SHA, `fresh_start` enabled and `capacity_only` disabled. Leave all other options at their defaults. Scheduled deployments keep the normal PostgreSQL backup path. Re-running a reset job, break-glass, preflight and disk maintenance are incompatible with the reset.
3. Confirm the database starts with seed data, public assets load, trading works and disk usage remains healthy. If a pull or scan fails after teardown, resolve the failure and use a new dispatch. An empty container inventory without the named database volume is supported. A partial project requires manual inspection.

If an interrupted fresh start leaves **zero containers** but the named 009 database remains, inspect the host diagnosis and run the fresh-start capacity preview again. Verify the reported PostgreSQL 16 size and snapshot. Only to discard this database, copy the preview's `resume_database` fingerprint into a new live fresh start for that SHA. The host checks ownership, directory identities and database size again under the deployment lock. A changed database, another snapshot or any containers block recovery. A normal fresh start still rejects a detached database. Other detached volumes are never selected.

The preview budgets serial pulls from an empty cache, bounded logs and metadata, 512 MiB for new database and telemetry writes, and 5 GiB free. It projects savings only from allocated overlay2 blocks exclusive to the project's service images. It credits no container logs, writable layers or volumes. The scanner database refresh must succeed before downtime. Under the host maintenance lock the operator script rechecks project membership and stops only the captured containers. Docker removes the containers and their logs and eligible images by explicit identity. The script rechecks actual disk and inode headroom before deleting the validated PostgreSQL and anonymous Prometheus volumes. Every service pull is guarded by a new measurement and every image still has to pass scanning before startup. No global prune is used.

## Verification

Run `scripts/test-deployment-capacity.py`, `scripts/test-deployment-recovery.py`, `scripts/test-runtime-storage.py`, `scripts/test-disk-maintenance.py`, generated CI asset tests and repository quality gates. Generate state 009 in an isolated `TRADERX_GENERATED_ROOT`; storage transforms run only at the final generation depth. Verify the public frontend, database health, volume inventory, log options and maintenance timer after live changes.
