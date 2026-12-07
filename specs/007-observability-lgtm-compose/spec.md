# Feature Specification: Observability with LGTM on Compose

**Feature Branch**: `007-observability-lgtm-compose`  
**Created**: 2026-04-05  
**Status**: Implemented  
**Input**: Transition delta from `006-messaging-nats-replacement`

## User Stories

- As a developer, I want to run TraderX plus observability locally and inspect system behavior without changing app code paths.
- As a maintainer, I want dashboards, logs, and probes provisioned automatically so every generated runtime has the same observability baseline.
- As a platform engineer, I want this to remain a non-functional state with no API/contract drift from state `006`.

## Functional Requirements

- FR-01101: End-to-end functional behavior from state `006` (trade submit, processing, realtime updates, blotters) remains unchanged.
- FR-01102: No new business API endpoints are introduced by this state.

## Non-Functional Requirements

- NFR-01101: Compose runtime includes Grafana, Prometheus, Loki, Tempo, Promtail, OpenTelemetry Collector, and Blackbox Exporter.
- NFR-01102: Grafana starts with pre-provisioned datasources and dashboards from checked-in files.
- NFR-01103: Prometheus continuously probes key TraderX endpoints and exposes availability/latency metrics.
- NFR-01104: Container logs are collected into Loki and queryable from Grafana.
- NFR-01105: Observability stack availability endpoints are healthy before state startup is considered complete.
- NFR-01106: Every service in this state that exposes Prometheus-compatible metrics MUST be scraped by Prometheus and represented in at least one provisioned Grafana dashboard.
- NFR-01107: Smoke tests MUST validate non-empty Loki-backed dashboard content (runtime and service-filtered log queries), not only dashboard provisioning.
- NFR-01108: As convergence level `C1`, generated state branches MUST include `.github/workflows/build-and-publish.yml` for container image publication.
- NFR-01109: `C1` image publication namespace MUST use `ghcr.io/finos/traderx-c1/<component>` with immutable commit-SHA tags plus `latest`.
- NFR-01110: A generated GHCR run bundle (manifest/config README) MUST be available so this state can run from published images without local source builds.
- NFR-01111: Grafana dashboards exposed through ingress MUST support anonymous read-only Viewer access for demo users without requiring a Grafana login.
- NFR-01112: Grafana administrator credentials MUST NOT default to `admin/admin`; generated runtime scripts MUST use state-scoped defaults and allow `TRADERX_GRAFANA_ADMIN_USER` / `TRADERX_GRAFANA_ADMIN_PASSWORD` overrides.
- NFR-01113: Promtail Docker discovery MUST use a deterministic Docker API version selected from the local Docker daemon when launched through generated runtime scripts, with an explicit override via `TRADERX_PROMTAIL_DOCKER_API_VERSION`.
- NFR-01114: Grafana and Prometheus ingress routes MUST preserve sub-path proxy semantics using forwarded host/proto/prefix headers so `/grafana/` dashboard and datasource API requests stay same-origin.

## Success Criteria

- SC-01101: `./scripts/start-state-007-observability-lgtm-compose-generated.sh` brings up app + observability stack successfully, and `--skip-build` supports restart without image rebuild.
- SC-01102: `./scripts/test-state-007-observability-lgtm-compose.sh` validates observability endpoints, dashboard provisioning, and baseline functional flow.
- SC-01104: Smoke checks fail if Grafana dashboards are present but Loki-backed panels have no ingesting log content.
- SC-01103: `http://localhost:3001` shows provisioned TraderX dashboard(s) and connected datasources.
- SC-01105: Generated branch artifacts include build/publish workflow and `C1` GHCR run-bundle assets.
- SC-01106: `http://localhost:8080/grafana/` opens provisioned dashboards anonymously, while local admin login uses generated state-scoped credentials.
- SC-01107: Promtail starts without Docker client/server API mismatch errors on hosts where `docker version --format '{{.Server.APIVersion}}'` returns a supported API version.

## Demo storage retention

- FR-740: Compose observability SHALL retain Prometheus data for at most three days or 1 GB of blocks, whichever is reached first; WAL/head data require additional capacity.
- FR-741: Loki SHALL enable filesystem compactor deletion with 24-hour retention and a two-hour deletion delay. Tempo SHALL retain 24 hours of traces.
- FR-742: The collector SHALL export metrics and traces to their backends without duplicating telemetry payloads into console logs.
