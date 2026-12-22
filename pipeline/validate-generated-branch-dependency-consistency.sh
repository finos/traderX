#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CATALOG="${ROOT}/catalog/state-catalog.json"
TARGETS_FILE="${TRADERX_DEPENDENCY_TARGETS_FILE:-${ROOT}/catalog/dependency-version-targets.json}"
ALLOW_MISSING=0
STATE_FILTER=""
SKIP_TARGET_CHECKS=0

usage() {
  cat <<'USAGE'
usage: bash pipeline/validate-generated-branch-dependency-consistency.sh [--states <comma-separated-state-ids>] [--allow-missing-branches] [--skip-target-checks]

Validates dependency-version consistency and target propagation across generated-state branches.

The check compares dependencies by key:
- ecosystem (gradle/npm)
- file path
- scope/grouping
- dependency coordinate/name

and fails if the same key has multiple versions across states.
The check also validates selected dependency targets from catalog/dependency-version-targets.json.
USAGE
}

while (($# > 0)); do
  case "$1" in
    --states)
      STATE_FILTER="${2:-}"
      shift 2
      ;;
    --allow-missing-branches)
      ALLOW_MISSING=1
      shift
      ;;
    --skip-target-checks)
      SKIP_TARGET_CHECKS=1
      shift
      ;;
    --help|-h)
      usage
      exit 0
      ;;
    *)
      echo "[fail] unknown arg: $1"
      usage
      exit 1
      ;;
  esac
done

if [[ ! -f "${CATALOG}" ]]; then
  echo "[fail] missing catalog: ${CATALOG}"
  exit 1
fi

if ! command -v jq >/dev/null 2>&1; then
  echo "[fail] jq is required"
  exit 1
fi

if [[ ! -f "${TARGETS_FILE}" ]]; then
  echo "[fail] missing dependency targets file: ${TARGETS_FILE}"
  exit 1
fi

resolve_ref() {
  local branch="$1"
  if git -C "${ROOT}" show-ref --verify --quiet "refs/heads/${branch}"; then
    echo "refs/heads/${branch}"
    return 0
  fi
  if git -C "${ROOT}" show-ref --verify --quiet "refs/remotes/origin/${branch}"; then
    echo "refs/remotes/origin/${branch}"
    return 0
  fi
  return 1
}

extract_yaml_image_tags() {
  local file="$1"
  local image_name="$2"
  local escaped
  escaped="$(printf '%s' "${image_name}" | sed 's/[][(){}.+*?^$|\\/]/\\&/g')"
  rg -o --pcre2 "image\\s*:\\s*['\"]?${escaped}:\\K[^'\"\\s]+" "${file}" || true
}

extract_json_image_tags() {
  local file="$1"
  local image_name="$2"
  local escaped
  escaped="$(printf '%s' "${image_name}" | sed 's/[][(){}.+*?^$|\\/]/\\&/g')"
  rg -o --pcre2 "\"image\"\\s*:\\s*\"${escaped}:\\K[^\"]+" "${file}" || true
}

rows_file="$(mktemp)"
keys_file="$(mktemp)"
sail_root="$(mktemp -d)"
sail_overlay="fdc3-intent-interoperability/sail/bootstrap/dependency-overlay"
trap 'rm -f "${rows_file}" "${keys_file}"; rm -rf "${sail_root}"' EXIT

assert_target() {
  local ecosystem="$1"
  local scope="$2"
  local dependency="$3"
  local expected="$4"

  if ! awk -F'\t' -v e="${ecosystem}" -v s="${scope}" -v d="${dependency}" '
    $1==e && $3==s && $4==d { found=1 }
    END { exit(found ? 0 : 1) }
  ' "${rows_file}"; then
    echo "[fail] target dependency not found in generated branches: ${ecosystem} ${scope}:${dependency}"
    exit 1
  fi

  if ! awk -F'\t' -v e="${ecosystem}" -v s="${scope}" -v d="${dependency}" -v expected="${expected}" '
    $1==e && $3==s && $4==d && $6 != expected { bad=1 }
    END { exit(bad ? 1 : 0) }
  ' "${rows_file}"; then
    echo "[fail] target mismatch for ${ecosystem} ${scope}:${dependency}; expected ${expected}"
    awk -F'\t' -v e="${ecosystem}" -v s="${scope}" -v d="${dependency}" '
      $1==e && $3==s && $4==d { print "  - " $5 " " $2 ": " $6 }
    ' "${rows_file}" | sort -u
    exit 1
  fi
}

