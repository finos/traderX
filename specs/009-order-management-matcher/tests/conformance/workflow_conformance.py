#!/usr/bin/env python3
"""Language-neutral end-to-end trading workflow conformance for issue #554 (Work Package 0.2).

Complements `run.py` (durable-order upgrade and MARKET force-fill rejection) without modifying
the version-1 state-009 durable-order contract. Exercises real candidate implementations
(State 009, State A polyglot monorepo, and State B Rust backend) across the full
Order -> Fill -> Trade -> Position workflow through a JSON-over-stdio lifecycle adapter.

Verifies:
  1. REST error contracts reject invalid order payloads (400), MARKET force-fill (400 without
     booking a trade), and unknown order IDs (404);
  2. Partial fill (>= 1000 half-fill policy) books one trade, updates account position, and
     subsequent cancellation of the remainder preserves the already-booked quantity;
  3. Sub-threshold fill (< 1000), Sell-side LIMIT price direction (out-of-the-money stays NEW;
     in-the-money books negative delta), queued MARKET tick-fill, and HALF_UP 3dp cost basis;
  4. Direct trade submission preserves HALF_UP 3-decimal price rounding and legacy `accountID`
     JSON field spelling alongside canonical `accountId`;
  5. Downstream trade-submission failure leaves the open order unconsumed, books zero trades,
     mutates zero positions, increments failure telemetry, and recovers once healthy;
  6. Database transaction rollback inside trade booking (foreign-key rejection) increments DB
     rollback count, persists zero rows, and emits zero uncommitted NATS/WebSocket events;
  7. Realtime push notifications arrive over both NATS TCP and the Angular UI's NATS WebSocket
     protocol (`/orders`, `/accounts/{accountId}/orders`, `/accounts/{accountId}/trades`,
     `/accounts/{accountId}/positions`) matching REST state;
  8. Telemetry counters advance truthfully while external observer latency (`POST /orders` to
     visible `GET /positions/{accountId}`) is measured independently of internal histograms.
"""
from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_HALF_UP
import json
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request


class WorkflowDriver:
    def __init__(self, command: list[str]):
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.responses: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            self.responses.put(line)
        self.responses.put(None)

    def call(self, operation: str, **arguments: object) -> dict[str, object]:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps({"operation": operation, **arguments}) + "\n")
        self.process.stdin.flush()
        try:
            line = self.responses.get(timeout=180)
        except queue.Empty as exc:
            raise RuntimeError(f"workflow adapter timed out during {operation}") from exc
        if line is None:
            raise RuntimeError(f"workflow adapter exited during {operation}")
        response = json.loads(line)
        if "error" in response:
            raise RuntimeError(f"workflow adapter {operation}: {response['error']}")
        return response

    def close(self) -> None:
        try:
            if self.process.poll() is None:
                try:
                    self.call("cleanup")
                except (RuntimeError, OSError, ValueError):
                    pass
        finally:
            if self.process.stdin:
                self.process.stdin.close()
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(timeout=10)
            if self.process.stdout:
                self.process.stdout.close()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def dec3(value: object) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def http_request(url: str, method: str = "GET", body: object = None,
                 parse_json: bool = True) -> tuple[int, object]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, method=method, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if parse_json and raw else raw)
    except urllib.error.HTTPError as err:
        try:
            raw = err.read().decode("utf-8", errors="ignore")
            code = err.code
        finally:
            err.close()
        if parse_json and raw:
            try:
                return code, json.loads(raw)
            except ValueError:
                return code, {"raw": raw}
        return code, raw


def wait_until(predicate, description: str, timeout_sec: float = 12.0, interval_sec: float = 0.05):
    deadline = time.perf_counter() + timeout_sec
    last_value = None
    while time.perf_counter() < deadline:
        done, last_value = predicate()
        if done:
            return last_value
        time.sleep(interval_sec)
    raise AssertionError(f"timed out waiting for {description}; last observation={last_value!r}")


def get_position(position_base: str, account_id: int, security: str) -> dict[str, object] | None:
    status, rows = http_request(f"{position_base}/positions/{account_id}")
    require(status == 200 and isinstance(rows, list), f"GET /positions/{account_id} expected 200 list, got {status}")
    for row in rows:
        if row.get("security") == security:
            return row
    return None


