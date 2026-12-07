# Tasks: 007-observability-lgtm-compose

- [ ] T01101 Define functional deltas in `requirements/functional-delta.md`.
- [ ] T01102 Define non-functional deltas in `requirements/nonfunctional-delta.md`.
- [ ] T01103 Document research and constraints in `research.md`.
- [ ] T01104 Define data model impacts in `data-model.md`.
- [ ] T01105 Author run instructions in `quickstart.md`.
- [ ] T01106 Define contract deltas in `contracts/contract-delta.md`.
- [ ] T01107 Update `system/architecture.model.json` and regenerate architecture docs.
- [ ] T01108 Implement generation hook: `pipeline/generate-state-007-observability-lgtm-compose.sh`.
- [ ] T01109 Implement smoke tests: `scripts/test-state-007-observability-lgtm-compose.sh`.
- [ ] T01110 Validate docs/spec gates and publish generated snapshot branch.

## Bounded storage

- [x] T740 Bound Prometheus retention and enable Loki compactor retention.
- [x] T741 Remove duplicate telemetry console exports.
- [x] T742 Validate live configuration using existing images.
