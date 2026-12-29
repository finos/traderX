#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Wrapper purpose: stable, state-local status entrypoint.
# This may delegate across multiple numbered state scripts to maximize reuse.
# Execution flow:
#  - scripts/status-base-uncontainerized-generated.sh
#  - scripts/lib/generated-state-detection.sh

exec "${ROOT}/scripts/status-base-uncontainerized-generated.sh" "$@"
