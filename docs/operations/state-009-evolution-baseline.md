---
title: State 009 monorepo evolution baseline
---

# State 009 monorepo evolution baseline

Umbrella tracking: [#554](https://github.com/finos/traderX/issues/554) (Work Packages `0.1`, `0.2` and `0.3`), parent evolution branch: [#369](https://github.com/finos/traderX/issues/369).

This document records the pinned `009-order-management-matcher` starting point, equivalent-behaviour conformance proof, and repeatable build, packaging and external-observer runtime measurements before changing the polyglot build (`State A`) or piloting a Rust backend (`State B`). Raw machine-readable evidence is committed at `catalog/benchmarks/009/state-009-baseline.json` and produced end-to-end by `pipeline/state009_evolution_baseline.py`.

## 0.1 — Pinned starting point and topology

### Source, snapshot and environment pins

| Attribute | Pinned value |
| --- | --- |
| Generator source revision (`main`) | `a013336ac156859eedaf20d6cfa263baaf7dae99` |
| Published `009` branch reference | `origin/code/generated-state-009-order-management-matcher` (`543daac8e156933c575fcd97d1a7bc1712043421`, generated from `854fa46898b642eaf8f520f6e423e267a2171552`) |
| Workspace & application tree SHA-256 | Workspace `da4ec6bb626a6080c3bc2534579ffaa32241bde599c1b46c1e012c64e770ffc5` (`565` files, `8,159,479` bytes); application code `6b348e4ed579dd7ea1ed6b24c88dadb5be5f61d053b3074ad7f89df341578ca4` (`461` application files, `0` service source differences vs `543daac`) |
| Workspace vs published snapshot file delta | `565` generated workspace files vs `467` published files: `publish-generated-state-branch.sh` prunes `98` unserved root `api-explorer/` staging files and stamps `.traderx-state/state.json` and `ci/local-security-status.json` (`2` files), while `2` new conformance files (`conformance/state-009/workflow_*.py`) added after `543daac` are retained on snapshot publish |
| Host hardware & container limits | Apple M2 (`arm64`, `8` logical CPUs, `16.0 GiB` RAM, Darwin `27.2.0`); Docker `29.4.0` (`overlayfs`, `linux/aarch64`, `8` container CPUs, `7.82 GiB` container memory limit; `0` Compose per-service `mem_limit`/`cpus` directives in `009`) |
| Pinned build & runtime container digests | Java 21 JDK `eclipse-temurin:21-jdk-noble@sha256:94b1944cddd1829ecf6adec6f7b0dd9eb8727320d91309cf053ee9429baf5630`; Java 21 JRE `eclipse-temurin:21-jre-noble@sha256:24993b031606539deb2743c4623a63285995177fcabbf8f99378a241dddab5f7`; .NET 9 SDK `mcr.microsoft.com/dotnet/sdk:9.0-noble@sha256:eeaa543fc683baaae7389e83786f749add545f68cd2fecff19212f23a3bec58f`; Node 24 `node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f`; PostgreSQL 16 `postgres:16-alpine@sha256:e7642ac3e515e24afb33f63eb6a21f3326e4c0ae6110129f5ef206ee48502c93`; Compose NATS `nats:2.14.11-scratch@sha256:e8189cd87edf1ba6729298689caa54b709c8f466f2efcab08adc426fb85e9c89` (and disposable conformance broker `nats:2.10-alpine@sha256:b83efabe3e7def1e0a4a31ec6e078999bb17c80363f881df35edc70fcb6bb927`) |
| Host toolchains & lockfile coverage | Python `3.14.7`, Node `v25.6.1`, npm `11.9.0`, `rustc`/`cargo` `1.100.0`, `jq` `1.7.1`, `ripgrep` `14.1.1` (Java 21 and .NET 9 executed via the pinned `Dockerfile.compose` SDK images above); npm `package-lock.json` present (`3` modules), Gradle `gradle.lockfile` absent (`false`), NuGet `packages.lock.json` absent (`false`) |
| Seed data inventory | SQL (`fresh-init.sql` / `initialSchema.sql`): `7` `Accounts`, `18` `AccountUsers`, `4` settled `Trades`, `4` `Positions`; Java (`OrderMatcherService.initializeData()`, lines `480–495`): `7` demo orders (`ord-013-0001`..`ord-013-0007`, disabled via `--order.matcher.seed-enabled=false` in isolated conformance/latency runs); static files: `people.json` (`10` entries), `snapshot-prices.json` (`20` quotes), `s-and-p-500-companies.csv` (`505` rows) |

### Service, build-input and contract inventory

Excluding vendored API Explorer bundles, generated State `009` contains `9,778` non-empty application lines (`4,975` TypeScript/JavaScript across `reference-data`, `price-publisher` and `web-front-end/angular`, `4,436` Java, `191` SQL, `176` C#; `0` Python application services), `10,229` non-empty test lines (`7,029` shell harnesses, `1,725` Python conformance suites, `728` TypeScript/JavaScript, `554` Java, `175` SQL, `18` config), and `11,250` non-empty build/contract/CI lines (`8,002` contracts/YAML/JSON config, `1,705` Python CI tooling, `878` shell scripts, `665` build/Docker files), rendered from `12,750` non-empty lines under `specs/009-order-management-matcher/` and `2,142` non-empty lines in `pipeline/*009*`.

| Component | Runtime & build tool | Primary persistence / messaging ownership | Contract & test notes in `009` |
| --- | --- | --- | --- |
| `order-matcher` | Java 21 / isolated Gradle wrapper | Owns `OrderBook` table; subscribes `pricing.*` (`PricingNatsSubscriberService.java:53`); calls `POST /trade/` and `GET /prices/{ticker}`; publishes `/orders` and `/accounts/{accountId}/orders` | `openapi.yaml` has `5` operations and `0` `components.schemas` (omits `/orders/open-count`, `/health`, `/metrics`); `2` default H2 test classes + `1` env-gated PostgreSQL upgrade test class (`OrderBookPostgresUpgradeTest`) |
| `trade-service` | Java 21 / isolated Gradle wrapper | Stateless validation gateway; calls `reference-data` (`/stocks/{ticker}`), `account-service` (`/account/{id}`), `price-publisher` (`/prices/{ticker}`); publishes `NatsEnvelope<TradeOrder>` on `/trades` | `openapi.yaml` is codegen-ready (`1` operation, `1` `requestBody`, `2` `content` blocks, `2` `$ref` schemas); declares `@JsonAlias("accountID")` |
| `trade-processor` | Java 21 / isolated Gradle wrapper | Subscribes NATS `/trades`; owns `@Transactional` writes to `Trades` and `Positions`; publishes `/accounts/{accountId}/trades` and `/accounts/{accountId}/positions` via `CommittedTradeEvents.publishAfterCommit()` | `openapi.yaml` defines component schemas (`2` `$ref`s) but `0` operation `requestBody`/`content` bindings (`client_codegen_ready: false`); `TradeOrder` omits `@JsonAlias("accountID")` |
| `position-service` | Java 21 / isolated Gradle wrapper | Read API over PostgreSQL `Positions` (`/positions/{accountId}`) and `Trades` (`/trades/{accountId}`) | `openapi.yaml` has `6` operations and `0` `components.schemas` (`client_codegen_ready: false`) |
| `account-service` | Java 21 / isolated Gradle wrapper | Owns `Accounts` and `AccountUsers` tables; calls `people-service` (`/People/GetPerson?LogonId=...`) | `openapi.yaml` has `8` operations and `0` `components.schemas` (`client_codegen_ready: false`) |
| `database` | Java 21 / Gradle H2 launcher + `Dockerfile.compose` (`postgres:16-alpine`) | Listed in `ci/state-metadata.json` (`modules.gradle`), while Compose runs PostgreSQL 16 (`database/Dockerfile.compose`) | `database/initialSchema.sql` uses H2 `Drop Table X IF EXISTS` syntax rejected by PostgreSQL; `conformance/state-009/fresh-init.sql` holds the translated PostgreSQL DDL |
| `reference-data` | Node 24 / NestJS 11 (`npm`) | In-memory CSV ticker directory (`/stocks`, `/stocks/{ticker}`) | `openapi.yaml` is codegen-ready (`3` operations, `3` `content` blocks, `3` `$ref` schemas); `package.json` defines `nest build` with no `"test"` script |
| `price-publisher` | Node 24 / Express 5 (`npm`) | Synthetic quote generator (`/prices`, `/prices/{ticker}`) and NATS `pricing.{ticker}` publisher | Uses `node --test src/main.test.js`; no `openapi.yaml` present in `009` |
| `people-service` | C# / .NET 9 (`PeopleService.WebApi.csproj`) | In-memory directory (`/People/GetPerson`, `/People/GetMatchingPeople`, `/People/ValidatePerson`) | `openapi.yaml` is codegen-ready (`3` operations, `2` `content` blocks, `3` `$ref` schemas); no `.NET` test `.csproj` in `009` |
| `web-front-end/angular` | Angular `20.3.35` (`npm`) | Browser blotters (`OrderBlotterComponent`, `TradeBlotterComponent`, `PositionBlotterComponent`) speaking raw NATS protocol over WebSocket (`TradeFeedService`) | Subscribes to `/orders`, `/accounts/{accountId}/orders`, `/accounts/{accountId}/trades`, and `/accounts/{accountId}/positions` |

### Empirical verification of `#554` code-review observations and baseline behavioural nuances

All six code-review hypotheses in `#554` were verified against the generated `009` tree, alongside four baseline behavioural nuances (`7–10`, reflecting `ADR-003` legacy-shaped teaching state choices) recorded so `State A` and `State B` can explicitly decide whether to preserve or tighten them:

1. **Unused Gradle H2 `database` build target (Confirmed)**: `ci/state-metadata.json` includes `"database"` in `modules.gradle`, causing `pipeline/build-test-generated-snapshot.sh` to compile `com.h2database:h2:2.4.240` (`4.281 s` clean build) even though State `009` Compose runs `postgres:16-alpine`.
2. **Isolated Gradle invocations + container double-compilation (Confirmed)**: `build-test-generated-snapshot.sh` runs `6` separate `./gradlew clean build --no-daemon` processes (`53.438 s` sequential), duplicating `.gradle` and `build/` directories (`322.16 MiB` across modules vs `7.78 MiB` of generated source). Each Java `Dockerfile.compose` then runs `./gradlew --no-daemon clean bootJar` a second time inside `eclipse-temurin:21-jdk-noble` (`89.983 s` `--no-cache` cold / `1.792 s` BuildKit layer-cached for `order-matcher`).
3. **`TradeOrder` duplication and `@JsonAlias("accountID")` asymmetry (Confirmed)**: Both `trade-service` and `trade-processor` duplicate `TradeOrder` and `setScale(3, RoundingMode.HALF_UP)`. Only `trade-service` declares `@JsonAlias("accountID")`; `trade-processor` relies on `trade-service` re-serializing canonical `"accountId"` inside `NatsEnvelope<TradeOrder>` on `/trades`.
4. **`Person` C# vs Java field projection (Confirmed consumer projection)**: `people-service` `Person.cs` exposes `6` fields (`LogonId`, `FullName`, `Email`, `EmployeeId`, `Department`, `PhotoUrl`), while `account-service` `Person.java` defines `5` fields (omitting `EmployeeId`) and `PeopleValidationService` checks HTTP `200` vs `404`.
5. **OpenAPI client-codegen readiness gaps (Confirmed)**: `4` of `7` service OpenAPI files (`account-service`, `order-matcher`, `position-service`, and `trade-processor`, whose operations lack `requestBody`/`content` bindings) are not client-codegen-ready, and `price-publisher` has no `openapi.yaml`.
6. **Hardcoded zero matcher latency histogram (Confirmed)**: `OrderMatcherService.java` lines `293–300` emit `0` for every finite `traderx_order_match_latency_seconds_bucket` and `_sum` while reporting `matcherTicks` (background scheduler invocations, not fills) at line `301` as `_count`.
7. **Baseline behavioural nuance — Pre-lock `fillQty` computation in `OrderMatcherService.tryAutoFill` (`lines 317–337`)**: `remaining` and `fillQty` are computed before `orderMutationLock.lock()` and are not recomputed against `liveOrder.getRemainingQuantity()` inside the critical section if a NATS `onPriceTick` thread and `@Scheduled runMatcherTick()` overlap while `submitTrade()` is in flight.
8. **Baseline behavioural nuance — Duplicate NATS publication on `POST /orders`**: `OrderMatcherService.createOrder()` calls `publishOrderUpdate(response)` (`line 180`) and `OrderController.createOrder()` calls `orderMatcherService.publishOrderUpdate(response)` a second time (`line 44`), producing `2` NATS frames on `/orders` and `/accounts/{accountId}/orders` per created order (`create_order_nats_publish_count = 2`).
9. **Baseline behavioural nuance — `submitTrade` omits matched price while `TradeOrderController` re-fetches quote**: `OrderMatcherService.submitTrade()` (`lines 379–388`) posts `{security, quantity, accountId, side}` without `price`, and `TradeOrderController.createTradeOrder()` (`lines 59–60`) sets `tradeOrder.setPrice(fetchExecutionPrice(...))` via a fresh `GET /prices/{ticker}` call.
10. **Baseline behavioural nuance — Direct `new RestTemplate()` instantiation**: `TradeOrderController` and `PeopleValidationService` instantiate `new RestTemplate()` directly rather than injecting Spring's `RestTemplateBuilder`.

### Worthwhile improvements vs unacceptable regressions (pre-registered before `State A` / `State B`)

- **Worthwhile improvements**: Cut single-service matcher edit-to-test feedback (`12.915 s` baseline) and warm no-change verification (`4.917 s` per `--no-daemon` module); eliminate duplicate container compilation and dead H2 compilation; complete OpenAPI/AsyncAPI schemas so shared DTOs/bindings replace hand-copied models; reduce steady-state backend memory (`1,422.4 MiB` across `4` Spring Boot JVMs for the trading core) and first-request JVM warmup (`1,280.9 ms` on warmup sample 1 vs `28.4 ms` steady-state `p50`).
- **Unacceptable regressions**: Any break in `run.py` (`fresh` + `legacy` durable-order upgrade and `MARKET` `force-fill` rejection) or `workflow_conformance.py` (`HALF_UP` 3-decimal rounding, legacy `accountID` alias acceptance, `Sell`/`Buy` `LIMIT` and queued `MARKET` matching, `@Transactional` rollback + `afterCommit` event suppression, NATS TCP and Angular WebSocket topic/payload compatibility, or SpecKit regeneration/lineage gates).

---

## 0.2 — Equivalent-behaviour conformance proof

State `009` durable-order conformance (`specs/009-order-management-matcher/tests/conformance/run.py`, `contract_version: 1`) remains unmodified and passed against an isolated `postgres:16-alpine` instance across both `fresh` and `legacy` schema-backfill + process-restart scenarios:

```text
PASS state-009 fresh: preservation, market persistence, force-fill safety, restart, LIMIT default
PASS state-009 legacy: preservation, market persistence, force-fill safety, restart, LIMIT default
```

To verify the full cross-service trading contract across `009`, `State A`, and `State B (Rust)` without coupling tests to Java internals, Work Package `0.2` adds `specs/009-order-management-matcher/tests/conformance/workflow_conformance.py` and its reference 4-service + PostgreSQL 16 + NATS 2.10 driver `workflow_reference_adapter.py` (which also accepts `--service-binary <svc>=<path>` and `target/release/<svc>` binaries for hybrid Java/Rust `B.1` pilot runs):

```bash
python3 specs/009-order-management-matcher/tests/conformance/workflow_conformance.py \
  --adapter python3 specs/009-order-management-matcher/tests/conformance/workflow_reference_adapter.py \
  --target-root generated/code/target-generated
```

All `8/8` live end-to-end checks passed against the generated `009` artefacts (`order-matcher`, `trade-service`, `trade-processor`, `position-service`, `postgres:16-alpine`, `nats:2.10-alpine` with TCP + WebSocket enabled):

1. **REST error contracts**: Rejects `quantity <= 0`, `LIMIT` without `limitPrice`, and `limitPrice <= 0` with `HTTP 400`; rejects `POST /orders/{id}/force-fill` on queued `MARKET` orders with `HTTP 400` and `0` booked trades; returns `HTTP 404` on unknown order lookup/cancel.
2. **Partial fill (`>= 1000` half-fill policy) and remainder cancellation**: `LIMIT Buy 2000 AAPL @ 190.000` partially fills `1000 @ 185.250` -> books `1` trade (`1000 @ 185.250`) -> updates account `22214` position to `+1000` (`averageCostBasis = 185.250`) -> `POST /orders/{id}/cancel` transitions order to `CANCELED` (`remainingQuantity = 0`, `lastFillQuantity = 1000`) -> subsequent in-the-money tick `184.000` books `0` extra trades and preserves position `+1000`.
3. **Sub-threshold (`< 1000`) full fill, `Sell` `LIMIT` direction, queued `MARKET` tick-fill, and weighted-average cost basis**: `LIMIT Buy 500 AAPL @ 195.000` fills completely at `191.250` (`position = 1500`, `HALF_UP` 3dp `averageCostBasis = 187.250`); out-of-the-money `Sell LIMIT 100 GOOG @ 200.000` stays `NEW` at `195.000` and books `-100` at `202.500`; queued `Buy MARKET 40 NVDA` auto-fills `+40` on its first `PriceTick`.
4. **`HALF_UP` 3-decimal rounding and legacy `accountID` compatibility**: Direct `POST /trade/` with legacy `"accountID"` (`100.1235` -> `100.124`) and canonical `"accountId"` (`100.1234` -> `100.123`) both persist rounded 3dp prices in `Trades` and `Positions`.
5. **Downstream `trade-service` failure rollback and recovery**: During injected `503` outage, `force-fill` returns `502`, keeps the open order `NEW` (`remainingQuantity = 40`), books `0` trades, mutates `0` positions, increments `traderx_order_events_total{event="reject"}`, and recovers to `200 FILLED` (`+40` position) once healthy.
6. **PostgreSQL `@Transactional` rollback and `afterCommit` suppression**: Publishing an unbookable `NatsEnvelope<TradeOrder>` (`accountId = 999999`, violating `FOREIGN KEY (accountid) REFERENCES accounts(id)`) enters `TradeService.processTrade()`, increments PostgreSQL `pg_stat_database.xact_rollback` (`0 -> 1`), persists `0` rows, emits `0` uncommitted `/accounts/999999/trades` or `/accounts/999999/positions` frames on NATS TCP or WebSocket, and leaves `trade-processor` healthy for a subsequent FIFO sentinel trade (`+10` verified).
7. **Realtime NATS TCP + Angular UI NATS WebSocket delivery**: Verified live message delivery across `/orders`, `/accounts/22214/orders`, `/accounts/22214/trades`, and `/accounts/22214/positions` over both NATS TCP and an RFC 6455 WebSocket subscriber speaking `TradeFeedService`'s exact `CONNECT` / `SUB` wire framing.
8. **Telemetry counters and external observer timing**: Verified `traderx_order_events_total` across `create`, `partial_fill`, `fill`, `cancel`, `reject`, and `force_fill`, `traderx_messagebus_connected == 1.0`, and external black-box order-to-position latency alongside `traderx_order_match_latency_seconds_sum == 0.0`.

Fast CI regression tests (`python3 -W error scripts/test-state009-evolution-baseline.py`, `12/12` tests in `~9 s`, zero Docker daemon required) inject synthetic defects into the workflow runner to verify fail-closed detection of missing trades, duplicate bookings, cancelled-remainder leaks, dropped `accountID` aliases, `ROUND_DOWN` truncation drift, vacuous pre-DB drops, uncommitted rollback event leaks, and broken WebSocket UI feeds.

---

## 0.3 — Repeatable benchmark and first `009` baseline result

### Single-command reproduction

```bash
# Full baseline pin, code/OpenAPI audit, multi-trial build/packaging, conformance and external latency benchmark
python3 pipeline/state009_evolution_baseline.py \
  --candidate 009 \
  --trials 3 \
  --generation-trials 2 \
  --latency-samples 15 \
  --json-out catalog/benchmarks/009/state-009-baseline.json

# Fast CI inventory + defect-detection regression suite (runs in spec-kit-root-gates.yml)
python3 scripts/test-state009-evolution-baseline.py -v
```

### Baseline comparison table (`009` fixed reference point for `State A` and `State B`)

| Phase / workload | Command / condition | Trials | Raw observations | Median (or value) | Tasks / notes |
| --- | --- | --- | --- | --- | --- |
| **State generation** | `TRADERX_SKIP_LOCKFILE_REFRESH=1 bash pipeline/generate-state.sh 009-order-management-matcher` | `2` | `42.084 s`, `38.713 s` | **`40.398 s`** (`stdev 2.383 s`) | Deterministic `461`-file app tree (`6b348e4ed579...`) |
| **All 6 Gradle modules clean build** | Sequential `clean build --no-daemon` (`account-service`, `database`, `order-matcher`, `position-service`, `trade-processor`, `trade-service`) | `1` | `6.674 + 4.281 + 12.886 + 6.695 + 13.621 + 9.279 s` | **`53.438 s`** | Matches `build-test-generated-snapshot.sh` (`database` H2 = `4.281 s` unused) |
| **`order-matcher` clean test** | `./gradlew clean test --no-daemon` (after `testClasses` dependency prime `7.870 s`) | `1` | `15.268 s` (`40.665 s` when unprimed Maven Central download is included) | **`15.268 s`** | `8` Gradle tasks (`8 EXECUTED`, `0 UP-TO-DATE`) |
| **`order-matcher` warm no-change test** | `./gradlew test --no-daemon` (no files touched) | `3` | `5.547 s`, `4.592 s`, `4.917 s` | **`4.917 s`** (`stdev 0.485 s`) | `7` Gradle tasks (`0 EXECUTED`, `7 UP-TO-DATE` — pure `--no-daemon` JVM/Gradle startup cost) |
| **`order-matcher` comment-only edit** | Append comment to `OrderMatcherService.java` + `./gradlew test --no-daemon` | `3` | `5.776 s`, `6.746 s`, `6.362 s` | **`6.362 s`** (`stdev 0.489 s`) | `2 EXECUTED` (`:compileJava`, `:classes`), `5 UP-TO-DATE` (`:test` skipped via Gradle ABI compile-avoidance) |
| **`order-matcher` bytecode-mutating edit (time-to-first-test)** | Add probe method to `OrderMatcherService.java` + `./gradlew test --no-daemon` | `3` | `12.451 s`, `14.123 s`, `12.915 s` | **`12.915 s`** (`stdev 0.863 s`) | `5 EXECUTED` (`:compileJava`, `:classes`, `:compileTestJava`, `:testClasses`, `:test`), `2 UP-TO-DATE` |
| **Node `reference-data` build** | `npm ci` + `npm run build` (`nest build`); warm & 1-file `.ts` edit | `1` / `3` / `1` | Clean `3.940 s`; warm `[1.601, 1.563, 1.729] s`; edit `1.570 s` | **`3.940 s`** clean / **`1.601 s`** warm / **`1.570 s`** edit | No `"test"` script in `009` `reference-data/package.json` |
| **Node `price-publisher` test** | `npm ci` + `npm test` (`node --test`); warm & 1-file `.js` edit | `1` / `3` / `1` | Clean `1.228 s`; warm `[0.557, 0.545, 0.548] s`; edit `0.540 s` | **`1.228 s`** clean / **`0.548 s`** warm / **`0.540 s`** edit | Fast stdlib `node --test` feedback |
| **Angular UI (`web-front-end/angular`)** | Recorded explicitly under `phases.node_build_and_test` | `0` | `unmeasured_optional_ui` (`headless_chrome_available: false`) | **Unmeasured** | Angular UI is held invariant across `009`, `State A`, and `State B` |
| **.NET 9 `people-service` build** | `dotnet build -c Release` (warm NuGet cache clean vs `--no-restore` warm) | `1` / `1` | Clean `5.219 s` (`27.157 s` cold NuGet restore); warm `0.848 s` | **`5.219 s`** clean / **`0.848 s`** warm | No `.NET` test `.csproj` in `009` |
| **Container packaging (`order-matcher`)** | `docker build -f order-matcher/Dockerfile.compose .` (`--no-cache --pull=false` vs BuildKit layer cache) | `1` cold / `1` cached | Cold `89.983 s` (re-downloads Maven dependencies & runs `./gradlew clean bootJar`); cached `1.792 s` | **`89.983 s`** cold / **`1.792 s`** cached | Uncompressed image size **`178.95 MiB`** (`100%` duplicate Gradle compile inside image build) |
| **Disk footprint** | Post-build generated `009` workspace + `.git` | `1` | Source `7.78 MiB`, `node_modules` `92.22 MiB`, `6x` `.gradle`+`build` `322.16 MiB`, `.NET` `bin`/`obj` + NestJS `dist` `3.05 MiB`, `.git` `10.31 MiB` | **`425.21 MiB`** generated workspace | `98.2%` of generated workspace disk is build caches/outputs and `node_modules` |
| **Trading core startup & steady-state RSS** | `4` Spring Boot JARs + `postgres:16-alpine` + `nats:2.10-alpine` | `1` | Startup `19.825 s`; JVMs: `order-matcher` `408.9 MiB`, `trade-processor` `393.3 MiB`, `trade-service` `342.7 MiB`, `position-service` `277.5 MiB`; `postgres` `63.37 MiB`; `nats` `7.24 MiB` | **`1,422.4 MiB`** across `4` JVMs (`1,493.0 MiB` w/ DB+NATS) | Measured via labeled `docker stats --no-stream` after warmup + `15` steady-state trades |
| **External `POST /orders -> position` latency** | Executable `Buy 10 IBM` `MARKET` order to visible `GET /positions/22214` delta (`1.0 ms` poll, `3` warmup + `15` steady-state samples) | `3` warmup + `15` measured (`0` errors) | Warmup `[1280.890, 130.227, 40.667] ms`; steady-state `[28.094, 29.690, 30.541, 28.441, 37.414, 28.160, 31.660, 27.687, 26.617, 30.401, 32.104, 27.166, 30.346, 24.471, 23.390] ms` | **`p50 = 28.441 ms`**, **`p95 = 32.104 ms`**, **`p99 = 37.414 ms`** (`min 23.390 ms`, `stdev 3.366 ms`) | Internal `traderx_order_match_latency_seconds_sum` reported `0.0` throughout |

### Recorded limitations and host conditions

- Host macOS (`arm64`) did not have native JDK 21 or .NET 9 installed on `PATH`; Java/Gradle and .NET 9 phases executed inside the `@sha256`-pinned `eclipse-temurin:21-jdk-noble` / `eclipse-temurin:21-jre-noble` and `mcr.microsoft.com/dotnet/sdk:9.0-noble` Linux `aarch64` containers declared by State `009`'s `Dockerfile.compose` files, mounting named volume caches (`traderx-554-gradle-cache`, `traderx-554-nuget-cache`) so container image pull and first-time Maven/NuGet bootstrap are separated from primed clean, warm, and edit timings. `State A` and `State B` comparisons on this host must hold the same container boundary or rerun both `009` and candidate natively on an `ubuntu-latest` / dedicated Linux benchmark host.
- Note the distinction between comment-only Java edits (`6.362 s`, `:test UP-TO-DATE` due to Gradle ABI compile-avoidance) and bytecode-mutating edits (`12.915 s`, `:test EXECUTED`). All `State A` and `State B` single-service edit benchmarks must mutate method/function symbols so test execution is never bypassed.

---

## Learning check — End-to-end order trace and defect detection

### Trace of one executable order from submission to visible position

1. **Order intake (`order-matcher`)**: `POST /orders` enters `OrderController.createOrder()` -> `OrderMatcherService.createOrder()`, validates positive `accountId`, non-blank `security`, `side` (`Buy`/`Sell`), `quantity > 0`, and positive `limitPrice` for `LIMIT` orders, persists an `OrderRecord` (`status = NEW`, `remainingQuantity = quantity`) into PostgreSQL `OrderBook`, increments `traderx_order_events_total{event="create"}`, and publishes `/accounts/{accountId}/orders` and `/orders` on NATS (currently twice per `POST /orders` at `OrderMatcherService.java:180` and `OrderController.java:44`).
2. **Price tick & matching (`order-matcher`)**: A NATS `pricing.{ticker}` `PriceTick` message on `pricing.*` (or `@Scheduled runMatcherTick()`) invokes `OrderMatcherService.onPriceTick()` -> `tryAutoFill()`. When `isInTheMoney` holds, `order-matcher` computes `fillQty` (`remaining` when `< 1000`, else `ceil(remaining / 2)`), acquires `orderMutationLock`, and sends `POST /trade/` (`{security, quantity, accountId, side}`) to `trade-service`.
3. **Validation, price stamping & NATS handoff (`trade-service`)**: `TradeOrderController.createTradeOrder()` deserializes `TradeOrder` (accepting `accountId` or `@JsonAlias("accountID")`), validates ticker (`reference-data` `GET /stocks/{ticker}`) and account (`account-service` `GET /account/{id}`), fetches `GET /prices/{ticker}`, rounds `price.setScale(3, RoundingMode.HALF_UP)`, and publishes `NatsEnvelope<TradeOrder>` to NATS subject `/trades`. Upon `HTTP 200`, `order-matcher` updates `OrderBook` (`PARTIALLY_FILLED` or `FILLED`, `remainingQuantity`, `lastFillQuantity`, `lastExecutionPrice`) and publishes updated `/orders` and `/accounts/{accountId}/orders` notifications.
4. **Transactional booking & post-commit push (`trade-processor`)**: `TradeFeedHandler` (`NatsJSONSubscriber<TradeOrder>`) unwraps `NatsEnvelope<TradeOrder>` from `/trades` and invokes `TradeService.processTrade()` inside `@Transactional`, verifying an active Spring transaction (`CommittedTradeEvents.requireTransaction()`), computing signed position delta and `HALF_UP` 3-decimal weighted `averageCostBasis`, saving `Trade` (`New -> Processing -> Settled`) and `Position` to PostgreSQL, and calling `CommittedTradeEvents.publishAfterCommit()`, which registers `TransactionSynchronization.afterCommit()` so `/accounts/{accountId}/trades` and `/accounts/{accountId}/positions` are published to NATS TCP and NATS WebSocket (`TradeFeedService`) *only after* the PostgreSQL commit succeeds.
5. **External read visibility (`position-service` & UI)**: `GET /positions/{accountId}` and `GET /trades/{accountId}` read committed PostgreSQL state while subscribed Angular blotters receive the post-commit WebSocket frames.

### How the conformance suite detects the three failure modes

- **Missing trade**: In `workflow_conformance.py` step `2/8`, if an order transitions to `PARTIALLY_FILLED` or `FILLED` (or returns `HTTP 200` from `/trade/`) without persisting a `Trades` row and updating `Positions`, `wait_until(partial_fill_booked)` fails closed on `GET /positions/{accountId}` (`quantity >= 1000`) and `len(get_trades(...)) >= 1` (verified by `test_detects_missing_trade_booking`).
- **Duplicate booking**: Step `2/8` wakes immediately once `quantity >= 1000` and asserts `require(len(trades_partial) == 1)` and `require(int(pos_partial["quantity"]) == 1000)` with unique trade IDs (failing immediately on double-delivery or retry re-booking, verified by `test_detects_duplicate_trade_booking`), then emits a post-cancellation market tick after `POST /orders/{id}/cancel` asserting trade count stays `1` and position stays `1000` (catching cancelled-remainder leaks, verified by `test_detects_cancelled_remainder_leaking_into_position`).
- **Misleading timing result**: `OrderMatcherService` currently hardcodes `traderx_order_match_latency_seconds_sum 0` and all finite histogram buckets to `0`, which would falsely appear as `0.000 ms` latency if trusted. `workflow_conformance.py` step `8/8` and `measure_external_order_to_position_latency()` time wall-clock duration externally at `1.0 ms` polling resolution from `POST /orders` until `GET /positions/{accountId}` reflects the target quantity (`p50 = 28.441 ms`, `p95 = 32.104 ms`, `p99 = 37.414 ms` after `3` warmup trades), assert external latency is strictly positive (`> 0.0 ms`), and explicitly flag `internal_histogram_reports_zero: true`.