target_present() {
  local ecosystem="$1"
  local scope="$2"
  local dependency="$3"

  awk -F'\t' -v e="${ecosystem}" -v s="${scope}" -v d="${dependency}" '
    $1==e && $3==s && $4==d { found=1 }
    END { exit(found ? 0 : 1) }
  ' "${rows_file}"
}

assert_target_if_present() {
  local ecosystem="$1"
  local scope="$2"
  local dependency="$3"
  local expected="$4"

  if target_present "${ecosystem}" "${scope}" "${dependency}"; then
    assert_target "${ecosystem}" "${scope}" "${dependency}" "${expected}"
  fi
}

assert_target_any_scope_if_present() {
  local ecosystem="$1"
  local dependency="$2"
  local expected="$3"
  shift 3

  local scope
  for scope in "$@"; do
    if target_present "${ecosystem}" "${scope}" "${dependency}"; then
      assert_target "${ecosystem}" "${scope}" "${dependency}" "${expected}"
    fi
  done

  return 0
}

state_query='.states[] | select(.generation.mode == "implemented")'
if [[ -n "${STATE_FILTER}" ]]; then
  state_query+=" | select(.id as \$state_id | (\"${STATE_FILTER}\" | split(\",\") | index(\$state_id)))"
fi

missing=0
scanned_states=0

