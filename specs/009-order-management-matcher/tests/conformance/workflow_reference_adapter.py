#!/usr/bin/env python3
"""Disposable PostgreSQL + NATS + Java multi-service driver for `workflow_conformance.py`.

Exercises the real generated State 009 JARs (`order-matcher`, `trade-service`,
`trade-processor`, `position-service`) against disposable `postgres:16-alpine` and
`nats:2.10-alpine` containers, speaking native NATS TCP wire protocol via Python stdlib.
Supports both host Java 21 (Linux CI) and containerized Temurin 21 JRE on an isolated
Docker bridge network (macOS / Docker Desktop / OrbStack) with zero `0.0.0.0` host listeners.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import json
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

TEMURIN_JRE21_IMAGE = "eclipse-temurin:21-jre-noble@sha256:24993b031606539deb2743c4623a63285995177fcabbf8f99378a241dddab5f7"
NODE24_ALPINE_IMAGE = "node:24-alpine@sha256:deb5d6677935319519001805859a80efb24b45a7e9e291f574809f3b938eba6f"
POSTGRES16_ALPINE_IMAGE = "postgres:16-alpine@sha256:e7642ac3e515e24afb33f63eb6a21f3326e4c0ae6110129f5ef206ee48502c93"
NATS210_ALPINE_IMAGE = "nats:2.10-alpine@sha256:b83efabe3e7def1e0a4a31ec6e078999bb17c80363f881df35edc70fcb6bb927"

NODE_GATEWAY_JS = r"""
const http = require('node:http');
const state = { prices: {}, reject: false, tradeUrl: process.env.REAL_TRADE_URL };
function send(res, code, obj) {
  if (res.writableEnded || res.destroyed) return;
  const b = Buffer.from(JSON.stringify(obj));
  res.writeHead(code, { 'Content-Type': 'application/json', 'Content-Length': b.length });
  res.end(b);
}
http.createServer((req, res) => {
  const url = (req.url || '/').split('?')[0];
  let chunks = [];
  req.on('error', () => { if (!res.destroyed) res.destroy(); });
  res.on('error', () => {});
  req.on('data', c => chunks.push(c));
  req.on('end', () => {
    const raw = Buffer.concat(chunks);
    if (req.method === 'GET' && url === '/__health') return send(res, 200, { ok: true });
    if (req.method === 'POST' && url === '/__control') {
      let msg = {};
      try {
        msg = JSON.parse(raw.toString('utf8') || '{}');
      } catch (err) {
        return send(res, 400, { error: String(err) });
      }
      if (msg.prices) Object.assign(state.prices, msg.prices);
      if (typeof msg.reject === 'boolean') state.reject = msg.reject;
      return send(res, 200, state);
    }
    if (req.method === 'GET' && url.startsWith('/stocks/')) {
      const t = url.slice('/stocks/'.length).trim().toUpperCase();
      if (!t || t.includes('/')) return send(res, 400, { error: 'invalid ticker' });
      return send(res, 200, { ticker: t, companyName: t + ' Corp' });
    }
    if (req.method === 'GET' && url.startsWith('/account/')) {
      const rawId = url.slice('/account/'.length).trim();
      if (!/^\d+$/.test(rawId)) return send(res, 400, { error: 'invalid account id' });
      const id = Number(rawId);
      return send(res, 200, { id, displayName: 'Account ' + id });
    }
    if (req.method === 'GET' && url.startsWith('/prices/')) {
      const t = url.slice('/prices/'.length).trim().toUpperCase();
      if (!t || t.includes('/')) return send(res, 400, { error: 'invalid ticker' });
      if (!(t in state.prices)) return send(res, 404, { error: 'quote unavailable' });
      return send(res, 200, { ticker: t, price: Number(state.prices[t]) });
    }
    if (req.method === 'POST' && (url === '/trade' || url === '/trade/')) {
      if (state.reject) return send(res, 503, { error: 'injected trade-service outage' });
      const target = new URL('/trade/', state.tradeUrl);
      const inCt = req.headers['content-type'] || 'application/json';
      const upstream = http.request(target, {
        method: 'POST',
        timeout: 10000,
        headers: { 'Content-Type': inCt, 'Content-Length': raw.length },
      }, upRes => {
        const upChunks = [];
        upRes.on('data', d => upChunks.push(d));
        upRes.on('end', () => {
          const body = Buffer.concat(upChunks);
          const outCt = upRes.headers['content-type'] || 'application/json';
          res.writeHead(upRes.statusCode || 502, { 'Content-Type': outCt, 'Content-Length': body.length });
          res.end(body);
        });
      });
      upstream.on('timeout', () => upstream.destroy(new Error('upstream timeout')));
      upstream.on('error', err => send(res, 502, { error: String(err) }));
      upstream.end(raw);
      return;
    }
    send(res, 404, { error: 'unknown route ' + url });
  });
}).listen(18080, '0.0.0.0');
"""


def command(*arguments: str, input_text: str | None = None) -> str:
    result = subprocess.run(arguments, input=input_text, text=True, capture_output=True, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(f"{arguments[0]} failed: {result.stderr[-2000:]}")
    return result.stdout.strip()


def host_java_available() -> bool:
    res = subprocess.run(["java", "-version"], text=True, capture_output=True, timeout=10)
    combined = (res.stdout or "") + "\n" + (res.stderr or "")
    return res.returncode == 0 and "Unable to locate a Java Runtime" not in combined


def free_ports(count: int) -> list[int]:
    listeners: list[socket.socket] = []
    try:
        for _ in range(count):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            listeners.append(sock)
        return [int(sock.getsockname()[1]) for sock in listeners]
    finally:
        for sock in listeners:
            sock.close()


class NatsWireMonitor:
    """Minimal stdlib NATS TCP client with explicit INFO/PING/PONG synchronization."""

    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.sock: socket.socket | None = None
        self.events: list[dict[str, object]] = []
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._pong = threading.Event()
        self._closed = False

    def connect(self) -> None:
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        # Read initial INFO line before sending CONNECT
        buf = b""
        while b"\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("NATS closed connection before INFO")
            buf += chunk
        self.sock.settimeout(1.0)
        self._pong.clear()
        self._send(b'CONNECT {"verbose":false,"pedantic":false,"lang":"python"}\r\n')
        self._send(b"SUB > 1\r\n")
        self._send(b"PING\r\n")
        threading.Thread(target=self._reader_loop, daemon=True).start()
        if not self._pong.wait(timeout=5.0):
            raise RuntimeError("Timed out waiting for NATS PONG after SUB")

    def _send(self, raw: bytes) -> None:
        if self.sock is not None:
            self.sock.sendall(raw)

    def _reader_loop(self) -> None:
        buf = b""
        assert self.sock is not None
        while not self._closed:
            try:
                chunk = self.sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while b"\r\n" in buf:
                    line, rest = buf.split(b"\r\n", 1)
                    if line == b"PING":
                        self._send(b"PONG\r\n")
                        buf = rest
                    elif line == b"PONG":
                        self._pong.set()
                        buf = rest
                    elif line.startswith(b"MSG "):
                        parts = line.decode("utf-8", errors="replace").split()
                        subject = parts[1]
                        nbytes = int(parts[-1])
                        if len(rest) < nbytes + 2:
                            break
                        payload_raw = rest[:nbytes]
                        buf = rest[nbytes + 2:]
                        self._record_message(subject, payload_raw)
                    else:
                        buf = rest
            except socket.timeout:
                continue
            except OSError:
                break

    def _record_message(self, subject: str, payload_raw: bytes) -> None:
        try:
            parsed = json.loads(payload_raw.decode("utf-8"))
        except ValueError:
            parsed = {"raw": payload_raw.decode("utf-8", errors="replace")}
        topic = parsed.get("topic", subject) if isinstance(parsed, dict) else subject
        payload = parsed.get("payload", parsed) if isinstance(parsed, dict) else parsed
        with self._lock:
            self.events.append({"subject": subject, "topic": topic, "payload": payload})

    def publish_json(self, subject: str, body: dict[str, object]) -> None:
        encoded = json.dumps(body).encode("utf-8")
        with socket.create_connection((self.host, self.port), timeout=5) as pub_sock:
            pub_sock.settimeout(5.0)
            buf = b""
            while b"\r\n" not in buf:
                chunk = pub_sock.recv(4096)
                if not chunk:
                    raise RuntimeError("NATS closed connection before INFO during publish")
                buf += chunk
            frame = (
                b'CONNECT {"verbose":false,"pedantic":false,"lang":"python"}\r\n'
                + f"PUB {subject} {len(encoded)}\r\n".encode("utf-8")
                + encoded
                + b"\r\nPING\r\n"
            )
            pub_sock.sendall(frame)
            ack = b""
            while b"PONG\r\n" not in ack:
                chunk = pub_sock.recv(4096)
                if not chunk:
                    break
                ack += chunk

    def drain(self) -> list[dict[str, object]]:
        with self._lock:
            copied = list(self.events)
            self.events.clear()
            return copied

    def close(self) -> None:
        self._closed = True
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


class NatsWebSocketUiMonitor:
    """Stdlib RFC 6455 WebSocket NATS client matching Angular `TradeFeedService` framing."""

    def __init__(self, host: str, port: int, topics: list[str]):
        self.host = host
        self.port = port
        self.topics = topics
        self.sock: socket.socket | None = None
        self.events: list[dict[str, object]] = []
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._pong = threading.Event()
        self._closed = False

    def connect(self) -> None:
        self.sock = socket.create_connection((self.host, self.port), timeout=5)
        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        expected_accept = base64.b64encode(
            hashlib.sha1((ws_key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        handshake = (
            f"GET / HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        self.sock.sendall(handshake)
        header_buf = b""
        while b"\r\n\r\n" not in header_buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("NATS WebSocket closed during HTTP upgrade")
            header_buf += chunk
        head_bytes, leftover = header_buf.split(b"\r\n\r\n", 1)
        head_text = head_bytes.decode("latin1")
        if "101" not in head_text.splitlines()[0] or expected_accept not in head_text:
            raise RuntimeError(f"NATS WebSocket upgrade failed: {head_text}")

        self.sock.settimeout(1.0)
        self._raw_ws_buf = leftover
        self._pending_msg: tuple[str, int] | None = None
        self._pong.clear()
        threading.Thread(target=self._ws_reader_loop, daemon=True).start()

        # Match Angular TradeFeedService.onopen + subscribe() byte-for-byte
        self._send_ws_text('CONNECT {"protocol":1,"verbose":false,"pedantic":false,"echo":false}\r\n')
        for idx, topic in enumerate(self.topics, start=1):
            self._send_ws_text(f"SUB {topic} {idx}\r\n")
        self._send_ws_text("PING\r\n")
        if not self._pong.wait(timeout=5.0):
            raise RuntimeError("Timed out waiting for NATS WebSocket PONG")

    def _send_ws_frame(self, opcode: int, payload: bytes) -> None:
        if self.sock is None:
            return
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | (opcode & 0x0F)])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        with self._write_lock:
            if self.sock is not None:
                self.sock.sendall(bytes(header) + mask + masked)

    def _send_ws_text(self, text: str) -> None:
        self._send_ws_frame(0x1, text.encode("utf-8"))

    def _read_ws_frame(self) -> tuple[int, bytes] | None:
        assert self.sock is not None
        while len(self._raw_ws_buf) < 2:
            chunk = self.sock.recv(65536)
            if not chunk:
                return None
            self._raw_ws_buf += chunk
        b0, b1 = self._raw_ws_buf[0], self._raw_ws_buf[1]
        opcode = b0 & 0x0F
        masked = bool(b1 & 0x80)
        length = b1 & 0x7F
        offset = 2
        if length == 126:
            while len(self._raw_ws_buf) < offset + 2:
                chunk = self.sock.recv(65536)
                if not chunk:
                    return None
                self._raw_ws_buf += chunk
            length = struct.unpack("!H", self._raw_ws_buf[offset:offset + 2])[0]
            offset += 2
        elif length == 127:
            while len(self._raw_ws_buf) < offset + 8:
                chunk = self.sock.recv(65536)
                if not chunk:
                    return None
                self._raw_ws_buf += chunk
            length = struct.unpack("!Q", self._raw_ws_buf[offset:offset + 8])[0]
            offset += 8
        mask_key = b""
        if masked:
            while len(self._raw_ws_buf) < offset + 4:
                chunk = self.sock.recv(65536)
                if not chunk:
                    return None
                self._raw_ws_buf += chunk
            mask_key = self._raw_ws_buf[offset:offset + 4]
            offset += 4
        while len(self._raw_ws_buf) < offset + length:
            chunk = self.sock.recv(65536)
            if not chunk:
                return None
            self._raw_ws_buf += chunk
        payload = self._raw_ws_buf[offset:offset + length]
        self._raw_ws_buf = self._raw_ws_buf[offset + length:]
        if masked:
            payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        return opcode, payload

    def _ws_reader_loop(self) -> None:
        while not self._closed:
            try:
                frame = self._read_ws_frame()
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 0x8:
                    break
                if opcode == 0x9:
                    self._send_ws_frame(0xA, payload)
                elif opcode in {0x1, 0x2}:
                    self._consume_nats_bytes(payload)
            except socket.timeout:
                continue
            except OSError:
                break

    def _consume_nats_bytes(self, chunk: bytes) -> None:
        if not hasattr(self, "_nats_raw_buf"):
            self._nats_raw_buf = b""
        self._nats_raw_buf += chunk
        while True:
            if self._pending_msg is not None:
                subject, nbytes = self._pending_msg
                if len(self._nats_raw_buf) < nbytes + 2:
                    return
                body = self._nats_raw_buf[:nbytes]
                self._nats_raw_buf = self._nats_raw_buf[nbytes + 2:]
                self._pending_msg = None
                try:
                    parsed = json.loads(body.decode("utf-8"))
                except ValueError:
                    parsed = {"raw": body.decode("utf-8", errors="replace")}
                payload = parsed.get("payload", parsed) if isinstance(parsed, dict) else parsed
                with self._lock:
                    self.events.append({"subject": subject, "topic": subject, "payload": payload})
                continue
            idx = self._nats_raw_buf.find(b"\r\n")
            if idx < 0:
                return
            line = self._nats_raw_buf[:idx]
            self._nats_raw_buf = self._nats_raw_buf[idx + 2:]
            if line == b"PING":
                self._send_ws_text("PONG\r\n")
            elif line == b"PONG":
                self._pong.set()
            elif line.startswith(b"MSG "):
                parts = line.decode("utf-8", errors="replace").split()
                if len(parts) >= 4:
                    self._pending_msg = (parts[1], int(parts[-1]))

    def drain(self) -> list[dict[str, object]]:
        with self._lock:
            copied = list(self.events)
            self.events.clear()
            return copied

    def close(self) -> None:
        self._closed = True
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


MAX_GATEWAY_BODY_BYTES = 16 * 1024 * 1024
_MAX_CHUNK_HEADER_LINE = 65536
_MAX_TRAILER_LINES = 64
_HEX_DIGITS = frozenset(b"0123456789abcdefABCDEF")


def _read_exact(rfile: object, size: int) -> bytes:
    if size <= 0:
        return b""
    buf = bytearray()
    while len(buf) < size:
        piece = rfile.read(size - len(buf))
        if not piece:
            raise ValueError(f"truncated HTTP body (expected {size} bytes, got {len(buf)})")
        buf.extend(piece)
    return bytes(buf)


class GatewayHTTPServer(http.server.ThreadingHTTPServer):
    """High-backlog, non-blocking HTTP/1.1 server for re-entrant matcher <-> trade-service calls."""

    daemon_threads = True
    block_on_close = False
    request_queue_size = 128


def read_http_request_body(
    headers: object,
    rfile: object,
    max_bytes: int = MAX_GATEWAY_BODY_BYTES,
    request_version: str = "HTTP/1.1",
) -> bytes:
    """Decode an HTTP request body supporting both Content-Length and RFC 9112 chunked framing."""
    raw_te_values = headers.get_all("Transfer-Encoding") or []
    if raw_te_values:
        if request_version < "HTTP/1.1":
            raise ValueError("Transfer-Encoding is not permitted in HTTP/1.0 requests")
        if headers.get("Content-Length") is not None:
            raise ValueError("conflicting Transfer-Encoding and Content-Length headers")
        codings = [c.strip(" \t").lower() for raw_te in raw_te_values for c in raw_te.split(",") if c.strip(" \t")]
        if codings != ["chunked"]:
            raise ValueError(f"unsupported Transfer-Encoding: {','.join(codings) or '<empty>'}")
        out = bytearray()
        while True:
            line = rfile.readline(_MAX_CHUNK_HEADER_LINE + 1)
            if not line or len(line) > _MAX_CHUNK_HEADER_LINE or not line.endswith(b"\r\n") or b"\r" in line[:-2]:
                raise ValueError("malformed or truncated chunk size line")
            size_token = line[:-2].split(b";", 1)[0].strip(b" \t")
            if not size_token or not all(b in _HEX_DIGITS for b in size_token):
                raise ValueError("invalid hexadecimal chunk size")
            chunk_size = int(size_token, 16)
            if len(out) + chunk_size > max_bytes:
                raise ValueError(f"chunked request body exceeds {max_bytes} bytes")
            if chunk_size == 0:
                for _ in range(_MAX_TRAILER_LINES + 1):
                    trailer = rfile.readline(_MAX_CHUNK_HEADER_LINE + 1)
                    if (
                        not trailer
                        or len(trailer) > _MAX_CHUNK_HEADER_LINE
                        or not trailer.endswith(b"\r\n")
                        or b"\r" in trailer[:-2]
                    ):
                        raise ValueError("malformed or truncated chunk trailer")
                    if trailer == b"\r\n":
                        return bytes(out)
                raise ValueError("chunk trailer count exceeded limit")
            out.extend(_read_exact(rfile, chunk_size))
            if _read_exact(rfile, 2) != b"\r\n":
                raise ValueError("chunk payload missing trailing CRLF")

    cl_values = headers.get_all("Content-Length") or []
    if not cl_values:
        return b""
    distinct = {v.strip(" \t") for v in cl_values}
    if len(distinct) != 1:
        raise ValueError("conflicting duplicate Content-Length headers")
    cl_token = next(iter(distinct))
    if not cl_token or not cl_token.isascii() or not cl_token.isdigit():
        raise ValueError("invalid Content-Length header")
    length = int(cl_token)
    if length > max_bytes:
        raise ValueError(f"request body exceeds {max_bytes} bytes")
    return _read_exact(rfile, length)


def sync_handler_connection_policy(handler: http.server.BaseHTTPRequestHandler) -> None:
    """Honor multi-token Connection headers (e.g. 'Connection: TE, close') per RFC 9110 section 7.6.1."""
    tokens = {
        tok.strip(" \t").lower()
        for raw_conn in (handler.headers.get_all("Connection") or [])
        for tok in raw_conn.split(",")
        if tok.strip(" \t")
    }
    if "close" in tokens:
        handler.close_connection = True


class SupportAndFaultGateway(http.server.BaseHTTPRequestHandler):
    """Localhost-only HTTP/1.1 support & fault gateway used when host Java 21 runs directly."""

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
        sync_handler_connection_policy(self)
        try:
            _ = read_http_request_body(self.headers, self.rfile, request_version=self.request_version)
        except ValueError as err:
            self.close_connection = True
            self._json(400, {"error": str(err)})
            return
        path = self.path.split("?", 1)[0]
        if path == "/__health":
            self._json(200, {"ok": True})
            return
        if path.startswith("/stocks/"):
            ticker = path[len("/stocks/"):].strip().upper()
            if not ticker or "/" in ticker:
                self._json(400, {"error": "invalid ticker"})
                return
            self._json(200, {"ticker": ticker, "companyName": f"{ticker} Corp"})
            return
        if path.startswith("/account/"):
            raw_id = path[len("/account/"):].strip()
            if not raw_id.isascii() or not raw_id.isdigit():
                self._json(400, {"error": "invalid account id"})
                return
            acc_id = int(raw_id)
            self._json(200, {"id": acc_id, "displayName": f"Account {acc_id}"})
            return
        if path.startswith("/prices/"):
            ticker = path[len("/prices/"):].strip().upper()
            if not ticker or "/" in ticker:
                self._json(400, {"error": "invalid ticker"})
                return
            price = self.server.prices.get(ticker)
            if price is None:
                self._json(404, {"error": "quote unavailable"})
            else:
                self._json(200, {"ticker": ticker, "price": float(price)})
            return
        self._json(404, {"error": f"unknown route {path}"})

    def do_POST(self) -> None:
        sync_handler_connection_policy(self)
        try:
            raw = read_http_request_body(self.headers, self.rfile, request_version=self.request_version)
        except ValueError as err:
            self.close_connection = True
            self._json(400, {"error": str(err)})
            return
        path = self.path.split("?", 1)[0]
        if path not in {"/trade", "/trade/"}:
            self._json(404, {"error": f"unknown route {path}"})
            return
        if self.server.reject_submissions:
            self._json(503, {"error": "injected trade-service outage"})
            return
        content_type = self.headers.get("Content-Type") or "application/json"
        req = urllib.request.Request(
            f"{self.server.real_trade_url.rstrip('/')}/trade/",
            method="POST",
            data=raw,
            headers={
                "Content-Type": content_type,
                "Content-Length": str(len(raw)),
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read()
                resp_ct = resp.headers.get("Content-Type") or "application/json"
                self._send_bytes(resp.status, resp_ct, body)
        except urllib.error.HTTPError as err:
            try:
                body = err.read()
                code = err.code
                err_ct = err.headers.get("Content-Type") or "application/json"
            finally:
                err.close()
            self._send_bytes(code, err_ct, body)
        except (urllib.error.URLError, OSError) as err:
            self._json(502, {"error": str(err)})

    def _send_bytes(self, code: int, content_type: str, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if self.close_connection:
            self.send_header("Connection", "close")
        elif self.request_version == "HTTP/1.0":
            self.send_header("Connection", "keep-alive")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: dict[str, object]) -> None:
        self._send_bytes(code, "application/json", json.dumps(payload).encode("utf-8"))


class WorkflowReferenceAdapter:
    SERVICES = ("trade-service", "trade-processor", "position-service", "order-matcher")

    def __init__(self, target_root: Path, service_overrides: dict[str, Path] | None = None):
        self.target = target_root.resolve()
        self.jars: dict[str, Path] = {}
        self.native_binaries: dict[str, Path] = {}
        overrides = service_overrides or {}
        for svc in self.SERVICES:
            if svc in overrides:
                chosen = overrides[svc].resolve()
                if chosen.suffix == ".jar":
                    self.jars[svc] = chosen
                else:
                    self.native_binaries[svc] = chosen
                continue
            jar_candidates = [
                p for base_dir in (self.target / svc / "build/libs", self.target / "services" / svc / "build/libs")
                if base_dir.is_dir()
                for p in base_dir.glob("*.jar")
                if not p.name.endswith("-plain.jar")
            ]
            rust_candidate = self.target / "target/release" / svc
            if len(jar_candidates) == 1:
                self.jars[svc] = jar_candidates[0]
            elif rust_candidate.is_file():
                self.native_binaries[svc] = rust_candidate
            else:
                raise RuntimeError(
                    f"Build {svc} artifact first; expected executable JAR under {svc}/build/libs or binary at target/release/{svc}"
                )
        self.use_container_jre = bool(self.jars) and not host_java_available()
        self.network_name: str | None = None
        self.pg_container: str | None = None
        self.nats_container: str | None = None
        self.gateway_container: str | None = None
        self.gateway_ctrl_url: str | None = None
        self.service_containers: list[str] = []
        self.nats_monitor: NatsWireMonitor | None = None
        self.nats_ws_monitor: NatsWebSocketUiMonitor | None = None
        self.gateway: http.server.ThreadingHTTPServer | None = None
        self.processes: list[subprocess.Popen] = []
        self.logs: list[object] = []
        self.workspace: tempfile.TemporaryDirectory | None = None

    def prepare(self) -> dict[str, object]:
        self.cleanup()
        self.workspace = tempfile.TemporaryDirectory(prefix="traderx-state009-workflow-")
        net_args: list[str] = []
        if self.use_container_jre:
            self.network_name = f"traderx-wf-{uuid.uuid4().hex[:10]}"
            command("docker", "network", "create", self.network_name)
            net_args = ["--network", self.network_name]

        self.pg_container = command(
            "docker", "run", "--rm", "-d",
            "--label", "traderx.service=postgres",
            *net_args,
            *(["--network-alias", "postgres"] if self.use_container_jre else []),
            "-e", "POSTGRES_PASSWORD=state009-workflow",
            "-e", "POSTGRES_DB=traderx",
            "-p", "127.0.0.1::5432",
            POSTGRES16_ALPINE_IMAGE,
        )
        for _ in range(60):
            try:
                self._sql("SELECT 1;")
                break
            except RuntimeError:
                time.sleep(0.5)
        else:
            raise RuntimeError("Disposable PostgreSQL did not become ready")
        self.pg_port = command("docker", "port", self.pg_container, "5432/tcp").rsplit(":", 1)[1]
        pg_init_candidates = [
            self.target / "conformance/state-009/fresh-init.sql",
            self.target / "postgres-database-replacement/postgres-init/initialSchema.sql",
            Path(__file__).parent / "fresh-init.sql",
        ]
        pg_init = next((p for p in pg_init_candidates if p.is_file()), None)
        if pg_init is None:
            raise RuntimeError("PostgreSQL fresh-init.sql schema fixture not found")
        self._sql(pg_init.read_text(encoding="utf-8"))

        self.nats_container = command(
            "docker", "run", "--rm", "-d",
            "--label", "traderx.service=nats",
            "--entrypoint", "sh",
            *net_args,
            *(["--network-alias", "nats"] if self.use_container_jre else []),
            "-p", "127.0.0.1::4222",
            "-p", "127.0.0.1::9222",
            NATS210_ALPINE_IMAGE,
            "-c", 'printf "port: 4222\\nwebsocket {\\n  port: 9222\\n  no_tls: true\\n}\\n" >/tmp/nats.conf && exec nats-server -c /tmp/nats.conf',
        )
        self.nats_port = int(command("docker", "port", self.nats_container, "4222/tcp").rsplit(":", 1)[1])
        self.nats_ws_port = int(command("docker", "port", self.nats_container, "9222/tcp").rsplit(":", 1)[1])
        for _ in range(60):
            try:
                with socket.create_connection(("127.0.0.1", self.nats_port), timeout=1) as probe:
                    probe.settimeout(1.0)
                    greeting = probe.recv(64)
                    if greeting.startswith(b"INFO "):
                        break
            except OSError:
                pass
            time.sleep(0.25)
        else:
            nats_logs = subprocess.run(["docker", "logs", self.nats_container], text=True, capture_output=True).stdout
            raise RuntimeError(f"Disposable NATS broker did not become ready: {nats_logs[-1000:]}")

        self.nats_monitor = NatsWireMonitor("127.0.0.1", self.nats_port)
        self.nats_monitor.connect()
        ws_topics = [
            "/orders",
            "/accounts/22214/orders",
            "/accounts/22214/trades",
            "/accounts/22214/positions",
            "/accounts/999999/trades",
            "/accounts/999999/positions",
        ]
        last_ws_err: Exception | None = None
        for _ in range(25):
            candidate_ws = NatsWebSocketUiMonitor("127.0.0.1", self.nats_ws_port, ws_topics)
            try:
                candidate_ws.connect()
                self.nats_ws_monitor = candidate_ws
                break
            except (OSError, RuntimeError) as exc:
                last_ws_err = exc
                candidate_ws.close()
                time.sleep(0.25)
        else:
            raise RuntimeError(f"Disposable NATS WebSocket listener did not become ready: {last_ws_err}")
        return {"contract_version": 1}

    def _sql(self, sql_text: str) -> str:
        assert self.pg_container is not None
        return command(
            "docker", "exec", "-i", self.pg_container,
            "psql", "-U", "postgres", "-d", "traderx", "-v", "ON_ERROR_STOP=1",
            input_text=sql_text,
        )

    def start(self) -> dict[str, object]:
        if not self.pg_container or not self.nats_container or not self.workspace:
            raise RuntimeError("prepare must precede start")

        if not self.use_container_jre:
            self.gateway = GatewayHTTPServer(("127.0.0.1", 0), SupportAndFaultGateway)
            self.gateway.prices = {}
            self.gateway.reject_submissions = False

        trade_port, proc_port, pos_port, order_port = free_ports(4)

        if self.use_container_jre:
            assert self.network_name is not None
            self.gateway_container = command(
                "docker", "run", "--rm", "-d",
                "--network", self.network_name,
                "--network-alias", "gateway",
                "-e", f"REAL_TRADE_URL=http://trade-service:{trade_port}",
                "-p", "127.0.0.1::18080",
                NODE24_ALPINE_IMAGE,
                "node", "-e", NODE_GATEWAY_JS,
            )
            gw_host_port = command("docker", "port", self.gateway_container, "18080/tcp").rsplit(":", 1)[1]
            self.gateway_ctrl_url = f"http://127.0.0.1:{gw_host_port}/__control"
            self._wait_http(f"http://127.0.0.1:{gw_host_port}/__health", "gateway")
            gw_url = "http://gateway:18080"
            jdbc = "jdbc:postgresql://postgres:5432/traderx"
            nats_url = "nats://nats:4222"
        else:
            assert self.gateway is not None
            self.gateway.real_trade_url = f"http://127.0.0.1:{trade_port}"
            threading.Thread(target=self.gateway.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
            gw_url = f"http://127.0.0.1:{self.gateway.server_port}"
            jdbc = f"jdbc:postgresql://127.0.0.1:{self.pg_port}/traderx"
            nats_url = f"nats://127.0.0.1:{self.nats_port}"

        common_db = [
            f"--spring.datasource.url={jdbc}",
            "--spring.datasource.username=postgres",
            "--spring.datasource.password=state009-workflow",
            "--management.otlp.metrics.export.enabled=false",
        ]

        self._spawn("trade-service", trade_port, [
            f"--server.port={trade_port}",
            f"--nats.address={nats_url}",
            f"--reference.data.service.url={gw_url}",
            f"--account.service.url={gw_url}",
            f"--price.service.url={gw_url}",
            "--management.otlp.metrics.export.enabled=false",
        ], f"http://127.0.0.1:{trade_port}/system/health")

        self._spawn("trade-processor", proc_port, [
            f"--server.port={proc_port}",
            f"--nats.address={nats_url}",
            *common_db,
        ], f"http://127.0.0.1:{proc_port}/system/health")

        self._spawn("position-service", pos_port, [
            f"--server.port={pos_port}",
            *common_db,
        ], f"http://127.0.0.1:{pos_port}/positions/22214")

        self._spawn("order-matcher", order_port, [
            f"--server.port={order_port}",
            f"--nats.address={nats_url}",
            "--order.matcher.seed-enabled=false",
            "--order.matcher.tick-ms=60000",
            f"--order.matcher.price-service-url={gw_url}",
            f"--order.matcher.trade-service-url={gw_url}/trade/",
            *common_db,
        ], f"http://127.0.0.1:{order_port}/health")

        return {
            "order_base_url": f"http://127.0.0.1:{order_port}",
            "trade_base_url": f"http://127.0.0.1:{trade_port}",
            "position_base_url": f"http://127.0.0.1:{pos_port}",
        }

    def _wait_http(self, url: str, name: str) -> None:
        for _ in range(60):
            try:
                with urllib.request.urlopen(url, timeout=1) as resp:
                    if resp.status == 200:
                        return
            except (OSError, urllib.error.HTTPError):
                time.sleep(0.25)
        raise RuntimeError(f"{name} did not become ready at {url}")

    def _spawn(self, name: str, port: int, spring_args: list[str], ready_url: str) -> None:
        assert self.workspace is not None
        if name in self.native_binaries:
            log_handle = open(Path(self.workspace.name) / f"{name}.log", "w+", encoding="utf-8")
            self.logs.append(log_handle)
            proc = subprocess.Popen(
                [str(self.native_binaries[name]), "--server.address=127.0.0.1", *spring_args],
                stdout=log_handle,
                stderr=subprocess.STDOUT,
            )
            self.processes.append(proc)
            for _ in range(120):
                if proc.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(ready_url, timeout=1) as resp:
                        if resp.status == 200:
                            return
                except (OSError, urllib.error.HTTPError):
                    time.sleep(0.25)
            log_handle.seek(0)
            raise RuntimeError(f"{name} binary failed to become ready: {log_handle.read()[-2500:]}")
        if not self.use_container_jre:
            log_handle = open(Path(self.workspace.name) / f"{name}.log", "w+", encoding="utf-8")
            self.logs.append(log_handle)
            proc = subprocess.Popen(
                ["java", "-jar", str(self.jars[name]), "--server.address=127.0.0.1", *spring_args],
                stdout=log_handle,
                stderr=subprocess.STDOUT,
            )
            self.processes.append(proc)
            for _ in range(120):
                if proc.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(ready_url, timeout=1) as resp:
                        if resp.status == 200:
                            return
                except (OSError, urllib.error.HTTPError):
                    time.sleep(0.5)
            log_handle.seek(0)
            raise RuntimeError(f"{name} failed to become ready: {log_handle.read()[-2500:]}")

        assert self.network_name is not None
        cid = command(
            "docker", "run", "--rm", "-d",
            "--label", f"traderx.service={name}",
            "--network", self.network_name,
            "--network-alias", name,
            "-p", f"127.0.0.1:{port}:{port}",
            "-v", f"{self.jars[name]}:/app/app.jar:ro",
            TEMURIN_JRE21_IMAGE,
            "java", "-jar", "/app/app.jar", *spring_args,
        )
        self.service_containers.append(cid)
        for _ in range(120):
            try:
                with urllib.request.urlopen(ready_url, timeout=1) as resp:
                    if resp.status == 200:
                        return
            except (OSError, urllib.error.HTTPError):
                time.sleep(0.5)
        logs = subprocess.run(["docker", "logs", cid], text=True, capture_output=True).stdout
        raise RuntimeError(f"{name} container failed to become ready: {logs[-2500:]}")

    def _control_gateway(self, payload: dict[str, object]) -> None:
        assert self.gateway_ctrl_url is not None
        req = urllib.request.Request(
            self.gateway_ctrl_url,
            method="POST",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            resp.read()

    def emit_price_tick(self, security: str, price: str) -> dict[str, object]:
        assert self.nats_monitor is not None
        ticker = security.strip().upper()
        if self.use_container_jre:
            self._control_gateway({"prices": {ticker: str(price)}})
        else:
            assert self.gateway is not None
            self.gateway.prices[ticker] = str(price)
        subject = f"pricing.{ticker}"
        self.nats_monitor.publish_json(subject, {
            "topic": subject,
            "type": "PriceTick",
            "from": "price-publisher",
            "payload": {"ticker": ticker, "price": float(price)},
        })
        return {"ok": True}

    def set_trade_fault(self, reject_submissions: bool) -> dict[str, object]:
        flag = bool(reject_submissions)
        if self.use_container_jre:
            self._control_gateway({"reject": flag})
        else:
            assert self.gateway is not None
            self.gateway.reject_submissions = flag
        return {"reject_submissions": flag}

    def get_rollback_count(self) -> dict[str, object]:
        assert self.pg_container is not None
        out = command(
            "docker", "exec", self.pg_container,
            "psql", "-U", "postgres", "-d", "traderx", "-tAc",
            "SELECT pg_stat_clear_snapshot(); SELECT COALESCE(xact_rollback, 0) FROM pg_stat_database WHERE datname = 'traderx';",
        )
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        return {"xact_rollback": int(lines[-1] if lines else "0")}

    def inject_unbookable_trade(self, account_id: int, security: str, side: str, quantity: int, price: str) -> dict[str, object]:
        """Publish a NatsEnvelope<TradeOrder> with an invalid account FK so trade-processor hits a real DB rollback."""
        assert self.nats_monitor is not None
        self.nats_monitor.publish_json("/trades", {
            "topic": "/trades",
            "type": "TradeOrder",
            "from": "trade-service",
            "payload": {
                "accountId": int(account_id),
                "security": security.strip().upper(),
                "side": side,
                "quantity": int(quantity),
                "price": float(price),
            },
        })
        # Allow PostgreSQL 16 PGSTAT_MIN_INTERVAL (1000ms) to elapse on the pooled HikariCP backend
        # so the next sentinel trade command flushes PendingBackendStats.xact_rollback to pg_stat_database.
        time.sleep(1.1)
        return {"injected": True}

    def drain_events(self) -> dict[str, object]:
        events = self.nats_monitor.drain() if self.nats_monitor else []
        ws_events = self.nats_ws_monitor.drain() if self.nats_ws_monitor else []
        return {"events": events, "ws_events": ws_events}

    def cleanup(self) -> dict[str, object]:
        for proc in reversed(self.processes):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        self.processes.clear()
        for handle in self.logs:
            try:
                handle.close()
            except OSError:
                pass
        self.logs.clear()
        if self.gateway:
            self.gateway.shutdown()
            self.gateway.server_close()
            self.gateway = None
        if self.nats_ws_monitor:
            self.nats_ws_monitor.close()
            self.nats_ws_monitor = None
        if self.nats_monitor:
            self.nats_monitor.close()
            self.nats_monitor = None
        for cid in (*reversed(self.service_containers), self.gateway_container, self.nats_container, self.pg_container):
            if cid:
                subprocess.run(["docker", "rm", "-f", cid], capture_output=True, timeout=30)
        self.service_containers.clear()
        self.gateway_container = None
        self.nats_container = None
        self.pg_container = None
        if self.network_name:
            subprocess.run(["docker", "network", "rm", self.network_name], capture_output=True, timeout=30)
            self.network_name = None
        if self.workspace:
            self.workspace.cleanup()
            self.workspace = None
        return {}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-root", required=True, type=Path)
    parser.add_argument("--service-binary", action="append", default=[],
                        help="optional <service>=<path> override for hybrid Java/Rust pilot runs")
    args = parser.parse_args()
    overrides: dict[str, Path] = {}
    for item in args.service_binary:
        if "=" not in item:
            parser.error(f"invalid --service-binary {item!r}; expected <service>=<path>")
        svc_name, svc_path = item.split("=", 1)
        overrides[svc_name.strip()] = Path(svc_path)
    adapter = WorkflowReferenceAdapter(args.target_root, service_overrides=overrides)
    try:
        for line in sys.stdin:
            try:
                request = json.loads(line)
                op = request.pop("operation")
                if op not in {"prepare", "start", "emit_price_tick", "set_trade_fault", "get_rollback_count", "inject_unbookable_trade", "drain_events", "cleanup"}:
                    raise ValueError(f"Unknown workflow adapter operation: {op}")
                response = getattr(adapter, op)(**request)
            except Exception as exc:
                response = {"error": str(exc)}
            print(json.dumps(response), flush=True)
    finally:
        adapter.cleanup()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    main()
