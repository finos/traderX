# State 009 scanner decisions for issue #486

TraderX maintainers own this review for `009-order-management-matcher`.
See the [scope review](../486/README.md) for other states. Renewed Java and
Grafana scopes in 007–009 expire at **2027-01-30 00:00 UTC**. The original
2026-12-30 deadline remains in force elsewhere.

On December 31, 2026, the generated builds from main at `a013336ac`
matched all 16 entries in [java-evidence.csv](java-evidence.csv) by SHA-256
and SHA-1 in each of the four reviewed services in 007 and 008 and the five
in 009. The six advisories below still identify non-Java implementations.
The renewal keeps the same artifact and advisory pairs. It requires merge
and regeneration. The original cross-state scope file remains unchanged.

On 2026-12-31 a local linux/amd64 rebuild of the generated 009 recipe at
main (a013336ac) matched the recipe and executable hashes below. Trivy
0.77.0 reported only the two HIGH Tempo findings below at HIGH or above.
GitHub compare returned each fix as the merge base against the embedded
Tempo revision. A fresh published image still requires its own runtime
evidence. The 13.4.1 Ubuntu candidate served the provisioned dashboards
but introduced additional HIGH findings in bundled plugins.

Remove them earlier when upstream matching is corrected or the affected
dependencies change. Recheck the advisories and artifacts before any renewal.

The baseline is [snapshot 0b29d6914](https://github.com/finos/traderX/commit/0b29d691462b1e8a5417e56f66e9e547ed908d3e)
after #544. Its [dependency scan](https://github.com/finos/traderX/actions/runs/51241037698)
and [runtime scan](https://github.com/finos/traderX/actions/runs/51241037725/attempts/2)
failed. The [image and file hashes](artifacts.csv) identify the shipped linux/amd64 artifacts.

## Java

Each of the five Spring services reported eight matches against four libraries.
The [20 service and library pairs](java-ci.csv) match the packaged JARs by SHA-256.
Dependency-Check groups 12 additional libraries with the OpenTelemetry API.
Handling only the four visible JARs exposed another match on the SDK.

| Advisory | Affected implementation |
|---|---|
| [CVE-2026-0994](https://github.com/advisories/GHSA-7gcm-g887-7qv7) | Python Protobuf |
| [CVE-2026-39882](https://github.com/advisories/GHSA-w8rr-5gcm-pp58) | Go OTLP HTTP exporters |
| [CVE-2026-40894](https://github.com/advisories/GHSA-g94r-2vxg-569j) | .NET propagation |
| [CVE-2026-41178](https://github.com/advisories/GHSA-5wrp-cwcj-q835) | Go baggage |
| [CVE-2026-44967](https://github.com/open-telemetry/opentelemetry-cpp/security/advisories/GHSA-5qhm-4rfp-qqvj) | C++ OTLP HTTP exporters |
| [CVE-2026-54285](https://github.com/advisories/GHSA-8988-4f7v-96qf) | JavaScript OpenTelemetry Core |

The affected implementations above are absent from the reviewed Maven libraries.
[OSV lookups](packaged.csv) returned no matches for 133 distinct packaged Maven
coordinates on December 23. Known vulnerable controls returned advisories.
This is supporting evidence for package identification only.

The [exact list](java-evidence.csv) contains 20 hash and CVE pairs for 16 libraries.
The [rule generator](../../../pipeline/reviewed_java.py) checks both SHA-256
and the scanner's SHA-1 selector against nested boot JAR entries. Each job
receives only rules for matched libraries. CI uses an isolated checkout per
module and local prepublication uses a separate report directory per module.
The shared suppression list in the repository stays unchanged.

### Reproduction and results

Generate 009 locally and build the five boot JARs with JDK 21. From the
generated root run the following for each service, substituting its directory
for `account-service`. Use the same Dependency-Check database to compare runs.

```bash
service=account-service
(cd "$service" && bash gradlew --no-daemon bootJar)
python3 ci/reviewed_java.py "$service" "ci/$service.xml"
dependency-check.sh --project "$service" --scan "$service" --format JSON \
  --out "ci/$service-reports" --suppression "ci/$service.xml" \
  --failOnCVSS 5 --enableRetired --disableCentral
```

On December 23, Dependency-Check 13.1.0 scanned the five locally rebuilt
module directories with the generated rules. See [scan results](results.csv).
The trial used `--noupdate` with the action image's database last checked
2026-12-22 18:06:26 UTC. Sonatype OSS Index credentials were unavailable.
The scanner image was `owasp/dependency-check-action@sha256:c347d5354128ea51ded25b40a55fea60e6dc274dc479a366c58b3d74364a96e5`.
The original policy reproduced eight account-service matches on the shipped JAR.

## Grafana

The [runtime report](https://github.com/finos/traderX/actions/runs/51241037725/artifacts/17626381775)
reported two HIGH findings in the Grafana executable. The other 18 images
passed. The [binary evidence](grafana-evidence.json) traces the executable to
the pinned 12.4.18 Ubuntu base. The Go build information identifies Tempo
`v1.5.1-0.20260427112133-525d1bab07e0`. Both fixes precede that revision.

- [CVE-2026-21728](https://github.com/advisories/GHSA-p4r4-xvrq-gvmc) is addressed by [650eb198](https://github.com/grafana/tempo/commit/650eb1985a0776789c8564122990f588a742356f), an [ancestor of the embedded revision](https://github.com/grafana/tempo/compare/650eb1985a0776789c8564122990f588a742356f...525d1bab07e0257b7b9dc73189eaa6b9d32059e8).
- [CVE-2026-28377](https://github.com/advisories/GHSA-ffqx-q65f-36jf) is addressed by [bb8ca663](https://github.com/grafana/tempo/commit/bb8ca663db34a0980c9758b40d918fda3b4dbec3), also an [ancestor](https://github.com/grafana/tempo/compare/bb8ca663db34a0980c9758b40d918fda3b4dbec3...525d1bab07e0257b7b9dc73189eaa6b9d32059e8).

[Trivy’s discussion](https://github.com/aquasecurity/trivy/discussions/11832) explains why the Go pseudo-version compares below the fixed release tags even though the changes are present.

The [reviewed policy](../state-009-grafana-fixed-findings.json) requires the
009 service, repository, Dockerfile hash, pinned base, executable path and
SHA-256, exact Go package and version, HIGH severity and one of the two IDs.
CI reads the binary from a stopped container and binds the evidence to the new
snapshot, OCI index and linux/amd64 child. Lock verification checks that binding.
The host hashes the binary again before accepting a matching finding. Neither
the CI nor host check starts the image or stores a second executable on disk.
The historical index in the evidence file grants no permission to a rebuild.

Replaying the retained report against the published image through CI and host
logic recorded both fixed entries and zero outstanding HIGH or CRITICAL
findings. This was a local replay. The deployment host was untouched.
Run `python3 scripts/test-state009-security.py` and
`python3 scripts/test-runtime-image-security.py` for scope and rejection tests.

## Rollout

After #546, [snapshot b8c9686a](https://github.com/finos/traderX/commit/b8c9686a44d48534c895e0d4e74d6895219d12fc)
passed its generated checks. The [fresh deployment](https://github.com/finos/traderX/actions/runs/51271087723)
on December 23 verified all 19 images without break-glass. The
[storage check](https://github.com/finos/traderX/actions/runs/51271895821)
confirmed the reserve. Future snapshots still require fresh checks, evidence
and a capacity review before any reset.