while IFS=$'\t' read -r state_id publish_branch; do
  [[ -n "${state_id}" && -n "${publish_branch}" ]] || continue

  ref="$(resolve_ref "${publish_branch}" || true)"
  if [[ -z "${ref}" ]]; then
    if (( ALLOW_MISSING == 1 )); then
      echo "[warn] missing generated branch ref for ${state_id}: ${publish_branch}"
      continue
    fi
    echo "[fail] missing generated branch ref for ${state_id}: ${publish_branch}"
    missing=$((missing + 1))
    continue
  fi

  scanned_states=$((scanned_states + 1))

  # Sail has its own upstream workspace and type definitions. Validate the
  # entire frozen overlay before excluding it from the TraderX npm targets.
  if [[ "${state_id}" == 014-* ]]; then
    git -C "${ROOT}" archive "${ref}" "${sail_overlay}" | tar -x -C "${sail_root}"
    python3 "${ROOT}/pipeline/validate-generated-sail-dependencies.py" --targets "${TARGETS_FILE}" "${sail_root}"
  fi

  while IFS= read -r file_path; do
    [[ -n "${file_path}" ]] || continue

    if [[ "${state_id}" == 014-* && "${file_path}" == "${sail_overlay}/"* ]]; then
      continue
    fi

    if [[ "${file_path}" == "package.json" || "${file_path}" == */package.json ]]; then
      tmp_json="$(mktemp)"
      git -C "${ROOT}" show "${ref}:${file_path}" > "${tmp_json}"
      jq -r --arg state "${state_id}" --arg path "${file_path}" '
        def emit($scope):
          (getpath([$scope]) // {} | to_entries[]? |
            "npm\t\($path)\t\($scope)\t\(.key)\t\($state)\t\(.value|tostring)");
        emit("dependencies"), emit("devDependencies"), emit("overrides")
      ' "${tmp_json}" >> "${rows_file}"
      rm -f "${tmp_json}"
      continue
    fi

    if [[ "${file_path}" == "build.gradle" || "${file_path}" == */build.gradle ]]; then
      tmp_gradle="$(mktemp)"
      git -C "${ROOT}" show "${ref}:${file_path}" > "${tmp_gradle}"

      boot_version="$(sed -n "s/.*id 'org\\.springframework\\.boot' version '\\([^']*\\)'.*/\\1/p" "${tmp_gradle}" | head -n1)"
      if [[ -n "${boot_version}" ]]; then
        printf 'gradle\t%s\tplugin\torg.springframework.boot\t%s\t%s\n' "${file_path}" "${state_id}" "${boot_version}" >> "${rows_file}"
      fi

      dep_mgmt_version="$(sed -n "s/.*id 'io\\.spring\\.dependency-management' version '\\([^']*\\)'.*/\\1/p" "${tmp_gradle}" | head -n1)"
      if [[ -n "${dep_mgmt_version}" ]]; then
        printf 'gradle\t%s\tplugin\tio.spring.dependency-management\t%s\t%s\n' "${file_path}" "${state_id}" "${dep_mgmt_version}" >> "${rows_file}"
      fi

      java_source="$(sed -n "s/.*sourceCompatibility = JavaVersion\\.VERSION_\\([0-9][0-9]*\\).*/\\1/p" "${tmp_gradle}" | head -n1)"
      if [[ -n "${java_source}" ]]; then
        printf 'gradle\t%s\tjava\tsourceCompatibility\t%s\t%s\n' "${file_path}" "${state_id}" "${java_source}" >> "${rows_file}"
      fi

      jackson_bom_version="$(sed -n "s/.*ext\\['jackson-bom\\.version'\\][[:space:]]*=[[:space:]]*'\\([^']*\\)'.*/\\1/p" "${tmp_gradle}" | head -n1)"
      if [[ -n "${jackson_bom_version}" ]]; then
        printf 'gradle\t%s\tproperty\tjackson-bom.version\t%s\t%s\n' "${file_path}" "${state_id}" "${jackson_bom_version}" >> "${rows_file}"
      fi

      jackson_2_bom_version="$(sed -n "s/.*ext\\['jackson-2-bom\\.version'\\][[:space:]]*=[[:space:]]*'\\([^']*\\)'.*/\\1/p" "${tmp_gradle}" | head -n1)"
      if [[ -n "${jackson_2_bom_version}" ]]; then
        printf 'gradle\t%s\tproperty\tjackson-2-bom.version\t%s\t%s\n' "${file_path}" "${state_id}" "${jackson_2_bom_version}" >> "${rows_file}"
      fi

      kotlin_bom_version="$(sed -n "s/.*ext\\['kotlin\\.version'\\][[:space:]]*=[[:space:]]*'\\([^']*\\)'.*/\\1/p" "${tmp_gradle}" | head -n1)"
      if [[ -n "${kotlin_bom_version}" ]]; then
        printf 'gradle\t%s\tproperty\tkotlin.version\t%s\t%s\n' "${file_path}" "${state_id}" "${kotlin_bom_version}" >> "${rows_file}"
      fi

      otel_bom_version="$(sed -n "s/.*ext\\['opentelemetry\\.version'\\][[:space:]]*=[[:space:]]*'\\([^']*\\)'.*/\\1/p" "${tmp_gradle}" | head -n1)"
      if [[ -n "${otel_bom_version}" ]]; then
        printf 'gradle\t%s\tproperty\topentelemetry.version\t%s\t%s\n' "${file_path}" "${state_id}" "${otel_bom_version}" >> "${rows_file}"
      fi

      tomcat_version="$(sed -n "s/.*ext\\['tomcat\\.version'\\][[:space:]]*=[[:space:]]*'\\([^']*\\)'.*/\\1/p" "${tmp_gradle}" | head -n1)"
      if [[ -n "${tomcat_version}" ]]; then
        printf 'gradle\t%s\tproperty\ttomcat.version\t%s\t%s\n' "${file_path}" "${state_id}" "${tomcat_version}" >> "${rows_file}"
      fi

      while IFS= read -r coord; do
        [[ -n "${coord}" ]] || continue
        ga="$(printf '%s' "${coord}" | cut -d: -f1-2)"
        ver="$(printf '%s' "${coord}" | cut -d: -f3)"
        [[ -n "${ga}" && -n "${ver}" ]] || continue
        printf 'gradle\t%s\tdependency\t%s\t%s\t%s\n' "${file_path}" "${ga}" "${state_id}" "${ver}" >> "${rows_file}"
      done < <(rg -o --pcre2 "'\\K[^':]+:[^':]+:[^']+" "${tmp_gradle}" | sort -u || true)

      rm -f "${tmp_gradle}"
      continue
    fi

    if [[ "${file_path}" == "gradle-wrapper.properties" || "${file_path}" == */gradle-wrapper.properties ]]; then
      tmp_wrapper="$(mktemp)"
      git -C "${ROOT}" show "${ref}:${file_path}" > "${tmp_wrapper}"

      wrapper_version="$(sed -n 's#.*distributionUrl=.*gradle-\([0-9.]*\)-bin\.zip.*#\1#p' "${tmp_wrapper}" | head -n1)"
      if [[ -n "${wrapper_version}" ]]; then
        printf 'gradle-wrapper\t%s\twrapper\tdistributionVersion\t%s\t%s\n' "${file_path}" "${state_id}" "${wrapper_version}" >> "${rows_file}"
      fi

      wrapper_sha="$(sed -n 's/^distributionSha256Sum=\(.*\)$/\1/p' "${tmp_wrapper}" | head -n1)"
      if [[ -n "${wrapper_sha}" ]]; then
        printf 'gradle-wrapper\t%s\twrapper\tdistributionSha256Sum\t%s\t%s\n' "${file_path}" "${state_id}" "${wrapper_sha}" >> "${rows_file}"
      fi

      rm -f "${tmp_wrapper}"
      continue
    fi

    if [[ "${file_path}" == *.csproj ]]; then
      tmp_csproj="$(mktemp)"
      git -C "${ROOT}" show "${ref}:${file_path}" > "${tmp_csproj}"
      sed -n 's/.*<PackageReference Include="\([^"]*\)" Version="\([^"]*\)".*/\1\t\2/p' "${tmp_csproj}" | \
        while IFS=$'\t' read -r pkg ver; do
          [[ -n "${pkg}" && -n "${ver}" ]] || continue
          printf 'nuget\t%s\tPackageReference\t%s\t%s\t%s\n' "${file_path}" "${pkg}" "${state_id}" "${ver}" >> "${rows_file}"
        done
      rm -f "${tmp_csproj}"
      continue
    fi

    if [[ "${file_path}" == *.yml || "${file_path}" == *.yaml || "${file_path}" == *kubernetes-runtime.spec.json ]]; then
      tmp_manifest="$(mktemp)"
      git -C "${ROOT}" show "${ref}:${file_path}" > "${tmp_manifest}"
      while IFS=$'\t' read -r image_name _expected; do
        [[ -n "${image_name}" ]] || continue
        while IFS= read -r actual_tag; do
          [[ -n "${actual_tag}" ]] || continue
          printf 'docker\t%s\timage\t%s\t%s\t%s\n' "${file_path}" "${image_name}" "${state_id}" "${actual_tag%%@sha256:*}" >> "${rows_file}"
        done < <(extract_yaml_image_tags "${tmp_manifest}" "${image_name}")
        while IFS= read -r actual_tag; do
          [[ -n "${actual_tag}" ]] || continue
          printf 'docker\t%s\timage\t%s\t%s\t%s\n' "${file_path}" "${image_name}" "${state_id}" "${actual_tag%%@sha256:*}" >> "${rows_file}"
        done < <(extract_json_image_tags "${tmp_manifest}" "${image_name}")
      done < <(jq -r '(.docker.images // {}) | to_entries[] | [.key, .value] | @tsv' "${TARGETS_FILE}")
      rm -f "${tmp_manifest}"
    fi
  done < <(git -C "${ROOT}" ls-tree -r --name-only "${ref}" | rg '(build\.gradle|gradle-wrapper\.properties|package\.json|\.csproj|\.ya?ml|kubernetes-runtime\.spec\.json)$' || true)

