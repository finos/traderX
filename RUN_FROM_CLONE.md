# Run From Clone

Requires Docker with Compose v2, bash, curl and jq on Linux/macOS.
Run one TraderX state at a time because host ports overlap.

```bash
./start-env.sh --dry-run
./start-env.sh
./status-env.sh
./test-env.sh
./stop-env.sh
```

The first start builds the application images locally. Use `--reset-data` only
when intentionally deleting this state's existing database.
UI: http://localhost:8080/cdm; API explorer: http://localhost:8080/api/docs.
The reconnect test uses a temporary NET_ADMIN helper container and restores its
network rule on exit. CDM owns reference data; order/trade lifecycle mirroring
is asynchronous and reconciles after NATS reconnection.

## Stable Entrypoints

Use root wrappers for this generated branch:

```bash
./start-env.sh   # start this state runtime
./status-env.sh  # runtime health/status
./stop-env.sh    # stop runtime
./test-env.sh    # state smoke/validation
```

Wrappers intentionally delegate to numbered state scripts to maximize reuse while keeping clone-first commands stable.
