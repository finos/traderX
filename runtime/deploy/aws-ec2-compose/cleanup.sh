#!/usr/bin/env bash
set -euo pipefail

STATE_ID="004-containerized-compose-runtime"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TRADERX_WORKDIR="${TRADERX_WORKDIR:-${HOME}/traderx}"
TRADERX_COMPOSE_PATH_REL="${TRADERX_COMPOSE_PATH_REL:-containerized-compose/docker-compose.yml}"
TRADERX_COMPOSE_PROJECT_NAME="${TRADERX_COMPOSE_PROJECT_NAME:-traderx-${STATE_ID}}"
TRADERX_PRUNE_DOCKER="${TRADERX_PRUNE_DOCKER:-0}"
DRY_RUN=0

while (( "$#" )); do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      ;;
    *)
      echo "[fail] unknown argument: $1"
      echo "[hint] supported: --dry-run"
      exit 1
      ;;
  esac
  shift
done

run_cmd() {
  echo "[run] $*"
  if (( DRY_RUN == 1 )); then
    return 0
  fi
  "$@"
}

# Cleanup never stops containers, removes volumes, or prunes unrelated Docker state.
if [[ "${TRADERX_PRUNE_DOCKER}" == "1" ]]; then
  run_cmd python3 "${SCRIPT_DIR}/../../../ci/demo-disk-maintenance.py" --mode recover
else
  echo "[info] set TRADERX_PRUNE_DOCKER=1 for protected image cleanup"
fi

echo "[done] cleanup completed for state ${STATE_ID}"