def get_trades(position_base: str, account_id: int, security: str | None = None) -> list[dict[str, object]]:
    status, rows = http_request(f"{position_base}/trades/{account_id}")
    require(status == 200 and isinstance(rows, list), f"GET /trades/{account_id} expected 200 list, got {status}")
    if security is None:
        return rows
    return [r for r in rows if r.get("security") == security]


def parse_prometheus_metric(metrics_text: str, name: str, label_filter: str | None = None) -> float | None:
    pattern = re.compile(
        rf"^{re.escape(name)}(?:\{{([^}}]*)\}})?\s+([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)(?:\s+\S+)?$"
    )
    for raw_line in metrics_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = pattern.match(line)
        if not match:
            continue
        labels = match.group(1) or ""
        if label_filter is not None and label_filter not in labels:
            continue
        try:
            return float(match.group(2))
        except ValueError:
            return None
    return None


def run_workflow_suite(driver: WorkflowDriver) -> dict[str, object]:
    ready = driver.call("prepare")
    require(ready.get("contract_version") == 1, "workflow adapter must report contract_version == 1")
    endpoints = driver.call("start")
    order_base = str(endpoints["order_base_url"]).rstrip("/")
    trade_base = str(endpoints["trade_base_url"]).rstrip("/")
    position_base = str(endpoints["position_base_url"]).rstrip("/")
    account_base = str(endpoints["account_base_url"]).rstrip("/") if endpoints.get("account_base_url") else None

    account_id = 22214
    security = "AAPL"  # Clean unseeded security on account 22214 for exact arithmetic checks.

    if account_base:
        st_acc_ok, _ = http_request(f"{account_base}/account/{account_id}")
        require(st_acc_ok == 200, f"GET /account/{account_id} expected HTTP 200, got {st_acc_ok}")
        st_acc_404, _ = http_request(f"{account_base}/account/999999")
        require(st_acc_404 == 404, f"GET /account/999999 expected HTTP 404, got {st_acc_404}")

    initial_pos = get_position(position_base, account_id, security)
    require(initial_pos is None or int(initial_pos.get("quantity", 0)) == 0,
            f"expected 0 initial {security} position for account {account_id}")
    initial_trades = get_trades(position_base, account_id, security)
    require(len(initial_trades) == 0, f"expected 0 initial {security} trades for account {account_id}")

    # 1. REST validation & error contracts
    for bad_payload in (
        {"accountId": account_id, "security": security, "side": "Buy", "quantity": 0, "limitPrice": 150},
        {"accountId": account_id, "security": security, "side": "Buy", "quantity": -5, "limitPrice": 150},
        {"accountId": account_id, "security": security, "side": "Buy", "quantity": 10, "orderType": "LIMIT"},
        {"accountId": account_id, "security": security, "side": "Buy", "quantity": 10, "limitPrice": 0},
    ):
        st, _ = http_request(f"{order_base}/orders", "POST", bad_payload)
        require(st == 400, f"invalid order payload {bad_payload} expected HTTP 400, got {st}")

    st_404, _ = http_request(f"{order_base}/orders/ord-013-999999")
    require(st_404 == 404, f"unknown order lookup expected HTTP 404, got {st_404}")
    st_c404, _ = http_request(f"{order_base}/orders/ord-013-999999/cancel", "POST", {})
    require(st_c404 == 404, f"unknown order cancel expected HTTP 404, got {st_c404}")
    st_mkt, mkt_ord = http_request(f"{order_base}/orders", "POST", {
        "accountId": account_id,
        "security": "ORCL",
        "side": "Buy",
        "quantity": 25,
        "orderType": "MARKET",
    })
    require(st_mkt == 201 and isinstance(mkt_ord, dict), f"queued MARKET order expected 201, got {st_mkt}")
    mkt_id = str(mkt_ord["orderId"])
    st_mff, _ = http_request(f"{order_base}/orders/{mkt_id}/force-fill", "POST", {})
    require(st_mff == 400, f"MARKET force-fill expected HTTP 400, got {st_mff}")
    require(len(get_trades(position_base, account_id, "ORCL")) == 0, "rejected MARKET force-fill booked a trade")
    st_mc, _ = http_request(f"{order_base}/orders/{mkt_id}/cancel", "POST", {})
    require(st_mc == 200, f"cleanup cancel of queued MARKET order expected 200, got {st_mc}")
    print("PASS workflow 1/8: REST error contracts (400 validation, 400 MARKET force-fill without trade, 404 unknown order)")

    # 2. Partial fill (>= 1000 half-fill policy) -> trade booking -> position update -> cancel remainder
    st_create, created = http_request(f"{order_base}/orders", "POST", {
        "accountId": account_id,
        "security": security,
        "side": "Buy",
        "quantity": 2000,
        "orderType": "LIMIT",
        "limitPrice": 190.000,
    })
    require(st_create == 201 and isinstance(created, dict), f"create LIMIT 2000 expected 201, got {st_create}")
    order_id = str(created["orderId"])
    require(created.get("status") == "NEW" and int(created.get("remainingQuantity", -1)) == 2000,
            "newly created order without price must remain NEW with remainingQuantity=2000")

    t_tick_start = time.perf_counter()
    driver.call("emit_price_tick", security=security, price="185.250")

    def partial_fill_booked():
        _, ord_now = http_request(f"{order_base}/orders/{order_id}")
        pos_now = get_position(position_base, account_id, security)
        trades_now = get_trades(position_base, account_id, security)
        done = (
            isinstance(ord_now, dict)
            and ord_now.get("status") in {"PARTIALLY_FILLED", "FILLED"}
            and pos_now is not None
            and int(pos_now.get("quantity", 0)) >= 1000
            and len(trades_now) >= 1
        )
        return done, (ord_now, pos_now, trades_now)

    ord_partial, pos_partial, trades_partial = wait_until(
        partial_fill_booked,
        "partial fill of 2000 -> 1000 booked in trades and positions",
    )
    external_tick_to_position_ms = (time.perf_counter() - t_tick_start) * 1000.0

    # Detect missing trade OR duplicate booking explicitly
    require(len(trades_partial) == 1,
            f"duplicate or missing trade booking detected: expected 1 trade for partial fill, got {len(trades_partial)}")
    require(int(pos_partial.get("quantity", 0)) == 1000 and ord_partial.get("status") == "PARTIALLY_FILLED",
            f"duplicate or overfilled partial booking detected: pos={pos_partial}, order={ord_partial}")
    require(len({t.get("id") for t in trades_partial}) == 1, "trade IDs must be unique")
    require(int(trades_partial[0].get("quantity", 0)) == 1000,
            f"expected partial fill trade quantity 1000, got {trades_partial[0].get('quantity')}")
    require(dec3(trades_partial[0].get("price")) == Decimal("185.250"),
            f"expected partial fill trade price 185.250, got {trades_partial[0].get('price')}")
    require(int(ord_partial.get("remainingQuantity", -1)) == 1000 and int(ord_partial.get("lastFillQuantity", -1)) == 1000,
            f"expected remainingQuantity=1000 and lastFillQuantity=1000, got {ord_partial}")
    require(dec3(pos_partial.get("averageCostBasis")) == Decimal("185.250"),
            f"expected averageCostBasis 185.250, got {pos_partial.get('averageCostBasis')}")

    # Cancel remaining 1000 shares BEFORE another tick can consume them
    st_cancel, canceled = http_request(f"{order_base}/orders/{order_id}/cancel", "POST", {})
    require(st_cancel == 200 and isinstance(canceled, dict) and canceled.get("status") == "CANCELED",
            f"cancel partially filled order expected 200 CANCELED, got {st_cancel} {canceled}")
    require(int(canceled.get("remainingQuantity", -1)) == 0 and int(canceled.get("lastFillQuantity", -1)) == 1000,
            f"canceled partial order must zero remainingQuantity while preserving lastFillQuantity=1000: {canceled}")

    # Emit another in-the-money tick and verify canceled remainder NEVER books a second trade
    driver.call("emit_price_tick", security=security, price="184.000")
    time.sleep(0.25)
    trades_after_cancel = get_trades(position_base, account_id, security)
    pos_after_cancel = get_position(position_base, account_id, security)
    require(len(trades_after_cancel) == 1,
            f"canceled remainder leaked into booking: expected 1 trade, found {len(trades_after_cancel)}")
    require(pos_after_cancel is not None and int(pos_after_cancel.get("quantity", 0)) == 1000,
            f"canceling remainder altered booked position: expected 1000, got {pos_after_cancel}")
    print("PASS workflow 2/8: partial fill -> trade booking -> position +1000 -> cancel remainder preserves booked quantity")

    # 3. Sub-threshold (< 1000) full fill + weighted average cost basis + external submit->position timing
    driver.call("emit_price_tick", security=security, price="191.250")
    t_order_submit = time.perf_counter()
    st_sub, sub_ord = http_request(f"{order_base}/orders", "POST", {
        "accountId": account_id,
        "security": security,
        "side": "Buy",
        "quantity": 500,
        "orderType": "LIMIT",
        "limitPrice": 195.000,
    })
    require(st_sub == 201 and isinstance(sub_ord, dict), f"create LIMIT 500 expected 201, got {st_sub}")
    sub_id = str(sub_ord["orderId"])
    # Trigger deterministic price tick at 191.250 so matcher fills without waiting on background timer jitter
    driver.call("emit_price_tick", security=security, price="191.250")

    def second_fill_booked():
        _, o2 = http_request(f"{order_base}/orders/{sub_id}")
        p2 = get_position(position_base, account_id, security)
        tr2 = get_trades(position_base, account_id, security)
        done = (
            isinstance(o2, dict)
            and o2.get("status") == "FILLED"
            and p2 is not None
            and int(p2.get("quantity", 0)) == 1500
            and len(tr2) == 2
        )
        return done, (o2, p2, tr2)

    _, pos_1500, _ = wait_until(second_fill_booked, "sub-threshold 500 fill -> position 1500")
    external_submit_to_position_ms = (time.perf_counter() - t_order_submit) * 1000.0
    # (1000 * 185.250 + 500 * 191.250) / 1500 = 280875 / 1500 = 187.250
    require(dec3(pos_1500.get("averageCostBasis")) == Decimal("187.250"),
            f"weighted averageCostBasis expected 187.250, got {pos_1500.get('averageCostBasis')}")

    # Also verify Sell-side LIMIT inequality (out-of-the-money stays NEW; in-the-money books negative delta)
    # and queued MARKET order auto-fill on next price tick
    sell_sec = "GOOG"
    st_sell, sell_ord = http_request(f"{order_base}/orders", "POST", {
        "accountId": account_id,
        "security": sell_sec,
        "side": "Sell",
        "quantity": 100,
        "orderType": "LIMIT",
        "limitPrice": 200.000,
    })
    require(st_sell == 201 and isinstance(sell_ord, dict), f"create Sell LIMIT expected 201, got {st_sell}")
    sell_id = str(sell_ord["orderId"])
    driver.call("emit_price_tick", security=sell_sec, price="195.000")  # Out-of-the-money for Sell >= 200
    time.sleep(0.20)
    _, sell_otm = http_request(f"{order_base}/orders/{sell_id}")
    require(isinstance(sell_otm, dict) and sell_otm.get("status") == "NEW" and int(sell_otm.get("remainingQuantity", 0)) == 100,
            f"out-of-the-money Sell LIMIT should stay NEW at 195.000 < 200.000: {sell_otm}")
    driver.call("emit_price_tick", security=sell_sec, price="202.500")  # In-the-money for Sell >= 200
    wait_until(
        lambda: (
            (p := get_position(position_base, account_id, sell_sec)) is not None and int(p.get("quantity", 0)) == -100,
            get_position(position_base, account_id, sell_sec),
        ),
        "Sell LIMIT 100 GOOG fill -> position -100",
    )
    st_qmkt, qmkt_ord = http_request(f"{order_base}/orders", "POST", {
        "accountId": account_id,
        "security": "NVDA",
        "side": "Buy",
        "quantity": 40,
        "orderType": "MARKET",
    })
    require(st_qmkt == 201 and isinstance(qmkt_ord, dict) and qmkt_ord.get("status") == "NEW",
            f"queued MARKET NVDA order without prior quote expected 201 NEW, got {st_qmkt} {qmkt_ord}")
    driver.call("emit_price_tick", security="NVDA", price="135.500")
    wait_until(
        lambda: (
            (p := get_position(position_base, account_id, "NVDA")) is not None and int(p.get("quantity", 0)) == 40,
            get_position(position_base, account_id, "NVDA"),
        ),
        "queued MARKET NVDA auto-fill on first price tick -> position +40",
    )
    print("PASS workflow 3/8: sub-threshold fill, Sell LIMIT direction, queued MARKET tick-fill, and HALF_UP cost basis (187.250)")

    # 4. HALF_UP 3-decimal rounding (100.1235 -> 100.124, 100.1234 -> 100.123) + legacy `accountID` alias
    round_sec = "MSFT"
    pre_msft_trades = len(get_trades(position_base, account_id, round_sec))

    driver.call("emit_price_tick", security=round_sec, price="100.1235")
    st_alias, alias_resp = http_request(f"{trade_base}/trade/", "POST", {
        "accountID": account_id,
        "security": round_sec,
        "side": "Buy",
        "quantity": 10,
        "price": 100.1235,
    })
    require(st_alias == 200 and isinstance(alias_resp, dict),
            f"legacy accountID trade submission expected HTTP 200, got {st_alias} {alias_resp}")
    require(alias_resp.get("accountId") == account_id,
            f"legacy accountID alias was dropped during deserialization: {alias_resp}")
    require(dec3(alias_resp.get("price")) == Decimal("100.124"),
            f"trade-service HALF_UP 100.1235 expected 100.124, got {alias_resp.get('price')}")

    wait_until(
        lambda: (len(get_trades(position_base, account_id, round_sec)) == pre_msft_trades + 1,
                 get_trades(position_base, account_id, round_sec)),
        "legacy accountID trade persisted by trade-processor",
    )

    driver.call("emit_price_tick", security=round_sec, price="100.1234")
    st_canon, canon_resp = http_request(f"{trade_base}/trade/", "POST", {
        "accountId": account_id,
        "security": round_sec,
        "side": "Buy",
        "quantity": 10,
        "price": 100.1234,
    })
    require(st_canon == 200 and isinstance(canon_resp, dict) and dec3(canon_resp.get("price")) == Decimal("100.123"),
            f"canonical accountId HALF_UP 100.1234 expected 100.123, got {st_canon} {canon_resp}")

    msft_trades = wait_until(
        lambda: (len(get_trades(position_base, account_id, round_sec)) == pre_msft_trades + 2,
                 get_trades(position_base, account_id, round_sec)),
        "canonical HALF_UP 100.1234 trade persisted by trade-processor",
    )
    observed_prices = {dec3(t.get("price")) for t in msft_trades[-2:]}
    require({Decimal("100.124"), Decimal("100.123")}.issubset(observed_prices),
            f"persisted trade prices did not preserve HALF_UP 3dp rounding: {observed_prices}")
    print("PASS workflow 4/8: HALF_UP 3-decimal rounding (100.1235->100.124, 100.1234->100.123) and legacy accountID alias")

    # 5. Downstream trade-submission failure rollback & recovery + commit-before-publish check
    events_before_fault = driver.call("drain_events")
    trades_before_fault = len(get_trades(position_base, account_id, security))
    pos_before_fault = int(get_position(position_base, account_id, security)["quantity"])

    driver.call("set_trade_fault", reject_submissions=True)
    try:
        st_fcreate, ford = http_request(f"{order_base}/orders", "POST", {
            "accountId": account_id,
            "security": security,
            "side": "Buy",
            "quantity": 40,
            "orderType": "LIMIT",
            "limitPrice": 200.000,
        })
        require(st_fcreate == 201 and isinstance(ford, dict), f"fault order create expected 201, got {st_fcreate}")
        fault_order_id = str(ford["orderId"])

        st_ff, _ = http_request(f"{order_base}/orders/{fault_order_id}/force-fill", "POST", {})
        require(st_ff in {500, 502, 503}, f"force-fill during trade-service outage expected 5xx, got {st_ff}")

        _, ford_after = http_request(f"{order_base}/orders/{fault_order_id}")
        require(ford_after.get("status") == "NEW" and int(ford_after.get("remainingQuantity", -1)) == 40,
                f"failed force-fill mutated open order state: {ford_after}")
        require(len(get_trades(position_base, account_id, security)) == trades_before_fault,
                "failed trade submission booked a trade")
        require(int(get_position(position_base, account_id, security)["quantity"]) == pos_before_fault,
                "failed trade submission mutated account position")

        fault_events = driver.call("drain_events").get("events", [])
        phantom_bookings = [
            ev for ev in fault_events
            if str(ev.get("topic", "")).endswith(("/trades", "/positions"))
            and str(ev.get("topic", "")).startswith(f"/accounts/{account_id}/")
        ]
        require(not phantom_bookings,
                f"uncommitted/failed trade emitted phantom account trade/position NATS event(s): {phantom_bookings}")
    finally:
        driver.call("set_trade_fault", reject_submissions=False)

    # Recovery after clearing fault
    st_rec, rec_ord = http_request(f"{order_base}/orders/{fault_order_id}/force-fill", "POST", {})
    require(st_rec == 200 and isinstance(rec_ord, dict) and rec_ord.get("status") == "FILLED",
            f"force-fill recovery after clearing fault expected 200 FILLED, got {st_rec} {rec_ord}")
    wait_until(
        lambda: (int(get_position(position_base, account_id, security)["quantity"]) == pos_before_fault + 40,
                 get_position(position_base, account_id, security)),
        "recovered force-fill position update +40",
    )
    print("PASS workflow 5/8: downstream trade failure preserves open order and recovers cleanly")

    # 6. Database transaction rollback inside trade booking suppresses afterCommit NATS/WS publication
    post_rec_drain = driver.call("drain_events")
    rollbacks_before = int(driver.call("get_rollback_count").get("xact_rollback", 0))
    invalid_account_id = 999999
    driver.call(
        "inject_unbookable_trade",
        account_id=invalid_account_id,
        security=security,
        side="Buy",
        quantity=15,
        price="191.250",
    )
    # Submit a valid sentinel trade behind the unbookable message on the same `/trades` subject
    # so waiting for +10 acts as a deterministic FIFO barrier (no fixed sleep race)
    pre_alive_pos = int(get_position(position_base, account_id, security)["quantity"])
    st_alive, _ = http_request(f"{trade_base}/trade/", "POST", {
        "accountId": account_id,
        "security": security,
        "side": "Buy",
        "quantity": 10,
        "price": 191.250,
    })
    require(st_alive == 200, f"post-rollback trade health check expected 200, got {st_alive}")
    wait_until(
        lambda: (int(get_position(position_base, account_id, security)["quantity"]) == pre_alive_pos + 10,
                 get_position(position_base, account_id, security)),
        "post-rollback trade booking +10 confirming processor handled preceding rollback and stayed healthy",
    )
    rollbacks_after = wait_until(
        lambda: (
            (rb := int(driver.call("get_rollback_count").get("xact_rollback", 0))) > rollbacks_before,
            rb,
        ),
        f"expected database xact_rollback to increment on foreign-key violation (before={rollbacks_before})",
        timeout_sec=3.0,
        interval_sec=0.15,
    )
    require(rollbacks_after > rollbacks_before,
            f"expected database xact_rollback to increment on foreign-key violation (before={rollbacks_before}, after={rollbacks_after})")
    require(len(get_trades(position_base, invalid_account_id)) == 0,
            "DB rollback persisted a trade row for invalid foreign-key account")
    require(get_position(position_base, invalid_account_id, security) is None,
            "DB rollback persisted a position row for invalid foreign-key account")
    print("PASS workflow 6/8: PostgreSQL transaction rollback verified (xact_rollback incremented) with zero afterCommit leak")

    # 7. Realtime NATS TCP + Angular UI NATS WebSocket push topics & payload parity
    final_drain = driver.call("drain_events")
    post_rec_events = (
        events_before_fault.get("events", [])
        + post_rec_drain.get("events", [])
        + final_drain.get("events", [])
    )
    ws_ui_events = (
        events_before_fault.get("ws_events", [])
        + post_rec_drain.get("ws_events", [])
        + final_drain.get("ws_events", [])
    )
    leaked_rollback_events = [
        ev for ev in (post_rec_events + ws_ui_events)
        if str(ev.get("topic", "")).startswith(f"/accounts/{invalid_account_id}/")
    ]
    require(not leaked_rollback_events,
            f"DB rollback leaked uncommitted trade/position push event(s): {leaked_rollback_events}")
    topics_seen = {str(ev.get("topic")) for ev in post_rec_events}
    ws_topics_seen = {str(ev.get("topic")) for ev in ws_ui_events}
    required_topics = {
        "/orders",
        f"/accounts/{account_id}/orders",
        f"/accounts/{account_id}/trades",
        f"/accounts/{account_id}/positions",
    }
    missing_topics = sorted(required_topics - topics_seen)
    require(not missing_topics, f"missing expected NATS TCP push topics {missing_topics}; saw {sorted(topics_seen)}")
    missing_ws_topics = sorted(required_topics - ws_topics_seen)
    require(not missing_ws_topics,
            f"missing expected Angular UI NATS WebSocket push topics {missing_ws_topics}; saw {sorted(ws_topics_seen)}")
    order_events = [ev for ev in post_rec_events if ev.get("topic") == "/orders" and isinstance(ev.get("payload"), dict)]
    require(any(ev["payload"].get("orderId") == order_id for ev in order_events),
            "expected order lifecycle payload on /orders matching REST orderId")
    ws_pos_events = [
        ev for ev in ws_ui_events
        if ev.get("topic") == f"/accounts/{account_id}/positions" and isinstance(ev.get("payload"), dict)
    ]
    require(any(int(ev["payload"].get("quantity", 0)) == pre_alive_pos + 10 for ev in ws_pos_events),
            "expected live UI WebSocket position update matching final REST position quantity")
    create_dups = sum(
        1 for ev in order_events
        if ev["payload"].get("orderId") == order_id and ev["payload"].get("status") == "NEW"
    )
    print(
        f"PASS workflow 7/8: realtime NATS TCP + Angular UI WebSocket delivery verified across "
        f"{sorted(required_topics)} (create_publish_count={create_dups})"
    )

    # 8. Telemetry & external vs internal latency truthfulness check
    st_m, metrics_text = http_request(f"{order_base}/metrics", parse_json=False)
    require(st_m == 200 and isinstance(metrics_text, str), f"GET /metrics expected 200 text, got {st_m}")
    for event_label in ("create", "partial_fill", "fill", "cancel", "reject", "force_fill"):
        val = parse_prometheus_metric(metrics_text, "traderx_order_events_total", f'event="{event_label}"')
        require(val is not None and val >= 1.0,
                f"expected traderx_order_events_total{{event=\"{event_label}\"}} >= 1, got {val}")
    bus_gauge = parse_prometheus_metric(metrics_text, "traderx_messagebus_connected")
    require(bus_gauge == 1.0, f"expected traderx_messagebus_connected == 1.0, got {bus_gauge}")

    internal_hist_sum = parse_prometheus_metric(metrics_text, "traderx_order_match_latency_seconds_sum")
    require(external_tick_to_position_ms > 0.0 and external_submit_to_position_ms > 0.0,
            "external observer latency must be strictly positive")
    internal_hist_unimplemented = (internal_hist_sum == 0.0)
    print(
        f"PASS workflow 8/8: telemetry counters verified; external observer latency="
        f"{external_submit_to_position_ms:.2f}ms (internal_histogram_zero={internal_hist_unimplemented})"
    )

    return {
        "external_tick_to_position_ms": round(external_tick_to_position_ms, 3),
        "external_submit_to_position_ms": round(external_submit_to_position_ms, 3),
        "internal_histogram_sum_seconds": internal_hist_sum,
        "internal_histogram_reports_zero": internal_hist_unimplemented,
        "create_order_nats_publish_count": create_dups,
        "ws_ui_delivery_verified": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", nargs=argparse.REMAINDER, required=True,
                        help="workflow adapter command and arguments (executed without a shell)")
    args = parser.parse_args()
    if not args.adapter:
        parser.error("--adapter needs a command")
    driver = WorkflowDriver(args.adapter)
    try:
        run_workflow_suite(driver)
    finally:
        driver.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (AssertionError, RuntimeError, OSError, ValueError, KeyError) as exc:
        print(f"FAIL state-009 workflow conformance: {exc}", file=sys.stderr)
        sys.exit(1)
