#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Wrapper purpose: stable, state-local test entrypoint.
# This may delegate across multiple numbered state scripts to maximize reuse.
# Execution flow:
#  - scripts/test-state-017-cdm-lifecycle-mapping.sh
#  - scripts/start-state-017-cdm-lifecycle-mapping-generated.sh
#  - scripts/lib/observability-runtime.sh
#  - scripts/start-grafana-traderx-dashboards.sh
#  - scripts/stop-state-009-order-management-matcher-generated.sh

exec "${ROOT}/scripts/test-state-017-cdm-lifecycle-mapping.sh" "$@"
