# Review of the remaining generated-state failures

[Issue #486](https://github.com/finos/traderX/issues/486) · TraderX maintainers · December 23, 2026

See the [post-publication review](2026-12-23-review.md) for the latest
scanner evidence, expiry decision and Node follow-up.

After #546, 48 jobs failed in 10 workflows across eight generated snapshots.
The [additional scopes](reviewed-states.json) cover those states and services
only. Merge and regeneration are required. The exact Java and Grafana decisions for the states in this table and
[009](../009/README.md) expire **2027-01-30 00:00 UTC**.

## December 31, 2026 recheck

From main at `643711d72`, I regenerated 010, 011, 012, 013, 014 and 017.
Each of the 31 reviewed boot JARs contained all 16 reviewed libraries with
matching SHA-1 and SHA-256. Dependency-Check 13.1.0 with a fresh NVD update
and no suppressions reproduced four primary dependencies and 12 grouped
dependencies. Expanding the grouped hashes yielded the exact 20 pairs in
[the evidence](../009/java-evidence.csv). GitHub advisories identify Python,
Go, .NET, C++ and npm implementations, outside these Java artifacts.

All six linux/amd64 Grafana rebuilds matched the reviewed recipe and executable
hash. Trivy 0.77.0 reported only CVE-2026-21728 and CVE-2026-28377 at HIGH
or above. GitHub compare confirmed both fix commits were ancestors of the
embedded Tempo revision (337 and 218 commits ahead respectively). Only 012
uses the published-image review among these six. Verify its new digest again
after publication. The other five reviews are local only.

Sail is outside these exceptions. Its frozen lock moves js-yaml to 3.15.3
and 4.3.3 and ws to 8.23.4. Clean install and both workspace builds passed
at the pinned upstream commit, with zero high or critical findings.

On 2026-12-31 both generated 007 and 008 linux/amd64 Grafana recipes
were rebuilt from main at a013336ac. Both matched the [reviewed recipe,
base, binary SHA-256 and embedded Tempo revision](../state-009-grafana-fixed-findings.json).
Trivy 0.77.0 reported only CVE-2026-21728 and CVE-2026-28377 at HIGH
or above. Each fix was the merge base when compared with the embedded
revision. Extend these two matches through 2027-01-30 00:00 UTC exclusively
for 007 published and 008 local scans. Published digests still require
artifact verification. The other scopes keep their original deadlines.
Recheck upstream mappings and remove the rules when scans clear. Any renewal
requires new evidence and review. The Sail change does not depend on exceptions.

| State | Gradle jobs | Grafana scan | Other |
| --- | ---: | --- | --- |
| 007 | 4 | Published Compose | |
| 008 | 4 | Local build | |
| 010, 011 | 5 each | Local build | |
| 012 | 5 | Published Kubernetes | |
| 013, 014 | 5 each | Local build | 014 Sail |
| 017 | 6 | Local build | |

## Dependency-Check

The [39 GitHub reports](java-comparison.csv) each show the same four visible
JARs and eight reported matches as 009. All contain both hashes for all 16
libraries in the [009 evidence](../009/java-evidence.csv), including the
dependencies grouped by Dependency-Check. See [the package-by-package
analysis](../009/README.md) for the six non-Java advisories and 20 exact
library/advisory pairs. The shared suppression XML is unchanged.

To reproduce, download each linked artifact and compare the report's SHA-1,
SHA-256 and visible CVE lists to the 009 reports. Build each listed service
and run the [009 reproduction steps](../009/README.md#reproduction-and-results)
from its snapshot. The generator must see both hashes in the newly packaged
boot JAR before adding a rule. A different state or service gets the baseline.

## Grafana

All [eight original reports](grafana-comparison.csv) show the same two HIGH
Tempo findings. The [009 source review](../009/grafana-evidence.json) traces
both fixes to ancestors of the embedded revision. All eight Dockerfiles match
the [pinned recipe and base](../state-009-grafana-fixed-findings.json).
The linux/amd64 images published for 007 and 012 were independently measured
by platform digest. Both executables matched the reviewed SHA-256
`78eaee94066a6f5d88cb45f1d33247d2cef8ff9c4d353dbf92b0610663bd8892`.
Replaying their reports and checking their manifest bindings left zero blockers.

The other six reports provide local configuration IDs but no exported binary.
A new linux/amd64 build of the common recipe produced configuration
`sha256:bd5aa5489fda37b494867a3ee6d24434e5b033458463205dff47f3350a45303d`.
Its executable matched, and Trivy returned only CVE-2026-21728 and
CVE-2026-28377. The generated 014 policy accepted exactly those two. Every
new build must measure its own executable by immutable ID. The inventory job
rechecks the proof, original report, module, platform and run identity.
Local evidence never authorizes publication or deployment.

## Sail in 014

The [failed scan](https://github.com/finos/traderX/actions/runs/51263941233/job/158352385112)
reported [21 HIGH findings](sail-findings.csv) in npm's bundled tar 7.5.24.
Use the checksum-pinned tar 8.1.12. The [npm CLI compatibility issue](https://github.com/npm/cli/issues/10404)
explains the stream API change. A source-hash guard limits the adapter to
pacote 21.5.2 inside npm 11.21.3. It supplies a Web stream, waits for extraction
and retains pacote's extraction options. The build extracts a fixture through
pacote. This image supports the locked Sail registry install. Other npm use
cases such as pack and publish were not tested. Remove the adapter when the
pinned npm supports tar 8 directly.

The generated Dockerfile matched the tested recipe byte for byte. On Linux
amd64, the rebuilt Sail image
`sha256:fb8ff98050f1a31411f1450c66db971b91f10d7c55aabdbaf21f564f6030b520`
passed the HIGH/CRITICAL vulnerability and secret scan. The pinned Sail
checkout `4990547b06090eee167bbcadf850844e458babd5` with the 014 overlay
installed 1,001 packages and built the DA implementation and common workspaces.
The npm audit reported 13 moderate, zero high and zero critical findings.
A second clean run of the generated Sail bootstrap returned HTTP 200 on port
8090 and registered TraderX in the generated app directory. A local extraction
test preserved link filtering and rejected a deliberately mismatched package
integrity value with `EINTEGRITY`.

## Repeat the image checks

With a generated 014 checkout, build the Grafana and Sail Dockerfiles under
`kubernetes-runtime/runtime-images/grafana` and
`fdc3-intent-interoperability/sail/runtime-images/sail` for linux/amd64.
For each, use its directory as the build context and `-f Dockerfile.compose`.
Scan by immutable ID using the scanner pinned in
`ci/dependency-version-targets.json` with `--scanners vuln,secret --severity HIGH,CRITICAL --format json`.
The local run used Trivy 0.76.2 and the December 23 01:45 UTC vulnerability
database. Retain the raw output. Use `ci/runtime_image_security.py`'s
`executable_digest` with the ID and `usr/share/grafana/bin/grafana` to compare
Grafana without executing it. Repeat on the generated branches after review
to obtain independent GitHub Actions results.
