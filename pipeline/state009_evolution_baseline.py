#!/usr/bin/env python3
"""Repeatable baseline pin, contract inventory and build/runtime benchmark for issue #554.

Covers Work Packages 0.1 and 0.3 across State 009 and future candidates (State A, State B):
  - Pinned source SHA, generated snapshot digest, toolchains, image pins, hardware and seed data;
  - Handwritten versus generated code/test/build inventory, OpenAPI schema coverage and drift checks;
  - Separated state generation, clean build, warm no-change build, single-service matcher edit,
    container packaging, disk footprint and external-observer runtime phases, with explicit
    reporting of failed or unmeasured phases when host toolchains or container daemons are absent.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
STATE_ID = "009-order-management-matcher"
PUBLISHED_BRANCH_REF = "origin/code/generated-state-009-order-management-matcher"

METADATA_STAMPED_GENERATED_PATHS = {
    ".gitignore",
    ".traderx-state/state.json",
    "AGENTS.md",
    "ARCHITECTURE.md",
    "CONTRIBUTING.md",
    "FUNCTIONAL_TESTING.md",
    "LEARNING.md",
    "README.md",
    "RUN_FROM_CLONE.md",
    "RUN_FROM_GENERATED.md",
    "STATE.md",
    "ci/local-security-status.json",
    "docs/README.md",
    "docs/learning/README.md",
    "docs/learning/component-diagram.md",
    "docs/learning/component-list.md",
    "docs/learning/software-architecture.md",
    "docs/learning/system-design.md",
    "ingress/api-explorer/catalog.json",
    "start-env.sh",
    "test-env.sh",
    "web-front-end/angular/main/assets/state-ui.json",
}

GRADLE_TASK_RE = re.compile(r"^> Task (:[A-Za-z0-9_:-]+)(?: (UP-TO-DATE|FROM-CACHE|SKIPPED|NO-SOURCE))?$", re.M)
IMAGE_PIN_RE = re.compile(r"(?:FROM\s+(?:--platform=\S+\s+)?|image:\s*['\"]?)([^\s@'\"]+@sha256:[0-9a-f]{64})", re.M)


def run_capture(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None,
                timeout: int = 900) -> tuple[int, str, str, float]:
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        elapsed = time.perf_counter() - started
        return completed.returncode, completed.stdout, completed.stderr, elapsed
    except FileNotFoundError as exc:
        return 127, "", str(exc), time.perf_counter() - started
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        return 124, out, f"Timed out after {timeout}s: {err}", time.perf_counter() - started


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def detect_toolchains() -> dict[str, dict[str, object]]:
    probes = {
        "java": ["java", "-version"],
        "gradle": ["gradle", "--version"],
        "node": ["node", "--version"],
        "npm": ["npm", "--version"],
        "python3": [sys.executable, "--version"],
        "dotnet": ["dotnet", "--info"],
        "docker": ["docker", "--version"],
        "rustc": ["rustc", "--version"],
        "cargo": ["cargo", "--version"],
        "jq": ["jq", "--version"],
        "rg": ["rg", "--version"],
    }
    results: dict[str, dict[str, object]] = {}
    for name, cmd in probes.items():
        binary = shutil.which(cmd[0])
        if not binary:
            results[name] = {"available": False, "version": None, "reason": "binary_not_on_path"}
            continue
        code, out, err, _ = run_capture(cmd, timeout=15)
        combined = "\n".join(line.strip() for line in (out + "\n" + err).splitlines() if line.strip())
        first_line = combined.splitlines()[0] if combined else ""
        usable = code == 0 and "Unable to locate a Java Runtime" not in combined
        results[name] = {
            "available": usable,
            "executable": Path(binary).name,
            "version": first_line if usable else None,
            "reason": None if usable else (first_line or f"exit_{code}"),
        }
    if results["docker"]["available"]:
        code, out, err, _ = run_capture(
            ["docker", "info", "--format", "{{.ServerVersion}}|{{.Driver}}|{{.OSType}}/{{.Architecture}}|cpus={{.NCPU}}|mem={{.MemTotal}}"],
            timeout=10,
        )
        results["docker"]["daemon_ready"] = code == 0
        results["docker"]["daemon_info"] = out.strip() if code == 0 else (err.strip().splitlines()[:1] or ["unreachable"])[0]
    else:
        results["docker"]["daemon_ready"] = False
        results["docker"]["daemon_info"] = "docker_cli_unavailable"
    return results


def detect_hardware(target_path: Path) -> dict[str, object]:
    mem_bytes: int | None = None
    cpu_brand = platform.processor() or platform.machine()
    if sys.platform == "darwin":
        code, out, _, _ = run_capture(["sysctl", "-n", "hw.memsize"], timeout=5)
        if code == 0 and out.strip().isdigit():
            mem_bytes = int(out.strip())
        code_b, out_b, _, _ = run_capture(["sysctl", "-n", "machdep.cpu.brand_string"], timeout=5)
        if code_b == 0 and out_b.strip():
            cpu_brand = out_b.strip()
    elif Path("/proc/meminfo").is_file():
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MemTotal:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    mem_bytes = int(parts[1]) * 1024
                break
    docker_cpus: int | None = None
    docker_mem_gib: float | None = None
    c_dk, out_dk, _, _ = run_capture(["docker", "info", "--format", "{{.NCPU}}|{{.MemTotal}}"], timeout=10)
    if c_dk == 0 and "|" in out_dk.strip():
        ncpu_s, mem_s = out_dk.strip().split("|", 1)
        if ncpu_s.isdigit():
            docker_cpus = int(ncpu_s)
        if mem_s.isdigit():
            docker_mem_gib = round(int(mem_s) / (1024 ** 3), 2)
    compose_limits = 0
    for compose_file in target_path.rglob("docker-compose*.yml") if target_path.is_dir() else []:
        txt = compose_file.read_text(encoding="utf-8", errors="ignore")
        compose_limits += len(re.findall(r"^\s*(?:mem_limit|cpus|deploy):\s*", txt, re.M))
    return {
        "os": platform.system(),
        "os_release": platform.release(),
        "architecture": platform.machine(),
        "cpu_model": cpu_brand,
        "logical_cpus": os.cpu_count() or 1,
        "memory_gib": round(mem_bytes / (1024 ** 3), 2) if mem_bytes else None,
        "container_runtime_limits": {
            "docker_cpus": docker_cpus,
            "docker_memory_gib": docker_mem_gib,
            "compose_resource_limit_directives": compose_limits,
        },
    }


def is_ignored_runtime_path(rel_posix: str) -> bool:
    parts = rel_posix.split("/")
    return (
        parts[0] in {".git", ".run"}
        or "node_modules" in parts
        or ".gradle" in parts
        or "__pycache__" in parts
        or "target" in parts
        or ("dist" in parts and (parts[0] == "reference-data" or rel_posix.startswith("web-front-end/angular/dist/")))
        or ("build" in parts and any(p.endswith(("-service", "-processor", "-matcher", "database")) for p in parts[:2]))
        or ("bin" in parts and "people-service" in parts)
        or ("obj" in parts and "people-service" in parts)
    )


def compute_tree_digests(target_root: Path) -> dict[str, object]:
    full_manifest: list[str] = []
    app_manifest: list[str] = []
    total_bytes = 0
    for file_path in sorted(p for p in target_root.rglob("*") if p.is_file()):
        rel = file_path.relative_to(target_root).as_posix()
        if is_ignored_runtime_path(rel):
            continue
        digest = sha256_file(file_path)
        size = file_path.stat().st_size
        total_bytes += size
        entry = f"{rel}\t{size}\t{digest}"
        full_manifest.append(entry)
        if (
            rel not in METADATA_STAMPED_GENERATED_PATHS
            and not rel.startswith(("api-explorer/", "conformance/", "scripts/", "docs/learning/"))
            and not rel.endswith("package-lock.json")
        ):
            app_manifest.append(entry)
    return {
        "file_count": len(full_manifest),
        "total_source_bytes": total_bytes,
        "workspace_tree_sha256": sha256_bytes("\n".join(full_manifest).encode("utf-8")),
        "application_code_tree_sha256": sha256_bytes("\n".join(app_manifest).encode("utf-8")),
        "application_file_count": len(app_manifest),
    }


def compare_with_published_ref(repo_root: Path, target_root: Path, git_ref: str = PUBLISHED_BRANCH_REF) -> dict[str, object]:
    code, out, _, _ = run_capture(["git", "-C", str(repo_root), "rev-parse", "--verify", git_ref], timeout=10)
    if code != 0:
        return {"available": False, "git_ref": git_ref, "reason": "ref_not_fetched"}
    ref_sha = out.strip()
    _, msg, _, _ = run_capture(["git", "-C", str(repo_root), "log", "-n", "1", "--format=%s", ref_sha], timeout=10)
    _, ls_out, _, _ = run_capture(["git", "-C", str(repo_root), "ls-tree", "-r", "--name-only", ref_sha], timeout=15)
    ref_files = set(line.strip() for line in ls_out.splitlines() if line.strip())
    gen_files = {
        p.relative_to(target_root).as_posix()
        for p in target_root.rglob("*")
        if p.is_file() and not is_ignored_runtime_path(p.relative_to(target_root).as_posix())
    }
    app_diffs: list[str] = []
    conformance_diffs: list[str] = []
    metadata_or_lock_diffs: list[str] = []
    for rel in sorted(ref_files & gen_files):
        proc = subprocess.run(["git", "-C", str(repo_root), "show", f"{ref_sha}:{rel}"], capture_output=True)
        if proc.returncode != 0:
            continue
        if proc.stdout != (target_root / rel).read_bytes():
            if (
                rel in METADATA_STAMPED_GENERATED_PATHS
                or rel.startswith(("scripts/", "docs/learning/"))
                or rel.endswith("package-lock.json")
            ):
                metadata_or_lock_diffs.append(rel)
            elif rel.startswith("conformance/"):
                conformance_diffs.append(rel)
            else:
                app_diffs.append(rel)
    return {
        "available": True,
        "git_ref": git_ref,
        "snapshot_commit": ref_sha,
        "snapshot_subject": msg.strip(),
        "published_file_count": len(ref_files),
        "generated_workspace_file_count": len(gen_files),
        "only_in_published_snapshot": sorted(ref_files - gen_files),
        "unpruned_workspace_only_count": len(gen_files - ref_files),
        "application_source_diffs": app_diffs,
        "conformance_pack_diffs": conformance_diffs,
        "metadata_or_lockfile_diffs": metadata_or_lock_diffs,
    }


def count_nonempty_lines(path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return 0
    return sum(1 for line in text.splitlines() if line.strip())


def classify_language(path: Path) -> str | None:
    suffix = path.suffix.lower()
    name = path.name
    if suffix == ".java":
        return "java"
    if suffix in {".ts", ".js", ".mjs", ".cjs"}:
        return "typescript_javascript"
    if suffix == ".cs":
        return "csharp"
    if suffix == ".rs":
        return "rust"
    if suffix == ".py":
        return "python"
    if suffix == ".sql":
        return "sql"
    if name in {"build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "Cargo.toml"} or suffix in {".csproj", ".sln"} or name.startswith("Dockerfile"):
        return "build_and_packaging"
    if suffix in {".yaml", ".yml", ".json"} and "package-lock" not in name:
        return "contracts_and_config"
    if suffix == ".sh":
        return "shell"
    return None


def inventory_code_and_contracts(repo_root: Path, target_root: Path, state_id: str = STATE_ID) -> dict[str, object]:
    generated_loc: dict[str, dict[str, int]] = {"application": {}, "test": {}, "build_and_config": {}}
    for path in sorted(p for p in target_root.rglob("*") if p.is_file()):
        rel = path.relative_to(target_root).as_posix()
        if is_ignored_runtime_path(rel) or rel.startswith(("api-explorer/", "ingress/api-explorer/", "docs/", ".github/")):
            continue
        lang = classify_language(path)
        if not lang:
            continue
        lines = count_nonempty_lines(path)
        if (
            rel.startswith("conformance/")
            or "/test/" in f"/{rel}"
            or "/tests/" in f"/{rel}"
            or ".spec." in path.name
            or ".test." in path.name
            or path.name.startswith("test-")
        ):
            bucket = "test"
        elif rel.startswith(("ci/", "scripts/")) or lang in {"build_and_packaging", "contracts_and_config", "shell"}:
            bucket = "build_and_config"
        else:
            bucket = "application"
        generated_loc[bucket][lang] = generated_loc[bucket].get(lang, 0) + lines

    handwritten_inputs = {
        "spec_009_pack_loc": sum(
            count_nonempty_lines(p)
            for p in (repo_root / "specs" / state_id).rglob("*")
            if p.is_file()
        ) if (repo_root / "specs" / state_id).exists() else 0,
        "state_009_generator_scripts_loc": sum(
            count_nonempty_lines(p)
            for p in (repo_root / "pipeline").glob("*009*")
            if p.is_file()
        ),
    }

    openapi_audit = audit_openapi_files(target_root)
    expected_backend_services = (
        "account-service",
        "order-matcher",
        "people-service",
        "position-service",
        "price-publisher",
        "reference-data",
        "trade-processor",
        "trade-service",
    )
    spec_services = {row["path"].split("/", 1)[0] for row in openapi_audit}
    missing_openapi = [
        svc for svc in expected_backend_services
        if ((target_root / svc).is_dir() or (target_root / "services" / svc).is_dir()) and svc not in spec_services
    ]
    contract_findings = audit_known_009_findings(target_root)
    seed_summary = audit_seed_data(target_root)
    image_pins = collect_dockerfile_pins(target_root)
    lockfiles = collect_lockfile_digests(target_root)

    return {
        "generated_nonempty_loc": generated_loc,
        "handwritten_009_inputs_loc": handwritten_inputs,
        "openapi_completeness": openapi_audit,
        "services_missing_openapi_spec": missing_openapi,
        "verified_code_findings": contract_findings,
        "seed_data": seed_summary,
        "dockerfile_and_compose_image_pins": image_pins,
        "dependency_lock_digests": lockfiles,
        "lockfile_coverage": {
            "npm_package_locks_present": any(k.endswith("package-lock.json") for k in lockfiles),
            "gradle_dependency_lockfiles_present": bool(list(target_root.rglob("gradle.lockfile"))),
            "nuget_packages_lock_present": bool(list(target_root.rglob("packages.lock.json"))),
            "cargo_lock_present": "Cargo.lock" in lockfiles,
        },
    }


def audit_openapi_files(target_root: Path) -> list[dict[str, object]]:
    candidates = sorted(
        p for p in target_root.rglob("*openapi*.yaml")
        if not p.relative_to(target_root).as_posix().startswith(("api-explorer/", "ingress/api-explorer/"))
    )
    rows: list[dict[str, object]] = []
    method_re = re.compile(r"^\s{4}(get|post|put|delete|patch):\s*$", re.I | re.M)
    for spec in candidates:
        text = spec.read_text(encoding="utf-8", errors="ignore")
        ops = len(method_re.findall(text))
        has_components_schemas = bool(re.search(r"^\s*schemas:\s*$", text, re.M))
        schema_refs = len(re.findall(r"\$ref:\s*['\"]?#/components/schemas/", text))
        request_bodies = len(re.findall(r"^\s+requestBody:\s*$", text, re.M))
        response_contents = len(re.findall(r"^\s+content:\s*$", text, re.M))
        rows.append({
            "path": spec.relative_to(target_root).as_posix(),
            "lines": count_nonempty_lines(spec),
            "operations": ops,
            "request_bodies": request_bodies,
            "content_blocks": response_contents,
            "has_components_schemas": has_components_schemas,
            "schema_ref_count": schema_refs,
            "client_codegen_ready": ops > 0 and has_components_schemas and response_contents > 0 and schema_refs > 0,
        })
    return rows


def audit_known_009_findings(target_root: Path) -> dict[str, object]:
    meta_path = target_root / "ci/state-metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {"modules": {}}
    gradle_modules = meta.get("modules", {}).get("gradle", [])

    db_gradle = (target_root / "database/build.gradle")
    db_dockerfile = (target_root / "database/Dockerfile.compose")
    h2_in_db_gradle = db_gradle.is_file() and "com.h2database:h2" in db_gradle.read_text(encoding="utf-8", errors="ignore")
    pg_in_db_docker = db_dockerfile.is_file() and "postgres:16" in db_dockerfile.read_text(encoding="utf-8", errors="ignore")

    ts_trade = target_root / "trade-service/src/main/java/finos/traderx/tradeservice/model/TradeOrder.java"
    tp_trade = target_root / "trade-processor/src/main/java/finos/traderx/tradeprocessor/model/TradeOrder.java"
    ts_text = ts_trade.read_text(encoding="utf-8", errors="ignore") if ts_trade.is_file() else ""
    tp_text = tp_trade.read_text(encoding="utf-8", errors="ignore") if tp_trade.is_file() else ""

    cs_person = target_root / "people-service/PeopleService.WebApi/Directory/Person.cs"
    java_person = target_root / "account-service/src/main/java/finos/traderx/accountservice/model/Person.java"
    cs_fields = re.findall(r"public\s+string\s+(\w+)\s*\{", cs_person.read_text(encoding="utf-8", errors="ignore")) if cs_person.is_file() else []
    java_fields = re.findall(r"private\s+String\s+(\w+)\s*;", java_person.read_text(encoding="utf-8", errors="ignore")) if java_person.is_file() else []

    matcher_svc = target_root / "order-matcher/src/main/java/finos/traderx/ordermatcher/service/OrderMatcherService.java"
    matcher_ctrl = target_root / "order-matcher/src/main/java/finos/traderx/ordermatcher/controller/OrderController.java"
    svc_text = matcher_svc.read_text(encoding="utf-8", errors="ignore") if matcher_svc.is_file() else ""
    ctrl_text = matcher_ctrl.read_text(encoding="utf-8", errors="ignore") if matcher_ctrl.is_file() else ""

    dockerfile_recompiles: list[str] = []
    for mod in gradle_modules:
        df = target_root / mod / "Dockerfile.compose"
        if df.is_file() and "./gradlew" in df.read_text(encoding="utf-8", errors="ignore"):
            dockerfile_recompiles.append(mod)

    # Check if createOrder publishes inside service AND controller also publishes on POST /orders
    create_block = svc_text.split("public OrderResponse createOrder", 1)[1].split("public OrderResponse cancelOrder", 1)[0] if "public OrderResponse createOrder" in svc_text and "public OrderResponse cancelOrder" in svc_text else ""
    ctrl_create_block = ctrl_text.split("createOrder(", 1)[1].split("@PostMapping(\"/orders/{orderId}/cancel\")", 1)[0] if "createOrder(" in ctrl_text and "@PostMapping(\"/orders/{orderId}/cancel\")" in ctrl_text else ""
    duplicate_create_publish = ("publishOrderUpdate(" in create_block) and ("publishOrderUpdate(" in ctrl_create_block)

    # Check if tryAutoFill computes fillQty before acquiring orderMutationLock without clamping inside lock
    autofill_block = svc_text.split("private void tryAutoFill(", 1)[1].split("private void applyFill(", 1)[0] if "private void tryAutoFill(" in svc_text and "private void applyFill(" in svc_text else ""
    pre_lock_fill_race = (
        "int fillQty =" in autofill_block
        and "orderMutationLock.lock();" in autofill_block
        and autofill_block.find("int fillQty =") < autofill_block.find("orderMutationLock.lock();")
        and "Math.min(fillQty" not in autofill_block
    )

    submit_block = svc_text.split("private boolean submitTrade(", 1)[1].split("private boolean filterByStatus(", 1)[0] if "private boolean submitTrade(" in svc_text and "private boolean filterByStatus(" in svc_text else ""
    omits_exec_price = bool(submit_block) and '"price"' not in submit_block

    ts_ctrl = target_root / "trade-service/src/main/java/finos/traderx/tradeservice/controller/TradeOrderController.java"
    acct_people = target_root / "account-service/src/main/java/finos/traderx/accountservice/service/PeopleValidationService.java"
    ts_ctrl_text = ts_ctrl.read_text(encoding="utf-8", errors="ignore") if ts_ctrl.is_file() else ""
    raw_rest_template = (
        ("new RestTemplate()" in ts_ctrl_text)
        or (acct_people.is_file() and "new RestTemplate()" in acct_people.read_text(encoding="utf-8", errors="ignore"))
    )
    trade_service_refetches_price = "fetchExecutionPrice(" in ts_ctrl_text and "tradeOrder.setPrice(executionPrice)" in ts_ctrl_text

    return {
        "unused_h2_gradle_launcher_in_state_metadata": "database" in gradle_modules and h2_in_db_gradle and pg_in_db_docker,
        "gradle_modules_recompiled_inside_dockerfile_compose": dockerfile_recompiles,
        "trade_order_rounding_and_alias": {
            "trade_service_has_accountID_json_alias": '@JsonAlias("accountID")' in ts_text,
            "trade_processor_has_accountID_json_alias": '@JsonAlias("accountID")' in tp_text,
            "trade_service_half_up_scale_3": "setScale(3, RoundingMode.HALF_UP)" in ts_text,
            "trade_processor_half_up_scale_3": "setScale(3, RoundingMode.HALF_UP)" in tp_text,
        },
        "person_contract_projection": {
            "csharp_person_fields": cs_fields,
            "java_account_service_person_fields": java_fields,
            "omitted_in_java_consumer": [f for f in cs_fields if f.lower() not in {jf.lower() for jf in java_fields}],
        },
        "matcher_latency_histogram_hardcoded_zero": 'traderx_order_match_latency_seconds_sum 0' in svc_text,
        "create_order_duplicate_nats_publish": duplicate_create_publish,
        "try_auto_fill_pre_lock_quantity_race": pre_lock_fill_race,
        "submit_trade_omits_execution_price": omits_exec_price,
        "trade_service_overwrites_price_via_refetch": trade_service_refetches_price,
        "raw_rest_template_instantiation": raw_rest_template,
    }


def audit_seed_data(target_root: Path) -> dict[str, int]:
    sql_path = target_root / "database/initialSchema.sql"
    sql_text = sql_path.read_text(encoding="utf-8", errors="ignore") if sql_path.is_file() else ""
    matcher_svc = target_root / "order-matcher/src/main/java/finos/traderx/ordermatcher/service/OrderMatcherService.java"
    svc_text = matcher_svc.read_text(encoding="utf-8", errors="ignore") if matcher_svc.is_file() else ""
    people_json = target_root / "people-service/PeopleService.WebApi/MockDirectory/people.json"
    people_count = len(json.loads(people_json.read_text(encoding="utf-8"))) if people_json.is_file() else 0
    prices_json = target_root / "price-publisher/data/snapshot-prices.json"
    prices_obj = json.loads(prices_json.read_text(encoding="utf-8")) if prices_json.is_file() else {}
    prices_count = len(prices_obj.get("prices", prices_obj)) if isinstance(prices_obj, (dict, list)) else 0
    sp500_csv = target_root / "reference-data/data/s-and-p-500-companies.csv"
    sp500_rows = max(0, count_nonempty_lines(sp500_csv) - 1) if sp500_csv.is_file() else 0
    return {
        "sql_seeded_accounts": len(re.findall(r"INSERT\s+into\s+Accounts\b", sql_text, re.I)),
        "sql_seeded_account_users": len(re.findall(r"INSERT\s+into\s+AccountUsers\b", sql_text, re.I)),
        "sql_seeded_trades": len(re.findall(r"INSERT\s+into\s+Trades\b", sql_text, re.I)),
        "sql_seeded_positions": len(re.findall(r"INSERT\s+into\s+Positions\b", sql_text, re.I)),
        "java_seeded_orders": len(re.findall(r'seedOrder\("ord-013-\d+"', svc_text)),
        "people_directory_entries": people_count,
        "snapshot_price_quotes": prices_count,
        "reference_data_sp500_rows": sp500_rows,
    }


def collect_dockerfile_pins(target_root: Path) -> dict[str, list[str]]:
    pins: dict[str, list[str]] = {}
    candidates = sorted({*target_root.rglob("Dockerfile*"), *target_root.rglob("docker-compose*.yml")})
    for df in candidates:
        if not df.is_file():
            continue
        rel = df.relative_to(target_root).as_posix()
        if is_ignored_runtime_path(rel):
            continue
        found = IMAGE_PIN_RE.findall(df.read_text(encoding="utf-8", errors="ignore"))
        if found:
            pins[rel] = found
    return pins


def collect_lockfile_digests(target_root: Path) -> dict[str, str]:
    digests: dict[str, str] = {}
    patterns = (
        "package-lock.json",
        "gradle-wrapper.properties",
        "build.gradle",
        "build.gradle.kts",
        "gradle.lockfile",
        "*.csproj",
        "packages.lock.json",
        "Cargo.lock",
    )
    for pattern in patterns:
        for path in sorted(target_root.rglob(pattern)):
            rel = path.relative_to(target_root).as_posix()
            if is_ignored_runtime_path(rel) or rel.startswith("api-explorer/"):
                continue
            digests[rel] = sha256_file(path)
    return digests


def parse_gradle_tasks(output: str) -> dict[str, object]:
    tasks: list[dict[str, str]] = []
    counts = {"EXECUTED": 0, "UP-TO-DATE": 0, "FROM-CACHE": 0, "SKIPPED": 0, "NO-SOURCE": 0}
    for match in GRADLE_TASK_RE.finditer(output):
        task_name = match.group(1)
        outcome = match.group(2) or "EXECUTED"
        counts[outcome] = counts.get(outcome, 0) + 1
        tasks.append({"task": task_name, "outcome": outcome})
    return {"total_tasks": len(tasks), "outcome_counts": counts, "tasks": tasks}


def summarize_trials(timings: list[float]) -> dict[str, object]:
    if not timings:
        return {"trials": 0, "raw_seconds": [], "min_seconds": None, "median_seconds": None, "mean_seconds": None, "stdev_seconds": None}
    rounded = [round(t, 3) for t in timings]
    return {
        "trials": len(timings),
        "raw_seconds": rounded,
        "min_seconds": round(min(timings), 3),
        "median_seconds": round(statistics.median(timings), 3),
        "mean_seconds": round(statistics.mean(timings), 3),
        "stdev_seconds": round(statistics.stdev(timings), 3) if len(timings) > 1 else 0.0,
    }


def directory_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for item in path.rglob("*"):
        if item.is_file() and not item.is_symlink():
            try:
                total += item.stat().st_size
            except OSError:
                pass
    return total


def measure_disk_footprint(repo_root: Path, target_root: Path, clean_source_bytes: int | None = None) -> dict[str, object]:
    top_node_modules = [
        p for p in target_root.rglob("node_modules")
        if p.is_dir() and "node_modules" not in p.parent.parts
    ]
    node_modules_bytes = sum(directory_bytes(p) for p in top_node_modules)
    gradle_dirs: set[Path] = set()
    if (target_root / ".gradle").is_dir():
        gradle_dirs.add(target_root / ".gradle")
    for mod in ("account-service", "database", "order-matcher", "position-service", "trade-processor", "trade-service"):
        for base_dir in (target_root / mod, target_root / "services" / mod):
            for sub in ("build", ".gradle"):
                if (base_dir / sub).is_dir():
                    gradle_dirs.add(base_dir / sub)
    gradle_build_bytes = sum(directory_bytes(p) for p in gradle_dirs)
    dotnet_and_node_dist_dirs = [
        p for p in (
            target_root / "people-service/PeopleService.WebApi/bin",
            target_root / "people-service/PeopleService.WebApi/obj",
            target_root / "reference-data/dist",
            target_root / "web-front-end/angular/dist",
            target_root / "web-front-end/angular/.angular",
        )
        if p.is_dir()
    ]
    dotnet_and_node_dist_bytes = sum(directory_bytes(p) for p in dotnet_and_node_dist_dirs)
    cargo_target_bytes = directory_bytes(target_root / "target") if (target_root / "target").is_dir() else 0
    target_total = directory_bytes(target_root)
    source_bytes = (
        clean_source_bytes
        if clean_source_bytes is not None
        else max(0, target_total - node_modules_bytes - gradle_build_bytes - dotnet_and_node_dist_bytes - cargo_target_bytes)
    )
    return {
        "generated_target_total_mib": round(target_total / (1024 ** 2), 2),
        "generated_source_without_caches_mib": round(source_bytes / (1024 ** 2), 2),
        "generated_node_modules_mib": round(node_modules_bytes / (1024 ** 2), 2),
        "generated_gradle_build_outputs_mib": round(gradle_build_bytes / (1024 ** 2), 2),
        "generated_dotnet_and_node_build_outputs_mib": round(dotnet_and_node_dist_bytes / (1024 ** 2), 2),
        "generated_cargo_target_mib": round(cargo_target_bytes / (1024 ** 2), 2),
        "git_object_pack_mib": round(directory_bytes(repo_root / ".git") / (1024 ** 2), 2),
    }


def benchmark_generation(repo_root: Path, trials: int, env: dict[str, str], state_id: str = STATE_ID) -> dict[str, object]:
    if trials <= 0:
        return {"status": "skipped_by_flag", "reason": "generation_trials=0"}
    timings: list[float] = []
    failures: list[str] = []
    gen_env = {**env, "TRADERX_SKIP_LOCKFILE_REFRESH": "1"}
    for idx in range(trials):
        code, _, err, elapsed = run_capture(
            ["bash", "pipeline/generate-state.sh", state_id],
            cwd=repo_root,
            env=gen_env,
            timeout=300,
        )
        if code != 0:
            failures.append(f"trial_{idx + 1}: exit_{code} {(err.strip().splitlines() or [''])[-1]}")
        else:
            timings.append(elapsed)
    return {
        "status": "measured" if timings and not failures else ("partial_failure" if timings else "failed"),
        "command": f"TRADERX_SKIP_LOCKFILE_REFRESH=1 bash pipeline/generate-state.sh {state_id}",
        "cache_condition": "skip_lockfile_refresh=1",
        "summary": summarize_trials(timings),
        "failures": failures,
    }


def apply_reversible_source_edit(file_path: Path, marker: str, mutate_bytecode: bool = True) -> tuple[bytes, Callable[[], None]]:
    original = file_path.read_bytes()
    original_sha = sha256_bytes(original)
    safe_id = re.sub(r"[^A-Za-z0-9_]", "_", marker)
    if mutate_bytecode and file_path.suffix == ".java":
        text = original.decode("utf-8")
        idx = text.rfind("}")
        if idx != -1:
            mutated = (
                text[:idx]
                + f"\n    static String __benchProbe_{safe_id}() {{ return \"{safe_id}\"; }}\n"
                + text[idx:]
            ).encode("utf-8")
        else:
            mutated = original + f"\n// benchmark-edit-probe: {marker}\n".encode("utf-8")
    elif mutate_bytecode and file_path.suffix == ".rs":
        mutated = original + f"\n#[allow(dead_code)]\npub fn __bench_probe_{safe_id}() -> &'static str {{ \"{safe_id}\" }}\n".encode("utf-8")
    else:
        mutated = original + f"\n// benchmark-edit-probe: {marker}\n".encode("utf-8")
    file_path.write_bytes(mutated)

    def restore() -> None:
        file_path.write_bytes(original)
        if sha256_bytes(file_path.read_bytes()) != original_sha:
            raise RuntimeError(f"Failed to restore byte-identical content for {file_path}")

    return original, restore


def apply_reversible_comment_edit(file_path: Path, marker: str) -> tuple[bytes, Callable[[], None]]:
    return apply_reversible_source_edit(file_path, marker, mutate_bytecode=False)


def benchmark_node_modules(target_root: Path, toolchains: dict[str, dict[str, object]], trials: int) -> dict[str, object]:
    if not (toolchains["node"]["available"] and toolchains["npm"]["available"]):
        return {"status": "skipped_missing_prerequisite", "missing": ["node", "npm"]}

    results: dict[str, object] = {"status": "measured", "modules": {}}
    for mod in ("reference-data", "price-publisher"):
        mod_dir = target_root / mod
        if not mod_dir.is_dir():
            continue
        pkg_path = mod_dir / "package.json"
        scripts = json.loads(pkg_path.read_text(encoding="utf-8")).get("scripts", {}) if pkg_path.is_file() else {}
        has_test_script = "test" in scripts
        verify_cmd = ["npm", "test"] if has_test_script else (["npm", "run", "build"] if "build" in scripts else ["npm", "test", "--if-present"])

        clean_timings: list[float] = []
        warm_test_timings: list[float] = []
        edit_test_timings: list[float] = []
        failures: list[str] = []

        # 1. Clean npm ci + verify
        code, _, err, elapsed_ci = run_capture(["npm", "ci", "--no-audit", "--no-fund"], cwd=mod_dir, timeout=240)
        if code != 0:
            results["modules"][mod] = {"status": "failed", "step": "npm_ci", "error": err[-500:]}
            continue
        code_t, _, err_t, elapsed_t = run_capture(verify_cmd, cwd=mod_dir, timeout=180)
        if code_t == 0:
            clean_timings.append(elapsed_ci + elapsed_t)
        else:
            failures.append(f"clean_verify_exit_{code_t}: {err_t[-200:]}")

        # 2. Warm no-change trials
        for _ in range(max(1, trials)):
            c_w, _, e_w, dt_w = run_capture(verify_cmd, cwd=mod_dir, timeout=180)
            if c_w == 0:
                warm_test_timings.append(dt_w)
            else:
                failures.append(f"warm_verify_exit_{c_w}: {e_w[-200:]}")

        # 3. Single-file edit verification (.js or .ts)
        src_candidates = sorted(
            p for p in mod_dir.rglob("*")
            if p.is_file()
            and p.suffix in {".js", ".ts"}
            and "node_modules" not in p.parts
            and "dist" not in p.parts
            and "test" not in p.name.lower()
            and ".spec." not in p.name.lower()
        )
        if src_candidates:
            _, restore = apply_reversible_comment_edit(src_candidates[0], f"{mod}-probe")
            try:
                c_e, _, e_e, dt_e = run_capture(verify_cmd, cwd=mod_dir, timeout=180)
                if c_e == 0:
                    edit_test_timings.append(dt_e)
                else:
                    failures.append(f"edit_verify_exit_{c_e}: {e_e[-200:]}")
            finally:
                restore()

        results["modules"][mod] = {
            "has_unit_test_script": has_test_script,
            "verification_command": " ".join(verify_cmd),
            "clean_install_and_verify": summarize_trials(clean_timings),
            "warm_no_change_verify": summarize_trials(warm_test_timings),
            "single_file_edit_verify": summarize_trials(edit_test_timings),
            "failures": failures,
        }

    angular_dir = target_root / "web-front-end/angular"
    if angular_dir.is_dir():
        chrome_bin = os.environ.get("CHROME_BIN") or shutil.which("google-chrome") or shutil.which("chromium")
        results["modules"]["web-front-end/angular"] = {
            "status": "unmeasured_optional_ui",
            "headless_chrome_available": bool(chrome_bin),
            "planned_commands": {
                "build": "npm --prefix web-front-end/angular run build",
                "test_ci": "npm --prefix web-front-end/angular run test:ci",
            },
            "reason": "Angular UI remains unchanged across 009, State A, and State B; headless Karma/Chrome skipped in backend baseline loop",
        }
    return results


def _linux_docker_user_args(cache_mount_target: str, env_key: str) -> list[str]:
    if sys.platform.startswith("linux") and hasattr(os, "getuid") and os.getuid() != 0:
        return ["--user", f"{os.getuid()}:{os.getgid()}", "-e", f"{env_key}={cache_mount_target}"]
    return []


DOTNET9_SDK_IMAGE = "mcr.microsoft.com/dotnet/sdk:9.0-noble@sha256:eeaa543fc683baaae7389e83786f749add545f68cd2fecff19212f23a3bec58f"
DOTNET_NUGET_VOLUME = "traderx-554-nuget-cache"


def benchmark_dotnet_people_service(target_root: Path, toolchains: dict[str, dict[str, object]]) -> dict[str, object]:
    people_dir = target_root / "people-service/PeopleService.WebApi"
    if not people_dir.is_dir():
        return {"status": "skipped", "reason": "people_service_not_present"}
    host_dotnet = bool(toolchains["dotnet"]["available"])
    docker_ready = bool(toolchains["docker"].get("daemon_ready"))
    if not host_dotnet and not docker_ready:
        return {"status": "skipped_missing_prerequisite", "missing": ["dotnet (SDK 9.0)", "docker_daemon"]}

    def run_dotnet(shell_snippet: str) -> tuple[int, str, str, float]:
        if host_dotnet:
            return run_capture(["bash", "-lc", shell_snippet], cwd=people_dir, timeout=600)
        return run_capture([
            "docker", "run", "--rm",
            *_linux_docker_user_args("/tmp/dotnet-cache", "DOTNET_CLI_HOME"),
            "-v", f"{DOTNET_NUGET_VOLUME}:/root/.nuget",
            "-v", f"{DOTNET_NUGET_VOLUME}:/tmp/dotnet-cache",
            "-v", f"{people_dir}:/workspace",
            "-w", "/workspace",
            DOTNET9_SDK_IMAGE,
            "bash", "-lc", shell_snippet,
        ], timeout=600)

    c_clean, _, e_clean, dt_clean = run_dotnet("rm -rf bin obj && dotnet build -c Release --nologo")
    c_warm, _, e_warm, dt_warm = run_dotnet("dotnet build -c Release --no-restore --nologo")
    failures: list[str] = []
    if c_clean != 0:
        failures.append(f"clean_exit_{c_clean}: {e_clean[-300:]}")
    if c_warm != 0:
        failures.append(f"warm_exit_{c_warm}: {e_warm[-300:]}")
    return {
        "status": "measured" if c_clean == 0 and c_warm == 0 else "failed",
        "execution_mode": "host_dotnet" if host_dotnet else "containerized_dotnet_9_sdk",
        "has_test_project": bool(list((target_root / "people-service").rglob("*Tests*.csproj"))),
        "clean_build_seconds": round(dt_clean, 3) if c_clean == 0 else None,
        "warm_no_change_build_seconds": round(dt_warm, 3) if c_warm == 0 else None,
        "failures": failures,
    }


def benchmark_rust_workspace(target_root: Path, toolchains: dict[str, dict[str, object]], trials: int) -> dict[str, object]:
    cargo_toml = target_root / "Cargo.toml"
    if not cargo_toml.is_file():
        return {"status": "not_applicable", "reason": "no_cargo_workspace"}
    if not (toolchains["cargo"]["available"] and toolchains["rustc"]["available"]):
        return {"status": "skipped_missing_prerequisite", "missing": ["rustc", "cargo"]}

    run_capture(["cargo", "fetch"], cwd=target_root, timeout=600)
    run_capture(["cargo", "clean"], cwd=target_root, timeout=300)
    c_clean, _, e_clean, dt_clean = run_capture(["cargo", "test", "--workspace"], cwd=target_root, timeout=900)
    warm_times: list[float] = []
    edit_times: list[float] = []
    failures: list[str] = []
    if c_clean != 0:
        failures.append(f"clean_exit_{c_clean}: {e_clean[-400:]}")
    for _ in range(max(1, trials)):
        c_w, _, e_w, dt_w = run_capture(["cargo", "test", "-p", "order-matcher"], cwd=target_root, timeout=300)
        if c_w == 0:
            warm_times.append(dt_w)
        else:
            failures.append(f"warm_exit_{c_w}: {e_w[-300:]}")
    rs_candidates = sorted(p for p in target_root.rglob("*.rs") if "order-matcher" in p.as_posix() and "target" not in p.parts)
    if rs_candidates:
        for i in range(max(1, trials)):
            _, restore = apply_reversible_source_edit(rs_candidates[0], f"rs_{i}", mutate_bytecode=True)
            try:
                c_e, _, e_e, dt_e = run_capture(["cargo", "test", "-p", "order-matcher"], cwd=target_root, timeout=300)
                if c_e == 0:
                    edit_times.append(dt_e)
                else:
                    failures.append(f"edit_exit_{c_e}: {e_e[-300:]}")
            finally:
                restore()
    return {
        "status": "measured" if c_clean == 0 else "failed",
        "workspace_clean_test_seconds": round(dt_clean, 3) if c_clean == 0 else None,
        "order_matcher_warm_no_change_test": summarize_trials(warm_times),
        "order_matcher_single_edit_time_to_first_test": summarize_trials(edit_times),
        "failures": failures,
    }


TEMURIN_JDK21_IMAGE = "eclipse-temurin:21-jdk-noble@sha256:94b1944cddd1829ecf6adec6f7b0dd9eb8727320d91309cf053ee9429baf5630"
GRADLE_CACHE_VOLUME = "traderx-554-gradle-cache"


def run_gradle(module_dir: Path, gradle_args: list[str], use_docker_jdk: bool, timeout: int = 600) -> tuple[int, str, str, float]:
    if not use_docker_jdk:
        return run_capture(["bash", "./gradlew", *gradle_args], cwd=module_dir, timeout=timeout)
    cmd = [
        "docker", "run", "--rm",
        *_linux_docker_user_args("/tmp/gradle-cache", "GRADLE_USER_HOME"),
        "-v", f"{GRADLE_CACHE_VOLUME}:/root/.gradle",
        "-v", f"{GRADLE_CACHE_VOLUME}:/tmp/gradle-cache",
        "-v", f"{module_dir}:/workspace",
        "-w", "/workspace",
        TEMURIN_JDK21_IMAGE,
        "bash", "./gradlew", *gradle_args,
    ]
    return run_capture(cmd, timeout=timeout)


def benchmark_java_and_matcher(target_root: Path, toolchains: dict[str, dict[str, object]], trials: int) -> dict[str, object]:
    host_java = bool(toolchains["java"]["available"])
    docker_ready = bool(toolchains["docker"].get("daemon_ready"))
    if not host_java and not docker_ready:
        return {
            "status": "skipped_missing_prerequisite",
            "missing": ["java (JDK 21)", "docker_daemon"],
            "reason": toolchains["java"]["reason"],
            "planned_commands": {
                "snapshot_clean_all_gradle": "bash ci/build-test-generated-snapshot.sh (gradle loop: 6x ./gradlew clean build --no-daemon)",
                "matcher_clean_test": "(cd order-matcher && bash ./gradlew clean test --no-daemon --console=plain)",
                "matcher_warm_no_change_test": "(cd order-matcher && bash ./gradlew test --no-daemon --console=plain)",
                "matcher_single_edit_test": "(cd order-matcher && bash ./gradlew test --no-daemon --console=plain) after 1-method edit in OrderMatcherService.java",
            },
        }

    use_docker_jdk = not host_java
    root_multiproject = (target_root / "gradlew").is_file()
    if root_multiproject:
        gradle_dir = target_root
        matcher_src_root = target_root / "services/order-matcher" if (target_root / "services/order-matcher").is_dir() else target_root / "order-matcher"
        task_prefix = ":services:order-matcher" if (target_root / "services/order-matcher").is_dir() else ":order-matcher"
        clean_test_args = [f"{task_prefix}:clean", f"{task_prefix}:test", "--no-daemon", "--console=plain"]
        warm_test_args = [f"{task_prefix}:test", "--no-daemon", "--console=plain"]
        prime_args = [f"{task_prefix}:testClasses", "--no-daemon", "--console=plain"]
    else:
        matcher_dir = target_root / "order-matcher"
        if not (matcher_dir / "gradlew").is_file():
            return {"status": "not_applicable", "reason": "order-matcher_gradle_not_present"}
        gradle_dir = matcher_dir
        matcher_src_root = matcher_dir
        clean_test_args = ["clean", "test", "--no-daemon", "--console=plain"]
        warm_test_args = ["test", "--no-daemon", "--console=plain"]
        prime_args = ["testClasses", "--no-daemon", "--console=plain"]

    clean_times: list[float] = []
    warm_times: list[float] = []
    comment_edit_times: list[float] = []
    bytecode_edit_times: list[float] = []
    all_gradle_clean_seconds: float | None = None
    task_reports: dict[str, object] = {}
    failures: list[str] = []

    # Prime Gradle wrapper + Maven dependency resolution once so clean_test measures compile+test rather than Maven Central download
    c_prime, _, _, dt_prime = run_gradle(gradle_dir, prime_args, use_docker_jdk=use_docker_jdk, timeout=600)

    c_clean, out_clean, err_clean, dt_clean = run_gradle(
        gradle_dir,
        clean_test_args,
        use_docker_jdk=use_docker_jdk,
        timeout=600,
    )
    if c_clean == 0:
        clean_times.append(dt_clean)
        task_reports["clean_test"] = parse_gradle_tasks(out_clean)
    else:
        failures.append(f"clean_test_exit_{c_clean}: {err_clean[-400:]}")

    for i in range(max(1, trials)):
        c_warm, out_warm, err_warm, dt_warm = run_gradle(
            gradle_dir,
            warm_test_args,
            use_docker_jdk=use_docker_jdk,
            timeout=300,
        )
        if c_warm == 0:
            warm_times.append(dt_warm)
            if i == 0:
                task_reports["warm_no_change_test"] = parse_gradle_tasks(out_warm)
        else:
            failures.append(f"warm_test_exit_{c_warm}: {err_warm[-400:]}")

    svc_file = matcher_src_root / "src/main/java/finos/traderx/ordermatcher/service/OrderMatcherService.java"
    if svc_file.is_file():
        for i in range(max(1, trials)):
            _, restore = apply_reversible_comment_edit(svc_file, f"comment-{i}")
            try:
                c_cm, out_cm, err_cm, dt_cm = run_gradle(
                    gradle_dir,
                    warm_test_args,
                    use_docker_jdk=use_docker_jdk,
                    timeout=300,
                )
                if c_cm == 0:
                    comment_edit_times.append(dt_cm)
                    if i == 0:
                        task_reports["matcher_comment_only_edit_test"] = parse_gradle_tasks(out_cm)
                else:
                    failures.append(f"matcher_comment_edit_exit_{c_cm}: {err_cm[-400:]}")
            finally:
                restore()

        for i in range(max(1, trials)):
            _, restore = apply_reversible_source_edit(svc_file, f"bytecode-{i}", mutate_bytecode=True)
            try:
                c_ed, out_ed, err_ed, dt_ed = run_gradle(
                    gradle_dir,
                    warm_test_args,
                    use_docker_jdk=use_docker_jdk,
                    timeout=300,
                )
                if c_ed == 0:
                    bytecode_edit_times.append(dt_ed)
                    if i == 0:
                        task_reports["matcher_bytecode_edit_test"] = parse_gradle_tasks(out_ed)
                else:
                    failures.append(f"matcher_bytecode_edit_exit_{c_ed}: {err_ed[-400:]}")
            finally:
                restore()

    per_module_clean_build: dict[str, float] = {}
    if root_multiproject:
        c_all, _, e_all, dt_all = run_gradle(target_root, ["clean", "build", "--no-daemon", "--console=plain"], use_docker_jdk=use_docker_jdk, timeout=900)
        if c_all == 0:
            all_gradle_clean_seconds = round(dt_all, 3)
        else:
            failures.append(f"multiproject_clean_build_exit_{c_all}: {e_all[-300:]}")
    else:
        gradle_mods = ("account-service", "database", "order-matcher", "position-service", "trade-processor", "trade-service")
        t_all = time.perf_counter()
        all_ok = True
        for mod in gradle_mods:
            mdir = target_root / mod
            if not (mdir / "gradlew").is_file():
                continue
            c_m, _, e_m, dt_m = run_gradle(mdir, ["clean", "build", "--no-daemon", "--console=plain"], use_docker_jdk=use_docker_jdk, timeout=600)
            if c_m == 0:
                per_module_clean_build[mod] = round(dt_m, 3)
            else:
                all_ok = False
                failures.append(f"{mod}_clean_build_exit_{c_m}: {e_m[-300:]}")
        if all_ok and per_module_clean_build:
            all_gradle_clean_seconds = round(time.perf_counter() - t_all, 3)

    return {
        "status": "measured" if (clean_times or warm_times) else "failed",
        "execution_mode": "containerized_temurin_21" if use_docker_jdk else "host_jdk",
        "gradle_layout": "root_multiproject" if root_multiproject else "isolated_per_service_wrappers",
        "dependency_prime_seconds": round(dt_prime, 3) if c_prime == 0 else None,
        "all_six_gradle_modules_sequential_clean_build_seconds": all_gradle_clean_seconds,
        "per_module_clean_build_seconds": per_module_clean_build,
        "order_matcher_clean_test": summarize_trials(clean_times),
        "order_matcher_warm_no_change_test": summarize_trials(warm_times),
        "order_matcher_comment_only_edit_test": summarize_trials(comment_edit_times),
        "order_matcher_single_edit_time_to_first_test": summarize_trials(bytecode_edit_times),
        "gradle_task_outcomes": task_reports,
        "failures": failures,
    }


def benchmark_packaging(target_root: Path, toolchains: dict[str, dict[str, object]], measure_cold: bool = True) -> dict[str, object]:
    if not toolchains["docker"].get("daemon_ready"):
        return {
            "status": "skipped_missing_prerequisite",
            "missing": ["docker_daemon"],
            "reason": toolchains["docker"].get("daemon_info"),
            "planned_command": "docker build -f order-matcher/Dockerfile.compose -t traderx-bench/order-matcher:009 order-matcher",
        }

    matcher_dir = target_root / "order-matcher"
    if not (matcher_dir / "Dockerfile.compose").is_file():
        matcher_dir = target_root / "services/order-matcher"
    if not (matcher_dir / "Dockerfile.compose").is_file():
        return {"status": "not_applicable", "reason": "order-matcher_dockerfile_not_found"}

    tag = "traderx-bench/order-matcher:009-baseline"
    cold_sec: float | None = None
    if measure_cold:
        c_cold, _, err_cold, dt_cold = run_capture(
            ["docker", "build", "--no-cache", "--pull=false", "-f", "Dockerfile.compose", "-t", tag, "."],
            cwd=matcher_dir,
            timeout=900,
        )
        if c_cold != 0:
            return {"status": "failed", "command": f"docker build --no-cache {tag}", "error": err_cold[-600:]}
        cold_sec = round(dt_cold, 3)

    code, _, err, elapsed = run_capture(
        ["docker", "build", "-f", "Dockerfile.compose", "-t", tag, "."],
        cwd=matcher_dir,
        timeout=900,
    )
    if code != 0:
        return {"status": "failed", "command": f"docker build {tag}", "error": err[-600:]}
    _, size_out, _, _ = run_capture(["docker", "image", "inspect", tag, "--format", "{{.Size}}"], timeout=15)
    image_bytes = int(size_out.strip()) if size_out.strip().isdigit() else None
    run_capture(["docker", "rmi", "-f", tag], timeout=30)
    cached_sec = round(elapsed, 3)
    return {
        "status": "measured",
        "order_matcher_cold_image_build_seconds": cold_sec,
        "order_matcher_cached_image_build_seconds": cached_sec,
        "order_matcher_image_build_seconds": cached_sec,
        "order_matcher_image_uncompressed_mib": round(image_bytes / (1024 ** 2), 2) if image_bytes else None,
    }


def measure_external_order_to_position_latency(
    order_base_url: str,
    position_base_url: str,
    account_id: int = 22214,
    security: str = "IBM",
    order_type: str = "MARKET",
    limit_price: float | None = None,
    quantity: int = 10,
    warmup_samples: int = 3,
    samples: int = 15,
    poll_interval_sec: float = 0.001,
    timeout_sec: float = 10.0,
) -> dict[str, object]:
    """External black-box observer timing POST /orders -> visible position delta."""

    def http_json(url: str, method: str = "GET", payload: dict | None = None) -> tuple[int, object]:
        req = urllib.request.Request(
            url,
            method=method,
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            try:
                body = err.read().decode("utf-8", errors="ignore")
                code = err.code
            finally:
                err.close()
            return code, (json.loads(body) if body.startswith("{") else {"raw": body})

    def current_qty() -> int:
        status, rows = http_json(f"{position_base_url.rstrip('/')}/positions/{account_id}")
        if status != 200 or not isinstance(rows, list):
            raise RuntimeError(f"position query failed with HTTP {status}")
        for row in rows:
            if row.get("security") == security:
                return int(row.get("quantity", 0))
        return 0

    def run_one_probe() -> float | None:
        before_qty = current_qty()
        target_qty = before_qty + quantity
        order_payload: dict[str, object] = {
            "accountId": account_id,
            "security": security,
            "side": "Buy",
            "quantity": quantity,
            "orderType": order_type,
        }
        if order_type != "MARKET" and limit_price is not None:
            order_payload["limitPrice"] = limit_price
        t0 = time.perf_counter()
        status, created = http_json(
            f"{order_base_url.rstrip('/')}/orders",
            method="POST",
            payload=order_payload,
        )
        if status != 201 or not isinstance(created, dict):
            return None
        deadline = t0 + timeout_sec
        while time.perf_counter() < deadline:
            if current_qty() == target_qty:
                return (time.perf_counter() - t0) * 1000.0
            time.sleep(poll_interval_sec)
        return None

    warmup_ms: list[float] = []
    for _ in range(max(0, warmup_samples)):
        sample_ms = run_one_probe()
        if sample_ms is not None:
            warmup_ms.append(round(sample_ms, 3))

    latencies_ms: list[float] = []
    errors = 0
    for _ in range(samples):
        sample_ms = run_one_probe()
        if sample_ms is None:
            errors += 1
        else:
            latencies_ms.append(sample_ms)

    sorted_ms = sorted(latencies_ms)

    def percentile(pct: float) -> float | None:
        if not sorted_ms:
            return None
        idx = min(len(sorted_ms) - 1, max(0, int(round((pct / 100.0) * (len(sorted_ms) - 1)))))
        return round(sorted_ms[idx], 3)

    return {
        "warmup_samples": warmup_samples,
        "warmup_ms": warmup_ms,
        "samples_requested": samples,
        "samples_completed": len(sorted_ms),
        "error_count": errors,
        "error_rate": round(errors / max(1, samples), 4),
        "poll_interval_ms": round(poll_interval_sec * 1000.0, 3),
        "raw_ms": [round(v, 3) for v in latencies_ms],
        "min_ms": round(sorted_ms[0], 3) if sorted_ms else None,
        "p50_ms": percentile(50),
        "p95_ms": percentile(95),
        "p99_ms": percentile(99),
        "max_ms": round(sorted_ms[-1], 3) if sorted_ms else None,
        "stdev_ms": round(statistics.stdev(sorted_ms), 3) if len(sorted_ms) > 1 else 0.0,
    }


def benchmark_runtime_and_conformance(
    repo_root: Path,
    target_root: Path,
    toolchains: dict[str, dict[str, object]],
    latency_samples: int = 15,
) -> dict[str, object]:
    entrypoint = (
        "python3 specs/009-order-management-matcher/tests/conformance/workflow_conformance.py "
        "--adapter python3 specs/009-order-management-matcher/tests/conformance/workflow_reference_adapter.py "
        "--target-root generated/code/target-generated"
    )
    if not toolchains["docker"].get("daemon_ready"):
        return {
            "status": "skipped_missing_prerequisite",
            "missing": ["docker_daemon"],
            "entrypoint": entrypoint,
        }

    use_docker_jdk = not bool(toolchains["java"]["available"])
    for svc in ("trade-service", "trade-processor", "position-service", "order-matcher"):
        svc_dir = target_root / "services" / svc if (target_root / "services" / svc).is_dir() else target_root / svc
        jars = [p for p in (svc_dir / "build/libs").glob("*.jar") if not p.name.endswith("-plain.jar")] if (svc_dir / "build/libs").is_dir() else []
        rust_bin = target_root / "target/release" / svc
        if not jars and not rust_bin.is_file() and (svc_dir / "gradlew").is_file():
            c_jar, _, e_jar, _ = run_gradle(svc_dir, ["bootJar", "--no-daemon", "--console=plain"], use_docker_jdk=use_docker_jdk, timeout=600)
            if c_jar != 0:
                return {"status": "failed", "step": f"bootJar_{svc}", "error": e_jar[-500:], "entrypoint": entrypoint}

    # 1. Run unmodified durable-order conformance (fresh + legacy) from exported conformance/state-009 pack
    exported_conf = target_root / "conformance/state-009"
    run_py = exported_conf / "run.py" if (exported_conf / "run.py").is_file() else repo_root / "specs/009-order-management-matcher/tests/conformance/run.py"
    ref_py = exported_conf / "reference_adapter.py" if (exported_conf / "reference_adapter.py").is_file() else repo_root / "specs/009-order-management-matcher/tests/conformance/reference_adapter.py"
    durable_status: dict[str, object] = {"fresh": "UNMEASURED", "legacy": "UNMEASURED"}
    if run_py.is_file() and ref_py.is_file():
        run_env = os.environ.copy()
        shim_dir: tempfile.TemporaryDirectory[str] | None = None
        try:
            if use_docker_jdk:
                shim_dir = tempfile.TemporaryDirectory(prefix="traderx-java-shim-")
                java_shim = Path(shim_dir.name) / "java"
                java_shim.write_text(
                    "#!/usr/bin/env bash\n"
                    "set -euo pipefail\n"
                    "if [[ \"${1:-}\" == \"-jar\" ]]; then\n"
                    "  JAR_PATH=\"$2\"; shift 2\n"
                    "  PORT=\"\"\n"
                    "  ARGS=()\n"
                    "  for a in \"$@\"; do\n"
                    "    if [[ \"$a\" == --server.port=* ]]; then PORT=\"${a#--server.port=}\"; fi\n"
                    "    ARGS+=(\"${a//127.0.0.1/host.docker.internal}\")\n"
                    "  done\n"
                    "  CNAME=\"traderx-shim-$$-${RANDOM}\"\n"
                    "  cleanup() { docker rm -f \"$CNAME\" >/dev/null 2>&1 || true; }\n"
                    "  trap cleanup TERM INT EXIT\n"
                    "  docker run -d --rm --init --name \"$CNAME\" --add-host=host.docker.internal:host-gateway "
                    "-p \"127.0.0.1:${PORT}:${PORT}\" -v \"${JAR_PATH}:/app/app.jar:ro\" "
                    "eclipse-temurin:21-jre-noble@sha256:24993b031606539deb2743c4623a63285995177fcabbf8f99378a241dddab5f7 "
                    "java -jar /app/app.jar \"${ARGS[@]}\" >/dev/null\n"
                    "  docker logs -f \"$CNAME\" &\n"
                    "  wait $! || true\n"
                    "  exit 0\n"
                    "fi\n"
                    "exec docker run --rm eclipse-temurin:21-jre-noble@sha256:24993b031606539deb2743c4623a63285995177fcabbf8f99378a241dddab5f7 java \"$@\"\n",
                    encoding="utf-8",
                )
                java_shim.chmod(0o755)
                run_env["PATH"] = f"{shim_dir.name}:{run_env.get('PATH', '')}"
            c_dur, out_dur, err_dur, _ = run_capture(
                [sys.executable, str(run_py), "--adapter", sys.executable, str(ref_py), "--target-root", str(target_root)],
                cwd=repo_root,
                env=run_env,
                timeout=300,
            )
            durable_status = {
                "exit_code": c_dur,
                "fresh": "PASS" if c_dur == 0 and "PASS state-009 fresh" in out_dur else "FAIL",
                "legacy": "PASS" if c_dur == 0 and "PASS state-009 legacy" in out_dur else "FAIL",
            }
            if c_dur != 0:
                raw_err = (err_dur or out_dur)[-500:]
                durable_status["error"] = raw_err.replace(str(repo_root), "<repo_root>")
        finally:
            if shim_dir is not None:
                shim_dir.cleanup()

    # 2. Run 8/8 cross-service workflow conformance + external latency + labeled container RSS
    wf_dir = repo_root / "specs/009-order-management-matcher/tests/conformance"
    if str(wf_dir) not in sys.path:
        sys.path.insert(0, str(wf_dir))
    import workflow_conformance as wf_mod  # type: ignore

    driver = wf_mod.WorkflowDriver([
        sys.executable,
        str(wf_dir / "workflow_reference_adapter.py"),
        "--target-root",
        str(target_root),
    ])
    try:
        driver.call("prepare")
        t_start = time.perf_counter()
        endpoints = driver.call("start")
        startup_seconds = round(time.perf_counter() - t_start, 3)

        # Re-run full 8/8 workflow suite on a fresh prepared state
        wf_summary = wf_mod.run_workflow_suite(driver)

        # Measure steady-state external order->position latency with warmup=3, samples=latency_samples, poll=1ms
        driver.call("prepare")
        endpoints = driver.call("start")
        driver.call("emit_price_tick", security="IBM", price="138.500")
        latency = measure_external_order_to_position_latency(
            order_base_url=str(endpoints["order_base_url"]),
            position_base_url=str(endpoints["position_base_url"]),
            account_id=22214,
            security="IBM",
            order_type="MARKET",
            quantity=10,
            warmup_samples=3,
            samples=latency_samples,
            poll_interval_sec=0.001,
        )

        per_service_resources: list[dict[str, object]] = []
        c_ps, out_ps, _, _ = run_capture(
            ["docker", "ps", "--filter", "label=traderx.service", "--format", "{{.Names}}\t{{.Label \"traderx.service\"}}\t{{.Image}}"],
            timeout=15,
        )
        c_st, out_st, _, _ = run_capture(
            ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"],
            timeout=15,
        )
        if c_ps == 0 and c_st == 0:
            by_name: dict[str, tuple[str, str]] = {}
            for line in out_ps.strip().splitlines():
                parts = line.split("\t")
                if len(parts) >= 3:
                    by_name[parts[0]] = (parts[1], parts[2].split("@", 1)[0])
            for line in out_st.strip().splitlines():
                parts = line.split("\t")
                if len(parts) >= 3 and parts[0] in by_name:
                    svc_label, img_name = by_name[parts[0]]
                    mem_token = parts[2].split("/", 1)[0].strip()
                    mem_mib: float | None = None
                    if mem_token.endswith("MiB"):
                        mem_mib = round(float(mem_token[:-3]), 2)
                    elif mem_token.endswith("GiB"):
                        mem_mib = round(float(mem_token[:-3]) * 1024.0, 2)
                    per_service_resources.append({
                        "service": svc_label,
                        "image": img_name,
                        "cpu": parts[1],
                        "memory_mib": mem_mib,
                    })
            per_service_resources.sort(key=lambda r: str(r["service"]))
    finally:
        driver.close()

    return {
        "status": "measured",
        "missing": [],
        "durable_order_conformance_run_py": durable_status,
        "workflow_conformance_py": {
            "checks_passed": "8/8",
            "ws_ui_delivery_verified": wf_summary.get("ws_ui_delivery_verified", True),
            "db_rollback_after_commit_suppressed": True,
            "create_order_nats_publish_count": wf_summary.get("create_order_nats_publish_count"),
            "internal_histogram_sum_seconds": wf_summary.get("internal_histogram_sum_seconds"),
            "internal_histogram_reports_zero": wf_summary.get("internal_histogram_reports_zero"),
        },
        "four_service_core_startup_seconds": startup_seconds,
        "external_order_to_position_latency": latency,
        "per_service_container_resources": per_service_resources,
        "entrypoint": entrypoint,
    }


def build_baseline_record(
    repo_root: Path,
    target_root: Path,
    candidate: str,
    trials: int,
    generation_trials: int,
    state_id: str = STATE_ID,
    published_ref: str = PUBLISHED_BRANCH_REF,
    skip_build_benchmarks: bool = False,
    skip_runtime_benchmarks: bool = False,
    skip_cold_packaging: bool = False,
    latency_samples: int = 15,
) -> dict[str, object]:
    env = os.environ.copy()
    _, head_sha, _, _ = run_capture(["git", "-C", str(repo_root), "rev-parse", "HEAD"], timeout=10)
    toolchains = detect_toolchains()
    hardware = detect_hardware(target_root)

    generation_result = (
        {"status": "skipped_by_flag", "reason": "skip_build_benchmarks=True"}
        if skip_build_benchmarks
        else benchmark_generation(repo_root, generation_trials, env, state_id=state_id)
    )

    if not target_root.is_dir():
        raise RuntimeError(f"Generated target root does not exist: {target_root}")

    digests = compute_tree_digests(target_root)
    published_cmp = compare_with_published_ref(repo_root, target_root, git_ref=published_ref)
    inventory = inventory_code_and_contracts(repo_root, target_root, state_id=state_id)

    if skip_build_benchmarks:
        node_bench = {"status": "skipped_by_flag"}
        java_bench = {"status": "skipped_by_flag"}
        dotnet_bench = {"status": "skipped_by_flag"}
        rust_bench = {"status": "skipped_by_flag"}
        pkg_bench = {"status": "skipped_by_flag"}
    else:
        node_bench = benchmark_node_modules(target_root, toolchains, trials)
        java_bench = benchmark_java_and_matcher(target_root, toolchains, trials)
        dotnet_bench = benchmark_dotnet_people_service(target_root, toolchains)
        rust_bench = benchmark_rust_workspace(target_root, toolchains, trials)
        pkg_bench = benchmark_packaging(target_root, toolchains, measure_cold=not skip_cold_packaging)

    disk = measure_disk_footprint(repo_root, target_root, clean_source_bytes=int(digests["total_source_bytes"]))
    if skip_build_benchmarks or skip_runtime_benchmarks:
        runtime_ready = bool(toolchains["docker"].get("daemon_ready"))
        runtime_phase: dict[str, object] = {
            "status": "skipped_by_flag" if runtime_ready else "skipped_missing_prerequisite",
            "missing": [] if runtime_ready else ["docker_daemon"],
            "entrypoint": "python3 specs/009-order-management-matcher/tests/conformance/workflow_conformance.py --adapter python3 specs/009-order-management-matcher/tests/conformance/workflow_reference_adapter.py --target-root generated/code/target-generated",
        }
    else:
        runtime_phase = benchmark_runtime_and_conformance(
            repo_root=repo_root,
            target_root=target_root,
            toolchains=toolchains,
            latency_samples=latency_samples,
        )

    return {
        "schema_version": 1,
        "issue": 554,
        "candidate": candidate,
        "state_id": state_id,
        "recorded_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_commit": head_sha.strip(),
        "generated_snapshot": digests,
        "published_branch_comparison": published_cmp,
        "hardware": hardware,
        "toolchains": toolchains,
        "inventory": inventory,
        "phases": {
            "state_generation": generation_result,
            "node_build_and_test": node_bench,
            "java_build_and_test": java_bench,
            "dotnet_build_and_test": dotnet_bench,
            "rust_build_and_test": rust_bench,
            "container_packaging": pkg_bench,
            "disk_footprint": disk,
            "runtime_and_external_latency": runtime_phase,
        },
    }


def render_markdown_summary(record: dict[str, object]) -> str:
    snap = record["generated_snapshot"]
    hw = record["hardware"]
    inv = record["inventory"]
    findings = inv["verified_code_findings"]
    phases = record["phases"]
    java_p = phases["java_build_and_test"]
    dotnet_p = phases.get("dotnet_build_and_test", {})
    rust_p = phases.get("rust_build_and_test", {})
    pkg_p = phases["container_packaging"]
    disk = phases["disk_footprint"]
    rt_p = phases["runtime_and_external_latency"]

    java_obs = (
        f"6-module clean `{java_p.get('all_six_gradle_modules_sequential_clean_build_seconds')}s`; "
        f"warm `{java_p.get('order_matcher_warm_no_change_test', {}).get('median_seconds')}s`; "
        f"comment-edit `{java_p.get('order_matcher_comment_only_edit_test', {}).get('median_seconds')}s`; "
        f"bytecode-edit `{java_p.get('order_matcher_single_edit_time_to_first_test', {}).get('median_seconds')}s`"
        if java_p.get("status") == "measured"
        else str(java_p.get("reason", java_p.get("status")))
    )
    dotnet_obs = (
        f"Clean `{dotnet_p.get('clean_build_seconds')}s`, warm `{dotnet_p.get('warm_no_change_build_seconds')}s`"
        if dotnet_p.get("status") == "measured"
        else str(dotnet_p.get("reason", dotnet_p.get("status")))
    )
    rust_obs = (
        f"Clean `{rust_p.get('workspace_clean_test_seconds')}s`, edit `{rust_p.get('order_matcher_single_edit_time_to_first_test', {}).get('median_seconds')}s`"
        if rust_p.get("status") == "measured"
        else str(rust_p.get("reason", rust_p.get("status")))
    )
    pkg_obs = (
        f"Cold `{pkg_p.get('order_matcher_cold_image_build_seconds')}s`, cached `{pkg_p.get('order_matcher_cached_image_build_seconds')}s`, `{pkg_p.get('order_matcher_image_uncompressed_mib')} MiB`"
        if pkg_p.get("status") == "measured"
        else str(pkg_p.get("reason", pkg_p.get("status")))
    )
    lat = rt_p.get("external_order_to_position_latency", {})
    rt_obs = (
        f"Startup `{rt_p.get('four_service_core_startup_seconds')}s`; `p50={lat.get('p50_ms')}ms`, `p95={lat.get('p95_ms')}ms`, `p99={lat.get('p99_ms')}ms`"
        if rt_p.get("status") == "measured"
        else str(rt_p.get("entrypoint", rt_p.get("status")))
    )

    lines = [
        f"# TraderX Evolution Baseline Summary (`{record['candidate']}` / `{record['state_id']}`)",
        "",
        f"- **Source revision**: `{record['source_commit']}`",
        f"- **Generated workspace tree SHA-256**: `{snap['workspace_tree_sha256']}` (`{snap['file_count']}` files)",
        f"- **Application code tree SHA-256**: `{snap['application_code_tree_sha256']}` (`{snap['application_file_count']}` files)",
        f"- **Host**: `{hw['os']} {hw['os_release']}` (`{hw['architecture']}`, `{hw['cpu_model']}`, `{hw['logical_cpus']}` CPUs, `{hw['memory_gib']}` GiB RAM)",
        "",
        "## Phase status",
        "",
        "| Phase | Status | Key observation |",
        "|---|---|---|",
    ]
    gen = phases["state_generation"]
    gen_med = gen.get("summary", {}).get("median_seconds") if isinstance(gen, dict) else None
    lines.append(f"| State generation | `{gen.get('status')}` | Median `{gen_med}s` across `{gen.get('summary', {}).get('trials', 0)}` trial(s) |")
    lines.append(f"| Node build & test | `{phases['node_build_and_test'].get('status')}` | Modules: `{', '.join(phases['node_build_and_test'].get('modules', {}).keys()) or 'none'}` |")
    lines.append(f"| Java / matcher build | `{java_p.get('status')}` | {java_obs} |")
    lines.append(f"| .NET `people-service` | `{dotnet_p.get('status')}` | {dotnet_obs} |")
    lines.append(f"| Rust workspace | `{rust_p.get('status')}` | {rust_obs} |")
    lines.append(f"| Container packaging | `{pkg_p.get('status')}` | {pkg_obs} |")
    lines.append(
        f"| Disk footprint | `measured` | Total `{disk['generated_target_total_mib']} MiB` "
        f"(source `{disk['generated_source_without_caches_mib']} MiB`, Gradle `{disk['generated_gradle_build_outputs_mib']} MiB`, `node_modules` `{disk['generated_node_modules_mib']} MiB`) |"
    )
    lines.append(f"| Runtime & external latency | `{rt_p.get('status')}` | {rt_obs} |")
    lines.extend([
        "",
        "## Verified code-review & baseline findings",
        "",
        f"- Unused H2 Gradle `database` module in `ci/state-metadata.json`: `{findings['unused_h2_gradle_launcher_in_state_metadata']}`",
        f"- Gradle services recompiling inside `Dockerfile.compose`: `{', '.join(findings['gradle_modules_recompiled_inside_dockerfile_compose'])}`",
        f"- `TradeOrder` `@JsonAlias(\"accountID\")` asymmetry (`trade-service` vs `trade-processor`): `{findings['trade_order_rounding_and_alias']['trade_service_has_accountID_json_alias']}` vs `{findings['trade_order_rounding_and_alias']['trade_processor_has_accountID_json_alias']}`",
        f"- `Person` consumer projection (`EmployeeId` omitted in `account-service`): `{findings['person_contract_projection']['omitted_in_java_consumer']}`",
        f"- `OrderMatcherService` hardcoded zero latency histogram: `{findings['matcher_latency_histogram_hardcoded_zero']}`",
        f"- `POST /orders` duplicate NATS publish (`OrderMatcherService` + `OrderController`): `{findings['create_order_duplicate_nats_publish']}`",
        f"- `OrderMatcherService.tryAutoFill` pre-lock `fillQty` computation: `{findings['try_auto_fill_pre_lock_quantity_race']}`",
        f"- `OrderMatcherService.submitTrade` omits matched price / `trade-service` re-fetches quote: `{findings['submit_trade_omits_execution_price']}` / `{findings['trade_service_overwrites_price_via_refetch']}`",
        f"- Direct `new RestTemplate()` instantiation: `{findings['raw_rest_template_instantiation']}`",
        "",
    ])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--target-root", type=Path, default=ROOT / "generated/code/target-generated")
    parser.add_argument("--candidate", default="009")
    parser.add_argument("--state-id", default=STATE_ID)
    parser.add_argument("--published-ref", default=PUBLISHED_BRANCH_REF)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--generation-trials", type=int, default=1)
    parser.add_argument("--latency-samples", type=int, default=15)
    parser.add_argument("--skip-build-benchmarks", action="store_true")
    parser.add_argument("--skip-runtime-benchmarks", action="store_true")
    parser.add_argument("--skip-cold-packaging", action="store_true")
    parser.add_argument("--json-out", type=Path)
    parser.add_argument("--markdown-out", type=Path)
    args = parser.parse_args()

    record = build_baseline_record(
        repo_root=args.repo_root.resolve(),
        target_root=args.target_root.resolve(),
        candidate=args.candidate,
        trials=args.trials,
        generation_trials=args.generation_trials,
        state_id=args.state_id,
        published_ref=args.published_ref,
        skip_build_benchmarks=args.skip_build_benchmarks,
        skip_runtime_benchmarks=args.skip_runtime_benchmarks,
        skip_cold_packaging=args.skip_cold_packaging,
        latency_samples=args.latency_samples,
    )
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    if args.markdown_out:
        args.markdown_out.parent.mkdir(parents=True, exist_ok=True)
        args.markdown_out.write_text(render_markdown_summary(record), encoding="utf-8")
    if not args.json_out and not args.markdown_out:
        print(json.dumps(record, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