done < <(jq -r "${state_query} | [.id, .publish.branch] | @tsv" "${CATALOG}")

if (( missing > 0 )); then
  exit 1
fi

if [[ ! -s "${rows_file}" ]]; then
  echo "[fail] no dependency rows collected from generated branches"
  exit 1
fi

cut -f1-4,6 "${rows_file}" | sort -u | \
  awk -F'\t' '{k=$1 FS $2 FS $3 FS $4; versions[k]++} END {for (k in versions) if (versions[k] > 1) print k}' | \
  sort > "${keys_file}"

if [[ -s "${keys_file}" ]]; then
  echo "[fail] inconsistent dependency versions detected across generated-state branches"
  echo
  while IFS=$'\t' read -r ecosystem file_path scope_key dep_name; do
    echo "[inconsistent] ${ecosystem} ${file_path} ${scope_key}:${dep_name}"
    awk -F'\t' -v e="${ecosystem}" -v p="${file_path}" -v s="${scope_key}" -v d="${dep_name}" '
      $1==e && $2==p && $3==s && $4==d {
        print "  - " $5 ": " $6;
      }
    ' "${rows_file}" | sort -u
  done < "${keys_file}"
  exit 1
fi

if [[ "${SKIP_TARGET_CHECKS}" == "1" ]]; then
  echo "[warn] skipped generated-branch dependency target checks"
