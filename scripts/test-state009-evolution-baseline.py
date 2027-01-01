#!/usr/bin/env python3
"""Regression tests for State 009 evolution baseline and workflow conformance (#554)."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
import http.client
import http.server
import json
from pathlib import Path
import signal
import socket
import sys
import tempfile
import threading
import unittest
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pipeline"))
sys.path.insert(0, str(ROOT / "specs/009-order-management-matcher/tests/conformance"))

import state009_evolution_baseline as baseline  # noqa: E402
import workflow_conformance as wf  # noqa: E402
import workflow_reference_adapter as wf_adapter  # noqa: E402


def round_price(val: object, mode: str = ROUND_HALF_UP) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.001"), rounding=mode)


class ContractSimulatorAdapter:
    """Subprocess stdio adapter speaking the real HTTP/event boundary with injectable defects."""

    def __init__(self, defect: str = "none"):
        self.defect = defect
        self.server: http.server.ThreadingHTTPServer | None = None
        self.lock = threading.Lock()
        self.reset_state()

    def reset_state(self) -> None:
        self.orders: dict[str, dict[str, object]] = {}
        self.trades: list[dict[str, object]] = []
        self.positions: dict[tuple[int, str], dict[str, object]] = {}
        self.prices: dict[str, Decimal] = {}
        self.events: list[dict[str, object]] = []
        self.ws_events: list[dict[str, object]] = []
        self.counters = {k: 0 for k in ("create", "partial_fill", "fill", "cancel", "reject", "force_fill")}
        self.reject_submissions = False
        self.valid_accounts = {22214, 11413, 42422, 52355, 62654, 10031, 44044}
        self.db_rollbacks = 0
        self.seq = 1

    def prepare(self) -> dict[str, object]:
        self.cleanup()
        self.reset_state()
        return {"contract_version": 1}

    def start(self) -> dict[str, object]:
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True
            timeout = 60

            def log_message(self, *_args: object) -> None:
                pass

            def handle(self) -> None:
                try:
                    super().handle()
                except (ConnectionResetError, BrokenPipeError, TimeoutError):
                    self.close_connection = True

            def do_GET(self) -> None:
                wf_adapter.sync_handler_connection_policy(self)
                try:
                    _ = wf_adapter.read_http_request_body(
                        self.headers, self.rfile, request_version=self.request_version
                    )
                except ValueError as err:
                    self.close_connection = True
                    self._json(400, {"error": str(err)})
                    return
                path = self.path.split("?", 1)[0]
                if path == "/metrics":
                    lines = [
                        "# TYPE traderx_order_events_total counter",
                        *[f'traderx_order_events_total{{event="{k}"}} {v}' for k, v in outer.counters.items()],
                        "traderx_messagebus_connected 1.0",
                        "traderx_order_match_latency_seconds_sum 0",
                    ]
                    raw = ("\n".join(lines) + "\n").encode("utf-8")
                    self._send_bytes(200, "text/plain", raw)
                    return
                if path.startswith("/orders/"):
                    oid = path.rsplit("/", 1)[-1]
                    with outer.lock:
                        order = outer.orders.get(oid)
                    if not order:
                        self._json(404, {"error": "order not found"})
                    else:
                        self._json(200, order)
                    return
                if path.startswith("/positions/"):
                    raw_acc = path.rsplit("/", 1)[-1]
                    if not raw_acc.isascii() or not raw_acc.isdigit():
                        self._json(400, {"error": "invalid account id"})
                        return
                    acc = int(raw_acc)
                    with outer.lock:
                        rows = [p for (a, _), p in outer.positions.items() if a == acc]
                    self._json(200, rows)
                    return
                if path.startswith("/trades/"):
                    raw_acc = path.rsplit("/", 1)[-1]
                    if not raw_acc.isascii() or not raw_acc.isdigit():
                        self._json(400, {"error": "invalid account id"})
                        return
                    acc = int(raw_acc)
                    with outer.lock:
                        rows = [t for t in outer.trades if t["accountId"] == acc]
                    self._json(200, rows)
                    return
                self._json(404, {"error": "not found"})

            def do_POST(self) -> None:
                wf_adapter.sync_handler_connection_policy(self)
                try:
                    raw_body = wf_adapter.read_http_request_body(
                        self.headers, self.rfile, request_version=self.request_version
                    )
                    body = json.loads(raw_body.decode("utf-8") or "{}")
                    if not isinstance(body, dict):
                        raise ValueError("expected JSON object body")
                except (ValueError, UnicodeDecodeError) as err:
                    self.close_connection = True
                    self._json(400, {"error": str(err)})
                    return
                path = self.path.split("?", 1)[0]

                if path == "/orders":
                    status, payload = outer.create_order(body)
                    self._json(status, payload)
                    return
                if path.endswith("/cancel") and path.startswith("/orders/"):
                    oid = path.split("/")[2]
                    status, payload = outer.cancel_order(oid)
                    self._json(status, payload)
                    return
                if path.endswith("/force-fill") and path.startswith("/orders/"):
                    oid = path.split("/")[2]
                    status, payload = outer.force_fill(oid)
                    self._json(status, payload)
                    return
                if path == "/trade/":
                    status, payload = outer.submit_trade(body)
                    self._json(status, payload)
                    return
                self._json(404, {"error": "not found"})

            def _send_bytes(self, code: int, content_type: str, raw: bytes) -> None:
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(raw)))
                if self.close_connection:
                    self.send_header("Connection", "close")
                elif self.request_version == "HTTP/1.0":
                    self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(raw)

            def _json(self, code: int, obj: object) -> None:
                self._send_bytes(code, "application/json", json.dumps(obj).encode("utf-8"))

        self.server = wf_adapter.GatewayHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        base = f"http://127.0.0.1:{self.server.server_port}"
        return {"order_base_url": base, "trade_base_url": base, "position_base_url": base}

    def _publish_order(self, order: dict[str, object]) -> None:
        snap = dict(order)
        for ev in (
            {"topic": f"/accounts/{snap['accountId']}/orders", "payload": snap},
            {"topic": "/orders", "payload": snap},
        ):
            self.events.append(ev)
            if self.defect != "drop_ws_ui_events":
                self.ws_events.append(dict(ev))

    def create_order(self, req: dict[str, object]) -> tuple[int, dict[str, object]]:
        acc = req.get("accountId")
        sec = str(req.get("security", "")).strip().upper()
        side = req.get("side")
        qty = req.get("quantity")
        otype = req.get("orderType") or "LIMIT"
        lprice = req.get("limitPrice")
        if not isinstance(acc, int) or acc <= 0 or not sec or side not in {"Buy", "Sell"} or not isinstance(qty, int) or qty <= 0:
            return 400, {"error": "invalid order payload"}
        if otype != "MARKET" and (lprice is None or Decimal(str(lprice)) <= 0):
            return 400, {"error": "invalid order payload"}
        with self.lock:
            oid = f"ord-013-{self.seq:04d}"
            self.seq += 1
            order = {
                "orderId": oid,
                "accountId": acc,
                "security": sec,
                "side": side,
                "quantity": qty,
                "remainingQuantity": qty,
                "orderType": otype,
                "limitPrice": float(round_price(lprice)) if lprice is not None else None,
                "status": "NEW",
                "lastExecutionPrice": None,
                "lastFillQuantity": None,
            }
            self.orders[oid] = order
            self.counters["create"] += 1
            self._publish_order(order)
            return 201, dict(order)

    def cancel_order(self, oid: str) -> tuple[int, dict[str, object]]:
        with self.lock:
            order = self.orders.get(oid)
            if not order:
                return 404, {"error": "order not found"}
            if order["status"] in {"NEW", "PARTIALLY_FILLED"}:
                order["status"] = "CANCELED"
                if self.defect != "cancel_keeps_remaining":
                    order["remainingQuantity"] = 0
                self.counters["cancel"] += 1
                self._publish_order(order)
            return 200, dict(order)

    def force_fill(self, oid: str) -> tuple[int, dict[str, object]]:
        with self.lock:
            order = self.orders.get(oid)
            if not order:
                return 404, {"error": "order not found"}
            if order["orderType"] == "MARKET":
                return 400, {"error": "cannot force-fill market order"}
            rem = int(order["remainingQuantity"])
            if order["status"] not in {"NEW", "PARTIALLY_FILLED"} or rem <= 0:
                return 200, dict(order)
            px = self.prices.get(str(order["security"])) or Decimal(str(order["limitPrice"]))
        st, _ = self.submit_trade({
            "accountId": order["accountId"],
            "security": order["security"],
            "side": order["side"],
            "quantity": rem,
            "price": float(px),
        })
        with self.lock:
            if st != 200:
                self.counters["reject"] += 1
                return 502, {"error": "failed to submit trade for force-fill"}
            order["remainingQuantity"] = 0
            order["lastFillQuantity"] = rem
            order["lastExecutionPrice"] = float(px)
            order["status"] = "FILLED"
            self.counters["fill"] += 1
            self.counters["force_fill"] += 1
            self._publish_order(order)
            return 200, dict(order)

    def submit_trade(self, body: dict[str, object]) -> tuple[int, dict[str, object]]:
        if self.reject_submissions:
            if self.defect == "publish_before_commit_on_rollback":
                acc_leak = body.get("accountId") or body.get("accountID") or 22214
                self.events.append({"topic": f"/accounts/{acc_leak}/positions", "payload": {"phantom": True}})
            return 503, {"error": "injected downstream failure"}

        if self.defect == "drop_accountID_alias":
            acc = body.get("accountId")
        else:
            acc = body.get("accountId") if body.get("accountId") is not None else body.get("accountID")
        if acc is None:
            return 404, {"error": "accountId missing"}

        sec = str(body["security"]).upper()
        qty = int(body["quantity"])
        side = str(body["side"])
        raw_px = self.prices.get(sec, Decimal(str(body.get("price", "0"))))
        if self.defect == "truncate_rounding":
            exec_px = Decimal(str(raw_px)).quantize(Decimal("0.001"), rounding="ROUND_DOWN")
        else:
            exec_px = round_price(raw_px)

        if self.defect == "missing_trade":
            return 200, {"accountId": acc, "security": sec, "side": side, "quantity": qty, "price": float(exec_px)}

        bookings = 2 if self.defect == "duplicate_booking" else 1
        with self.lock:
            last_trade = None
            for _ in range(bookings):
                trade = {
                    "id": str(uuid.uuid4()),
                    "accountId": int(acc),
                    "security": sec,
                    "side": side,
                    "quantity": qty,
                    "price": float(exec_px),
                    "state": "Settled",
                }
                self.trades.append(trade)
                last_trade = trade
                key = (int(acc), sec)
                pos = self.positions.get(key, {"accountId": int(acc), "security": sec, "quantity": 0, "averageCostBasis": 0.0})
                old_q = int(pos["quantity"])
                old_avg = Decimal(str(pos["averageCostBasis"]))
                signed = qty if side == "Buy" else -qty
                new_q = old_q + signed
                new_notional = old_avg * Decimal(old_q) + exec_px * Decimal(signed)
                new_avg = Decimal("0.000") if new_q == 0 else (new_notional / Decimal(new_q)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                pos = {"accountId": int(acc), "security": sec, "quantity": new_q, "averageCostBasis": float(new_avg)}
                self.positions[key] = pos
                for ev in (
                    {"topic": f"/accounts/{acc}/trades", "payload": dict(trade)},
                    {"topic": f"/accounts/{acc}/positions", "payload": dict(pos)},
                ):
                    self.events.append(ev)
                    if self.defect != "drop_ws_ui_events":
                        self.ws_events.append(dict(ev))
            return 200, {"accountId": int(acc), "security": sec, "side": side, "quantity": qty, "price": float(exec_px), "id": last_trade["id"]}

    def emit_price_tick(self, security: str, price: str) -> dict[str, object]:
        sec = security.strip().upper()
        px = round_price(price)
        with self.lock:
            self.prices[sec] = Decimal(str(price))
            open_ids = [
                oid for oid, o in self.orders.items()
                if o["security"] == sec and (
                    o["status"] in {"NEW", "PARTIALLY_FILLED"}
                    or (self.defect == "cancel_keeps_remaining" and int(o["remainingQuantity"]) > 0)
                )
            ]
        for oid in open_ids:
            with self.lock:
                order = self.orders[oid]
                rem = int(order["remainingQuantity"])
                if rem <= 0:
                    continue
                if order["orderType"] != "MARKET":
                    lim = Decimal(str(order["limitPrice"]))
                    itm = (px <= lim) if order["side"] == "Buy" else (px >= lim)
                    if not itm:
                        continue
                fill_qty = rem if rem < 1000 else max(1, (rem + 1) // 2)
            st, _ = self.submit_trade({
                "accountId": order["accountId"],
                "security": sec,
                "side": order["side"],
                "quantity": fill_qty,
                "price": float(px),
            })
            with self.lock:
                if st != 200:
                    self.counters["reject"] += 1
                    continue
                new_rem = max(0, int(order["remainingQuantity"]) - fill_qty)
                order["remainingQuantity"] = new_rem
                order["lastFillQuantity"] = fill_qty
                order["lastExecutionPrice"] = float(px)
                if new_rem == 0:
                    order["status"] = "FILLED"
                    self.counters["fill"] += 1
                else:
                    order["status"] = "PARTIALLY_FILLED"
                    self.counters["partial_fill"] += 1
                self._publish_order(order)
        return {"ok": True}

    def set_trade_fault(self, reject_submissions: bool) -> dict[str, object]:
        self.reject_submissions = bool(reject_submissions)
        return {"reject_submissions": self.reject_submissions}

    def get_rollback_count(self) -> dict[str, object]:
        return {"xact_rollback": self.db_rollbacks}

    def inject_unbookable_trade(self, account_id: int, security: str, side: str, quantity: int, price: str) -> dict[str, object]:
        acc = int(account_id)
        if acc not in self.valid_accounts:
            if self.defect != "drop_unbookable_before_db":
                self.db_rollbacks += 1
            if self.defect == "publish_before_commit_on_db_rollback":
                leak = {"topic": f"/accounts/{acc}/trades", "payload": {"accountId": acc, "security": security, "phantom": True}}
                self.events.append(leak)
                self.ws_events.append(dict(leak))
            return {"injected": True}
        self.submit_trade({"accountId": acc, "security": security, "side": side, "quantity": quantity, "price": float(price)})
        return {"injected": True}

    def drain_events(self) -> dict[str, object]:
        with self.lock:
            out = list(self.events)
            ws_out = list(self.ws_events)
            self.events.clear()
            self.ws_events.clear()
            return {"events": out, "ws_events": ws_out}

    def cleanup(self) -> dict[str, object]:
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        return {}


def serve_stdio_adapter(defect: str) -> None:
    adapter = ContractSimulatorAdapter(defect=defect)
    try:
        for line in sys.stdin:
            try:
                req = json.loads(line)
                op = req.pop("operation")
                resp = getattr(adapter, op)(**req)
            except Exception as exc:
                resp = {"error": str(exc)}
            print(json.dumps(resp), flush=True)
    finally:
        adapter.cleanup()


class BaselineInventoryTests(unittest.TestCase):
    def test_gradle_task_parser_and_reversible_edit_guard(self) -> None:
        sample = "\n".join([
            "> Task :compileJava",
            "> Task :processResources UP-TO-DATE",
            "> Task :classes",
            "> Task :compileTestJava FROM-CACHE",
            "> Task :test",
        ])
        parsed = baseline.parse_gradle_tasks(sample)
        self.assertEqual(parsed["total_tasks"], 5)
        self.assertEqual(parsed["outcome_counts"]["EXECUTED"], 3)
        self.assertEqual(parsed["outcome_counts"]["UP-TO-DATE"], 1)
        self.assertEqual(parsed["outcome_counts"]["FROM-CACHE"], 1)

        with tempfile.TemporaryDirectory() as folder:
            probe = Path(folder) / "OrderMatcherService.java"
            original = b"public class OrderMatcherService {\n}\n"
            probe.write_bytes(original)
            _, restore = baseline.apply_reversible_comment_edit(probe, "unit")
            self.assertIn(b"// benchmark-edit-probe: unit", probe.read_bytes())
            restore()
            self.assertEqual(probe.read_bytes(), original)

            _, restore_bc = baseline.apply_reversible_source_edit(probe, "bc1", mutate_bytecode=True)
            self.assertIn(b"static String __benchProbe_bc1()", probe.read_bytes())
            restore_bc()
            self.assertEqual(probe.read_bytes(), original)

            rs_probe = Path(folder) / "matcher.rs"
            rs_orig = b"pub fn match_order() {}\n"
            rs_probe.write_bytes(rs_orig)
            _, restore_rs = baseline.apply_reversible_source_edit(rs_probe, "rs1", mutate_bytecode=True)
            self.assertIn(b"pub fn __bench_probe_rs1()", rs_probe.read_bytes())
            restore_rs()
            self.assertEqual(rs_probe.read_bytes(), rs_orig)

        toolchains = baseline.detect_toolchains()
        for info in toolchains.values():
            self.assertNotIn("binary", info)
            if "executable" in info:
                self.assertNotIn("/", str(info["executable"]))

        self.assertEqual(wf.parse_prometheus_metric("traderx_messagebus_connected_info 9\ntraderx_messagebus_connected 1.0 1735514374000\n", "traderx_messagebus_connected"), 1.0)

    def test_synthetic_009_tree_detects_all_six_review_findings(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder)
            (target / "ci").mkdir()
            (target / "ci/state-metadata.json").write_text(json.dumps({
                "modules": {"gradle": ["database", "order-matcher", "trade-service", "trade-processor"]}
            }))
            (target / "database").mkdir()
            (target / "database/build.gradle").write_text("dependencies { implementation 'com.h2database:h2:2.4.240' }\n")
            (target / "database/Dockerfile.compose").write_text(
                "FROM postgres:16-alpine@sha256:" + ("e" * 64) + "\n"
            )
            (target / "database/initialSchema.sql").write_text(
                "INSERT into Accounts (ID, DisplayName) VALUES (22214, 'Test');\n"
                "INSERT into Trades VALUES ('T1');\n"
                "INSERT into Positions VALUES (22214);\n"
            )
            (target / "order-matcher/src/main/java/finos/traderx/ordermatcher/service").mkdir(parents=True)
            (target / "order-matcher/src/main/java/finos/traderx/ordermatcher/controller").mkdir(parents=True)
            (target / "order-matcher/Dockerfile.compose").write_text("RUN ./gradlew --no-daemon clean bootJar\n")
            (target / "order-matcher/openapi.yaml").write_text(
                "openapi: 3.1.0\npaths:\n  /orders:\n    get:\n      responses:\n        '200':\n          description: OK\n"
            )
            (target / "order-matcher/src/main/java/finos/traderx/ordermatcher/service/OrderMatcherService.java").write_text(
                'public class OrderMatcherService {\n'
                '  public OrderResponse createOrder(OrderCreateRequest r) { publishOrderUpdate(resp); return resp; }\n'
                '  public OrderResponse cancelOrder(String id) { return resp; }\n'
                '  String m = "traderx_order_match_latency_seconds_sum 0";\n'
                '  void s() { seedOrder("ord-013-0001"); }\n'
                '}\n'
            )
            (target / "order-matcher/src/main/java/finos/traderx/ordermatcher/controller/OrderController.java").write_text(
                'public class OrderController {\n'
                '  public OrderResponse createOrder(OrderCreateRequest r) { publishOrderUpdate(resp); return resp; }\n'
                '  @PostMapping("/orders/{orderId}/cancel")\n'
                '  public OrderResponse cancelOrder(String id) { return resp; }\n'
                '}\n'
            )
            (target / "trade-service/src/main/java/finos/traderx/tradeservice/model").mkdir(parents=True)
            (target / "trade-service/src/main/java/finos/traderx/tradeservice/model/TradeOrder.java").write_text(
                '@JsonAlias("accountID")\nprivate Integer accountId;\nvoid p() { price.setScale(3, RoundingMode.HALF_UP); }\n'
            )
            (target / "trade-processor/src/main/java/finos/traderx/tradeprocessor/model").mkdir(parents=True)
            (target / "trade-processor/src/main/java/finos/traderx/tradeprocessor/model/TradeOrder.java").write_text(
                'private Integer accountId;\nvoid p() { price.setScale(3, RoundingMode.HALF_UP); }\n'
            )
            (target / "people-service/PeopleService.WebApi/Directory").mkdir(parents=True)
            (target / "people-service/PeopleService.WebApi/Directory/Person.cs").write_text(
                "public string LogonId { get; init; }\npublic string EmployeeId { get; init; }\n"
            )
            (target / "account-service/src/main/java/finos/traderx/accountservice/model").mkdir(parents=True)
            (target / "account-service/src/main/java/finos/traderx/accountservice/model/Person.java").write_text(
                "private String logonId;\n"
            )

            inv = baseline.inventory_code_and_contracts(ROOT, target)
            findings = inv["verified_code_findings"]
            self.assertTrue(findings["unused_h2_gradle_launcher_in_state_metadata"])
            self.assertEqual(findings["gradle_modules_recompiled_inside_dockerfile_compose"], ["order-matcher"])
            self.assertTrue(findings["trade_order_rounding_and_alias"]["trade_service_has_accountID_json_alias"])
            self.assertFalse(findings["trade_order_rounding_and_alias"]["trade_processor_has_accountID_json_alias"])
            self.assertEqual(findings["person_contract_projection"]["omitted_in_java_consumer"], ["EmployeeId"])
            self.assertTrue(findings["matcher_latency_histogram_hardcoded_zero"])
            self.assertTrue(findings["create_order_duplicate_nats_publish"])
            self.assertFalse(inv["openapi_completeness"][0]["client_codegen_ready"])

            digests_1 = baseline.compute_tree_digests(target)
            digests_2 = baseline.compute_tree_digests(target)
            self.assertEqual(digests_1, digests_2)


class WorkflowConformanceAndDefectDetectionTests(unittest.TestCase):
    def _run_with_defect(self, defect: str) -> dict[str, object]:
        driver = wf.WorkflowDriver([sys.executable, __file__, "--serve-adapter", defect])
        try:
            return wf.run_workflow_suite(driver)
        finally:
            driver.close()

    def test_compliant_workflow_passes_and_detects_zero_internal_histogram(self) -> None:
        summary = self._run_with_defect("none")
        self.assertGreater(summary["external_tick_to_position_ms"], 0.0)
        self.assertGreater(summary["external_submit_to_position_ms"], 0.0)
        self.assertTrue(summary["internal_histogram_reports_zero"])

    def test_detects_missing_trade_booking(self) -> None:
        with self.assertRaisesRegex(AssertionError, "timed out waiting for partial fill"):
            # Shorten wait timeout for negative test speed
            orig_wait = wf.wait_until
            wf.wait_until = lambda pred, desc, timeout_sec=0.4, interval_sec=0.05: orig_wait(pred, desc, 0.4, 0.05)
            try:
                self._run_with_defect("missing_trade")
            finally:
                wf.wait_until = orig_wait

    def test_detects_duplicate_trade_booking(self) -> None:
        with self.assertRaisesRegex(AssertionError, "duplicate or missing trade booking"):
            self._run_with_defect("duplicate_booking")

    def test_detects_cancelled_remainder_leaking_into_position(self) -> None:
        with self.assertRaisesRegex(AssertionError, "zero remainingQuantity|canceled remainder leaked"):
            self._run_with_defect("cancel_keeps_remaining")

    def test_detects_dropped_legacy_accountID_alias(self) -> None:
        with self.assertRaisesRegex(AssertionError, "legacy accountID"):
            self._run_with_defect("drop_accountID_alias")

    def test_detects_half_up_rounding_drift(self) -> None:
        with self.assertRaisesRegex(AssertionError, "100.124"):
            self._run_with_defect("truncate_rounding")

    def test_detects_uncommitted_phantom_nats_event_on_rollback(self) -> None:
        with self.assertRaisesRegex(AssertionError, "phantom account trade/position NATS event"):
            self._run_with_defect("publish_before_commit_on_rollback")

    def test_detects_db_rollback_after_commit_leak(self) -> None:
        with self.assertRaisesRegex(AssertionError, "DB rollback leaked uncommitted"):
            self._run_with_defect("publish_before_commit_on_db_rollback")

    def test_detects_vacuous_unbookable_trade_drop(self) -> None:
        with self.assertRaisesRegex(AssertionError, "expected database xact_rollback to increment"):
            self._run_with_defect("drop_unbookable_before_db")

    def test_detects_missing_websocket_ui_delivery(self) -> None:
        with self.assertRaisesRegex(AssertionError, "Angular UI NATS WebSocket"):
            self._run_with_defect("drop_ws_ui_events")


class SupportAndFaultGatewayChunkedTests(unittest.TestCase):
    """Verify RFC 9112 chunked POST forwarding, keep-alive framing, re-entrancy, and fault draining."""

    def setUp(self) -> None:
        self.received_payloads: list[bytes] = []
        self.payload_lock = threading.Lock()
        self.reentrant_callbacks = False
        outer = self

        class UpstreamTradeStub(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            disable_nagle_algorithm = True
            timeout = 60

            def log_message(self, *_args: object) -> None:
                pass

            def handle(self) -> None:
                try:
                    super().handle()
                except (ConnectionResetError, BrokenPipeError, TimeoutError):
                    self.close_connection = True

            def do_POST(self) -> None:
                wf_adapter.sync_handler_connection_policy(self)
                raw = wf_adapter.read_http_request_body(
                    self.headers, self.rfile, request_version=self.request_version
                )
                parsed = json.loads(raw.decode("utf-8"))
                if outer.reentrant_callbacks:
                    gw_base = f"http://127.0.0.1:{outer.gateway.server_port}"
                    for cb_path in (
                        f"/stocks/{parsed['security']}",
                        f"/account/{parsed['accountId']}",
                        f"/prices/{parsed['security']}",
                    ):
                        with urllib.request.urlopen(f"{gw_base}{cb_path}", timeout=5) as cb_resp:
                            _ = cb_resp.read()
                            assert cb_resp.status == 200
                with outer.payload_lock:
                    outer.received_payloads.append(raw)
                resp = json.dumps({"booked": True, "echo": parsed}).encode("utf-8")
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                if self.close_connection:
                    self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(resp)

        self.upstream = wf_adapter.GatewayHTTPServer(("127.0.0.1", 0), UpstreamTradeStub)
        self.gateway = wf_adapter.GatewayHTTPServer(("127.0.0.1", 0), wf_adapter.SupportAndFaultGateway)
        self.gateway.prices = {"IBM": 101.25}
        self.gateway.reject_submissions = False
        self.gateway.real_trade_url = f"http://127.0.0.1:{self.upstream.server_port}"
        threading.Thread(target=self.upstream.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        threading.Thread(target=self.gateway.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def tearDown(self) -> None:
        self.gateway.shutdown()
        self.gateway.server_close()
        self.upstream.shutdown()
        self.upstream.server_close()

    @staticmethod
    def _encode_chunks(parts: list[bytes], ext: str = "", trailer: bytes = b"") -> bytes:
        buf = bytearray()
        for idx, part in enumerate(parts):
            suffix = f" ; {ext}".encode("ascii") if (ext and idx == 0) else b""
            buf.extend(f"{len(part):x}".encode("ascii") + suffix + b"\r\n" + part + b"\r\n")
        buf.extend(b"0\r\n" + trailer + b"\r\n")
        return bytes(buf)

    @staticmethod
    def _send_raw_and_read_eof(port: int, raw_req: bytes) -> bytes:
        chunks: list[bytes] = []
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(raw_req)
            while True:
                piece = sock.recv(4096)
                if not piece:
                    break
                chunks.append(piece)
        return b"".join(chunks)

    def test_forwards_chunked_post_without_content_length_and_preserves_keep_alive(self) -> None:
        conn = http.client.HTTPConnection("127.0.0.1", self.gateway.server_port, timeout=5)
        try:
            order_1 = json.dumps({"security": "IBM", "quantity": 10, "accountId": 22214, "side": "Buy"}).encode("utf-8")
            chunked_1 = self._encode_chunks(
                [order_1[:14], order_1[14:33], order_1[33:]],
                ext='meta = "a;b"',
                trailer=b"X-Trace: 1\r\n",
            )
            conn.putrequest("POST", "/trade")
            conn.putheader("Transfer-Encoding", "Chunked")
            conn.putheader("Content-Type", "application/json")
            conn.endheaders()
            conn.send(chunked_1)
            resp_1 = conn.getresponse()
            body_1 = json.loads(resp_1.read().decode("utf-8"))
            self.assertEqual(resp_1.status, 201)
            self.assertTrue(body_1["booked"])
            self.assertEqual(body_1["echo"]["quantity"], 10)

            # Reuse exact same HTTP/1.1 keep-alive socket across outage toggle & recovery
            self.gateway.reject_submissions = True
            order_blocked = json.dumps({"security": "IBM", "quantity": 5, "accountId": 22214, "side": "Sell"}).encode("utf-8")
            conn.putrequest("POST", "/trade/")
            conn.putheader("Transfer-Encoding", "chunked")
            conn.putheader("Content-Type", "application/json")
            conn.endheaders()
            conn.send(self._encode_chunks([order_blocked[:10], order_blocked[10:]]))
            resp_503 = conn.getresponse()
            _ = resp_503.read()
            self.assertEqual(resp_503.status, 503)

            self.gateway.reject_submissions = False
            order_2 = json.dumps({"security": "IBM", "quantity": 25, "accountId": 11413, "side": "Sell"}).encode("utf-8")
            conn.putrequest("POST", "/trade/")
            conn.putheader("Transfer-Encoding", "chunked")
            conn.putheader("Connection", "TE, close")
            conn.putheader("Content-Type", "application/json")
            conn.endheaders()
            conn.send(self._encode_chunks([order_2]))
            resp_2 = conn.getresponse()
            body_2 = json.loads(resp_2.read().decode("utf-8"))
            self.assertEqual(resp_2.status, 201)
            self.assertEqual(resp_2.getheader("Connection"), "close")
            self.assertEqual(body_2["echo"]["quantity"], 25)
            self.assertEqual(len(self.received_payloads), 2)
        finally:
            conn.close()

    @staticmethod
    def _read_framed_http_response(reader: object) -> tuple[int, bytes, bytes]:
        header_lines: list[bytes] = []
        while True:
            line = reader.readline(8192)
            if not line:
                raise AssertionError("unexpected EOF while reading HTTP response headers")
            header_lines.append(line)
            if line == b"\r\n":
                break
        raw_headers = b"".join(header_lines)
        status_parts = header_lines[0].decode("iso-8859-1").split(" ", 2)
        status = int(status_parts[1])
        if 100 <= status < 200 or status in {204, 304}:
            return status, raw_headers, b""
        content_length = 0
        for hline in header_lines[1:]:
            if hline.lower().startswith(b"content-length:"):
                content_length = int(hline.split(b":", 1)[1].strip())
                break
        body = wf_adapter._read_exact(reader, content_length) if content_length > 0 else b""
        return status, raw_headers, body

    def test_handles_expect_100_continue_across_outage_and_recovery(self) -> None:
        order = json.dumps({"security": "IBM", "quantity": 1, "accountId": 22214, "side": "Buy"}).encode("utf-8")
        headers_head = (
            b"POST /trade/ HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Expect: 100-continue\r\n"
            b"Transfer-Encoding: chunked\r\n"
            b"Content-Type: application/json\r\n\r\n"
        )
        with socket.create_connection(("127.0.0.1", self.gateway.server_port), timeout=5) as sock:
            with sock.makefile("rb") as reader:
                self.gateway.reject_submissions = True
                sock.sendall(headers_head)
                status_100_a, _, _ = self._read_framed_http_response(reader)
                self.assertEqual(status_100_a, 100)
                sock.sendall(self._encode_chunks([order[:12], order[12:]]))
                status_503, _, body_503 = self._read_framed_http_response(reader)
                self.assertEqual(status_503, 503)
                self.assertEqual(json.loads(body_503.decode("utf-8"))["error"], "injected trade-service outage")

                self.gateway.reject_submissions = False
                close_head = headers_head[:-2] + b"Connection: close\r\n\r\n"
                sock.sendall(close_head)
                status_100_b, _, _ = self._read_framed_http_response(reader)
                self.assertEqual(status_100_b, 100)
                sock.sendall(self._encode_chunks([order[:12], order[12:]]))
                status_201, headers_201, body_201 = self._read_framed_http_response(reader)
                self.assertEqual(status_201, 201)
                self.assertIn(b"connection: close\r\n", headers_201.lower())
                self.assertTrue(json.loads(body_201.decode("utf-8"))["booked"])
                self.assertEqual(reader.read(1), b"")
        self.assertEqual(len(self.received_payloads), 1)

    def test_concurrent_four_client_reentrant_chunked_keep_alive_load(self) -> None:
        self.reentrant_callbacks = True
        errors: list[str] = []

        def worker(worker_id: int) -> None:
            conn = http.client.HTTPConnection("127.0.0.1", self.gateway.server_port, timeout=10)
            try:
                for seq in range(25):
                    qty = worker_id * 100 + seq + 1
                    payload = json.dumps(
                        {"security": "IBM", "quantity": qty, "accountId": 22214, "side": "Buy"}
                    ).encode("utf-8")
                    conn.putrequest("POST", "/trade/")
                    conn.putheader("Transfer-Encoding", "chunked")
                    conn.putheader("Content-Type", "application/json")
                    conn.endheaders()
                    conn.send(self._encode_chunks([payload[:18], payload[18:]]))
                    resp = conn.getresponse()
                    parsed = json.loads(resp.read().decode("utf-8"))
                    if resp.status != 201 or parsed.get("echo", {}).get("quantity") != qty:
                        errors.append(f"worker={worker_id} seq={seq} status={resp.status}")
                        return
            except Exception as exc:  # noqa: BLE001
                errors.append(f"worker={worker_id} exc={exc}")
            finally:
                conn.close()

        threads = [threading.Thread(target=worker, args=(idx,)) for idx in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        self.assertEqual(errors, [])
        self.assertEqual(len(self.received_payloads), 100)

    def test_rejects_ambiguous_or_malformed_chunk_framing_cleanly(self) -> None:
        bad_requests = [
            # Conflicting Transfer-Encoding and Content-Length (RFC 9112 section 6.1)
            b"POST /trade/ HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\nContent-Length: 2\r\n\r\n2\r\n{}\r\n0\r\n\r\n",
            # Empty Transfer-Encoding header + Content-Length smuggling attempt
            b"POST /trade/ HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: \r\nContent-Length: 2\r\n\r\n{}",
            # HTTP/1.0 with Transfer-Encoding (RFC 9112 section 6.1)
            b"POST /trade/ HTTP/1.0\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n",
            # Bare CR inside chunk size line (RFC 9112 section 2.2)
            b"POST /trade/ HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n2;ext=a\rb\r\n{}\r\n0\r\n\r\n",
            # Non-RFC Python int(..., 16) prefix 0x
            b"POST /trade/ HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n0x2\r\n{}\r\n0\r\n\r\n",
            # Signed chunk length
            b"POST /trade/ HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n+2\r\n{}\r\n0\r\n\r\n",
            # Missing CRLF after chunk payload
            b"POST /trade/ HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}XX0\r\n\r\n",
        ]
        for raw_req in bad_requests:
            resp = self._send_raw_and_read_eof(self.gateway.server_port, raw_req)
            self.assertIn(b" 400 ", resp)
            self.assertIn(b"Connection: close", resp)
        self.assertEqual(len(self.received_payloads), 0)

        # Also verify ContractSimulatorAdapter returns 400 + Connection: close (not disconnect) on malformed framing
        sim = ContractSimulatorAdapter("none")
        sim.prepare()
        try:
            urls = sim.start()
            sim_port = int(urls["order_base_url"].rsplit(":", 1)[1])
            sim_resp = self._send_raw_and_read_eof(sim_port, bad_requests[0].replace(b"/trade/", b"/orders"))
            self.assertIn(b"HTTP/1.1 400", sim_resp)
            self.assertIn(b"Connection: close", sim_resp)
        finally:
            sim.cleanup()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--serve-adapter":
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        serve_stdio_adapter(sys.argv[2])
        sys.exit(0)
    unittest.main()
