#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Wrapper purpose: stable, state-local status entrypoint.
# This may delegate across multiple numbered state scripts to maximize reuse.
# Execution flow:
#  - scripts/status-state-003-agentic-harness-foundation-generated.sh
#  - scripts/status-base-uncontainerized-generated.sh
#  - scripts/lib/generated-state-detection.sh

exec "${ROOT}/scripts/status-state-003-agentic-harness-foundation-generated.sh" "$@"