else
  assert_target_if_present "gradle" "plugin" "org.springframework.boot" "$(jq -er '.java.plugins["org.springframework.boot"]' "${TARGETS_FILE}")"
  assert_target_if_present "gradle" "plugin" "io.spring.dependency-management" "$(jq -er '.java.plugins["io.spring.dependency-management"]' "${TARGETS_FILE}")"
  assert_target_if_present "gradle" "java" "sourceCompatibility" "$(jq -er '.java.sourceCompatibility' "${TARGETS_FILE}")"
  assert_target_if_present "gradle" "property" "jackson-bom.version" "$(jq -er '.java.properties["jackson-bom.version"]' "${TARGETS_FILE}")"
  assert_target_if_present "gradle" "property" "jackson-2-bom.version" "$(jq -er '.java.properties["jackson-2-bom.version"]' "${TARGETS_FILE}")"
  assert_target_if_present "gradle" "property" "kotlin.version" "$(jq -er '.java.properties["kotlin.version"]' "${TARGETS_FILE}")"
  assert_target_if_present "gradle" "property" "opentelemetry.version" "$(jq -er '.java.properties["opentelemetry.version"]' "${TARGETS_FILE}")"
  assert_target_if_present "gradle" "dependency" "io.opentelemetry.semconv:opentelemetry-semconv" "$(jq -er '.java.tracing.semanticConventions' "${TARGETS_FILE}")"
  assert_target_if_present "gradle" "property" "tomcat.version" "$(jq -er '.java.properties["tomcat.version"]' "${TARGETS_FILE}")"
  assert_target_if_present "gradle-wrapper" "wrapper" "distributionVersion" "$(jq -er '.gradleWrapper.distributionVersion' "${TARGETS_FILE}")"
  assert_target_if_present "gradle-wrapper" "wrapper" "distributionSha256Sum" "$(jq -er '.gradleWrapper.distributionSha256Sum' "${TARGETS_FILE}")"

  while IFS=$'\t' read -r dep expected; do
    [[ -n "${dep}" && -n "${expected}" ]] || continue
    assert_target_if_present "gradle" "dependency" "${dep}" "${expected}"
  done < <(jq -r '(.java.dependencies + .java.optionalDependencies) | to_entries[] | [.key, .value] | @tsv' "${TARGETS_FILE}")

  while IFS=$'\t' read -r dep expected; do
    [[ -n "${dep}" && -n "${expected}" ]] || continue
    assert_target_any_scope_if_present "npm" "${dep}" "${expected}" "dependencies" "devDependencies" "overrides"
  done < <(jq -r '.npm.dependencies | to_entries[] | [.key, .value] | @tsv' "${TARGETS_FILE}")

  while IFS=$'\t' read -r dep expected; do
    [[ -n "${dep}" && -n "${expected}" ]] || continue
    assert_target_if_present "npm" "overrides" "${dep}" "${expected}"
  done < <(jq -r '(.npm.overrides // {}) | to_entries[] | [.key, .value] | @tsv' "${TARGETS_FILE}")

  while IFS=$'\t' read -r dep expected; do
    [[ -n "${dep}" && -n "${expected}" ]] || continue
    assert_target_if_present "nuget" "PackageReference" "${dep}" "${expected}"
  done < <(jq -r '.nuget.packages | to_entries[] | [.key, .value] | @tsv' "${TARGETS_FILE}")

  while IFS=$'\t' read -r image_name expected; do
    [[ -n "${image_name}" && -n "${expected}" ]] || continue
    assert_target_if_present "docker" "image" "${image_name}" "${expected}"
  done < <(jq -r '(.docker.images // {}) | to_entries[] | [.key, .value] | @tsv' "${TARGETS_FILE}")
fi

echo "[ok] generated dependency consistency and targets validated across ${scanned_states} state branch(es)"
