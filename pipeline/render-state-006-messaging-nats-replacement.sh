#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "${ROOT}/pipeline/dependency-targets.sh"
GENERATED_ROOT="${TRADERX_GENERATED_ROOT:-${ROOT}/generated}"
TARGET_ROOT="${GENERATED_ROOT}/code/target-generated"
RUNTIME_OVERRIDES_DIR="${ROOT}/specs/006-messaging-nats-replacement/generation/runtime-overrides"
COMPOSE_FILE="${TARGET_ROOT}/messaging-nats-replacement/docker-compose.yml"

# NATS clients inject MeterRegistry and the smoke suite scrapes their gauges.
for service in trade-service trade-processor; do
  gradle_file="${TARGET_ROOT}/${service}/build.gradle"
  if ! rg -q 'spring-boot-starter-actuator' "$gradle_file"; then
    perl -ni -e "print; print \"  implementation 'org.springframework.boot:spring-boot-starter-actuator'\\n\" if /^dependencies \\{/" "$gradle_file"
  fi
  if ! rg -q 'micrometer-registry-prometheus' "$gradle_file"; then
    perl -ni -e "print; print \"  runtimeOnly 'io.micrometer:micrometer-registry-prometheus'\\n\" if /^dependencies \\{/" "$gradle_file"
  fi
done

perl -0pi -e '
  s/^(      (?:TRADE_PROCESSOR_SERVICE_PORT|TRADING_SERVICE_PORT): .*\n)(?!      MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE:)/${1}      MANAGEMENT_ENDPOINTS_WEB_EXPOSURE_INCLUDE: "health,prometheus"\n/gm
' "${COMPOSE_FILE}"

if [[ -d "${RUNTIME_OVERRIDES_DIR}" ]]; then
  rsync -a "${RUNTIME_OVERRIDES_DIR}/" "${TARGET_ROOT}/"
fi

# State 006 replaces the legacy trade-feed service with NATS. Remove the
# superseded component directory so downstream states do not carry stale
# lockfiles or runtime artifacts.
rm -rf "${TARGET_ROOT}/trade-feed"

traderx_normalize_yaml_image_tag "${ROOT}" "${COMPOSE_FILE}" "nats"

echo "[ok] rendered state 006 micrometer dependency overrides"
