"""transport/ws_client.py — Persistent WebSocket client for the AI Bridge.

Replaces v1's socket-per-call TCP client. Holds one long-lived WebSocket
connection to the SketchUp Ruby plugin and speaks JSON-RPC 2.0.

Hardening over the prototype:
  * configurable per-request timeout
  * automatic reconnect on transient errors (broken pipe, server restart)
  * request-id correlation: response is always matched to its request,
    so out-of-order events / server-pushed notifications cannot poison a
    `send_request` call
  * structured exception classes (`BridgeError`, `BridgeTimeout`, `BridgeConnectionError`)
    instead of raw `RuntimeError`
  * JSON-RPC 2.0 compliant error parsing: handles both spec-shaped
    `{"code": int, "message": str, "data": ...}` and legacy string errors

The implementation stays SYNCHRONOUS because the SketchUp side processes
ops on the main UI thread one at a time. Async would not buy us throughput
here; it would just complicate the call sites.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any

from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.sync.client import connect as ws_connect

# Use core logger if available, else fall back to print.
try:
    from su_mcp_bridge.core.logger import get_logger

    log = get_logger(__name__)
except Exception:  # pragma: no cover -- core not yet importable during install
    import logging

    log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class BridgeError(RuntimeError):
    """Base class for all SketchUp-bridge transport errors."""

    def __init__(self, message: str, code: int | None = None, data: Any = None):
        super().__init__(message)
        self.code = code
        self.data = data

    def __repr__(self) -> str:
        return f"BridgeError(code={self.code}, message={self.args[0]!r})"


class BridgeTimeout(BridgeError):
    """Raised when a request does not receive a response within the timeout."""


class BridgeConnectionError(BridgeError):
    """Raised when we cannot establish or recover the WebSocket connection."""


# ---------------------------------------------------------------------------
# Port discovery
# ---------------------------------------------------------------------------

DEFAULT_BRIDGE_PORT: int = 9876
DEFAULT_PORT_RANGE: int = 10


def _parse_valid_port(raw: str | None) -> int | None:
    """Return an integer TCP port (1..65535) if *raw* parses cleanly, else None."""
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        value = int(text)
    except ValueError:
        return None
    if 1 <= value <= 65535:
        return value
    return None


def resolve_bridge_port(
    port: int | None = None,
    *,
    default_port: int = DEFAULT_BRIDGE_PORT,
    port_file: str | os.PathLike[str] | None = None,
) -> int:
    """Resolve the SketchUp bridge TCP port.

    Precedence (highest to lowest):
      1. Explicit *port* argument (when not None).
      2. ``SKETCHUP_PORT`` environment variable (when set to a valid port 1..65535).
      3. Active port file ``~/.su_mcp_port`` (or *port_file*, when present and valid).
      4. *default_port* (9876).
    """
    if port is not None:
        return int(port)

    env_raw = os.environ.get("SKETCHUP_PORT")
    if env_raw is not None and env_raw.strip():
        env_port = _parse_valid_port(env_raw)
        if env_port is not None:
            return env_port
        log.warning("Ignoring invalid SKETCHUP_PORT value: %r", env_raw)

    resolved_file = (
        os.fspath(port_file)
        if port_file is not None
        else os.path.join(os.path.expanduser("~"), ".su_mcp_port")
    )
    if os.path.isfile(resolved_file):
        try:
            with open(resolved_file, encoding="utf-8") as f:
                file_port = _parse_valid_port(f.read())
            if file_port is not None:
                return file_port
            log.warning("Ignoring invalid port in %s", resolved_file)
        except OSError as exc:
            log.debug("Could not read port file %s: %s", resolved_file, exc)

    return default_port


def candidate_bridge_ports(
    port: int | None = None,
    *,
    default_port: int | None = None,
    port_range: int | None = None,
    port_file: str | os.PathLike[str] | None = None,
) -> list[int]:
    """Return ordered TCP ports to try when connecting to the SketchUp bridge.

    If an explicit *port* or valid ``SKETCHUP_PORT`` environment variable is supplied,
    only that port is returned. Otherwise returns the port from ``~/.su_mcp_port``
    (if valid) followed by the default port range (``9876..9885``) so a stale
    ``~/.su_mcp_port`` file falls back cleanly to the live SketchUp bridge.
    """
    if port is not None:
        return [int(port)]

    env_raw = os.environ.get("SKETCHUP_PORT")
    if env_raw is not None and env_raw.strip():
        env_port = _parse_valid_port(env_raw)
        if env_port is not None:
            return [env_port]

    base_port = DEFAULT_BRIDGE_PORT if default_port is None else int(default_port)
    span = DEFAULT_PORT_RANGE if port_range is None else int(port_range)
    primary = resolve_bridge_port(None, default_port=base_port, port_file=port_file)
    ports: list[int] = [primary]
    for p in range(base_port, base_port + max(1, span)):
        if p not in ports:
            ports.append(p)
    return ports


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class SketchUpWSClient:
    """Synchronous JSON-RPC 2.0 client over a persistent WebSocket.

    Typical usage:
        with SketchUpWSClient() as client:
            client.send_request("ping")
            client.send_request("ops.wall.create", {...})

    Or manual:
        client = SketchUpWSClient()
        client.connect()
        ...
        client.disconnect()
    """

    DEFAULT_TIMEOUT_S: float = 30.0
    HANDSHAKE_TIMEOUT_S: float = 5.0
    MAX_RECONNECT_ATTEMPTS: int = 3
    RECONNECT_BACKOFF_S: float = 0.5

    # Adaptive timeout constants — used by batch_timeout() below.
    _BATCH_BASE_S: float = 15.0  # minimum for any batch
    _BATCH_PER_OP_S: float = 0.8  # extra seconds per sub-op
    _BATCH_MAX_S: float = 300.0  # hard cap (5 min)

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        *,
        port_file: str | os.PathLike[str] | None = None,
    ):
        # Precedence: explicit port= -> SKETCHUP_PORT env -> ~/.su_mcp_port -> 9876..9885
        candidates = candidate_bridge_ports(port, port_file=port_file)
        resolved_port = candidates[0]

        self.host = host
        self.port = resolved_port
        self.uri = f"ws://{host}:{resolved_port}"
        self._candidate_ports: list[int] = candidates
        self.timeout = timeout
        self._ws = None
        # Buffer for out-of-order or server-pushed messages we haven't claimed yet.
        self._pending: dict[str, dict[str, Any]] = {}

    # -- context manager -----------------------------------------------------

    def __enter__(self) -> SketchUpWSClient:
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.disconnect()

    @classmethod
    def batch_timeout(cls, n_ops: int) -> float:
        """Return a timeout (seconds) scaled to the number of batch sub-ops.

        Use this as the `timeout` arg when calling send_request for ops.batch
        to prevent false timeouts on large model builds.

        Examples:
            10 ops  →  23 s
            50 ops  →  55 s
            200 ops → 175 s
            500 ops → 300 s (capped)
        """
        return min(cls._BATCH_BASE_S + n_ops * cls._BATCH_PER_OP_S, cls._BATCH_MAX_S)

    # -- lifecycle -----------------------------------------------------------

    def connect(self) -> None:
        """Open the WebSocket. Idempotent: no-op if already connected.

        When the port came from ``~/.su_mcp_port`` rather than an explicit override,
        falls back across the default port range (``9876..9885``) if the port file
        is stale and does not answer.
        """
        if self._ws is not None:
            return
        last_err: Exception | None = None
        ports_to_try = list(self._candidate_ports)
        if self.port in ports_to_try:
            ports_to_try.remove(self.port)
        ports_to_try.insert(0, self.port)

        fallback_mode = len(ports_to_try) > 1
        probe_timeout = (
            min(self.HANDSHAKE_TIMEOUT_S, 1.5) if fallback_mode else self.HANDSHAKE_TIMEOUT_S
        )

        for attempt in range(1, self.MAX_RECONNECT_ATTEMPTS + 1):
            for idx, cand_port in enumerate(ports_to_try):
                cand_uri = f"ws://{self.host}:{cand_port}"
                try:
                    self._ws = ws_connect(
                        cand_uri,
                        open_timeout=probe_timeout
                        if (fallback_mode and idx > 0)
                        else self.HANDSHAKE_TIMEOUT_S,
                    )
                    if cand_port != self.port:
                        log.warning(
                            "Port %d did not answer (stale port file); connected on fallback %s",
                            self.port,
                            cand_uri,
                        )
                        self.port = cand_port
                        self.uri = cand_uri
                    else:
                        log.info("Connected to bridge at %s (attempt %d)", cand_uri, attempt)
                    return
                except (OSError, WebSocketException) as e:
                    last_err = e
                    log.debug("Connect probe to %s failed (%s)", cand_uri, e)
            if attempt < self.MAX_RECONNECT_ATTEMPTS:
                backoff = self.RECONNECT_BACKOFF_S * attempt
                log.warning(
                    "Connect to %s failed (%s); retrying in %.1fs",
                    self.uri,
                    last_err,
                    backoff,
                )
                time.sleep(backoff)
        tried_desc = (
            f"{self.uri} (and fallback ports {ports_to_try[1:]})" if fallback_mode else self.uri
        )
        raise BridgeConnectionError(
            f"Could not connect to SketchUp bridge at {tried_desc} after "
            f"{self.MAX_RECONNECT_ATTEMPTS} attempts: {last_err}"
        ) from last_err

    def disconnect(self) -> None:
        """Close the WebSocket. Idempotent."""
        if self._ws is None:
            return
        try:
            self._ws.close()
        except Exception as e:
            log.debug("disconnect: ignoring close error: %s", e)
        self._ws = None
        self._pending.clear()

    @property
    def is_connected(self) -> bool:
        return self._ws is not None

    # -- request/response ----------------------------------------------------

    def send_request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Send a JSON-RPC 2.0 request and block until the matching response.

        Args:
            method: JSON-RPC method name, e.g. "ops.wall.create".
            params: optional params dict. Defaults to {}.
            timeout: per-call override of the client's default timeout.

        Returns:
            The `result` field of the JSON-RPC response (a dict / list / scalar).

        Raises:
            BridgeError: server returned a JSON-RPC error.
            BridgeTimeout: no matching response within timeout.
            BridgeConnectionError: connection was lost and could not be re-established.
        """
        if self._ws is None:
            self.connect()

        req_id = str(uuid.uuid4())
        payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        }
        wire = json.dumps(payload, separators=(",", ":"))
        effective_timeout = timeout if timeout is not None else self.timeout

        # Send with one-shot reconnect retry on broken-pipe-style failures.
        try:
            self._ws.send(wire)
        except (ConnectionClosed, OSError, WebSocketException) as e:
            log.warning("send failed (%s); reconnecting and retrying once", e)
            self._ws = None
            self.connect()
            assert self._ws is not None
            self._ws.send(wire)

        # Wait for the response with the matching id. Drop / log other messages.
        res = self._receive_matching(req_id, effective_timeout, method=method)

        # Post-process: Convert PNG captures to WebP automatically to save bandwidth/storage.
        if method == "view.capture" and isinstance(res, dict) and res.get("path"):
            res["path"] = self._convert_png_to_webp(res["path"])
        elif method == "view.capture_canonical" and isinstance(res, dict) and "captures" in res:
            for c in res.get("captures", []):
                if c.get("path"):
                    c["path"] = self._convert_png_to_webp(c["path"])

        return res

    # -- internals -----------------------------------------------------------

    def _receive_matching(
        self,
        expected_id: str,
        timeout: float,
        *,
        method: str | None = None,
    ) -> Any:
        # Check if we already buffered the response while reading earlier.
        if expected_id in self._pending:
            response = self._pending.pop(expected_id)
            return self._unwrap_response(response)

        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BridgeTimeout(
                    f"No response for request id={expected_id} within {timeout:.1f}s"
                )

            try:
                raw = self._ws.recv(timeout=remaining)
            except TimeoutError as e:
                raise BridgeTimeout(
                    f"recv timed out after {timeout:.1f}s for id={expected_id}"
                ) from e
            except (ConnectionClosed, OSError, WebSocketException) as e:
                # Reset socket so the next call reconnects cleanly, and clearly warn the
                # caller that the in-flight request may or may not have executed.
                self._ws = None
                self._pending.clear()
                cmd_desc = f"{method!r} (id={expected_id})" if method else f"id={expected_id}"
                raise BridgeConnectionError(
                    f"WebSocket closed while waiting for response to {cmd_desc}: {e}. "
                    "The request was already sent, so the command may or may not have run "
                    "in SketchUp; inspect the model state before retrying."
                ) from e

            try:
                msg = json.loads(raw)
            except json.JSONDecodeError as e:
                log.warning("Discarding non-JSON message from bridge: %s", e)
                continue

            msg_id = msg.get("id")

            # Server-pushed event (no id) — log and keep waiting.
            if msg_id is None:
                method = msg.get("method")
                if method:
                    log.debug("bridge event %s: %s", method, msg.get("params"))
                else:
                    log.debug("bridge: discarded id-less message: %s", msg)
                continue

            if msg_id == expected_id:
                return self._unwrap_response(msg)

            # Out-of-order response. Buffer and keep waiting.
            log.debug("buffering out-of-order response id=%s", msg_id)
            self._pending[msg_id] = msg

    @staticmethod
    def _unwrap_response(response: dict[str, Any]) -> Any:
        """Translate a JSON-RPC response into a Python return value or raise."""
        if "error" in response and response["error"] is not None:
            err = response["error"]
            # JSON-RPC 2.0 spec: error is {"code": int, "message": str, "data": any}.
            # Older Ruby code returned a bare string; tolerate it for one cycle.
            if isinstance(err, dict):
                raise BridgeError(
                    err.get("message", "Unknown bridge error"),
                    code=err.get("code"),
                    data=err.get("data"),
                )
            raise BridgeError(str(err))
        return response.get("result")

    # -- convenience helpers -------------------------------------------------

    def ping(self, timeout: float = 5.0) -> bool:
        """Verify the bridge is alive. Returns True on success."""
        try:
            self.send_request("ping", timeout=timeout)
            return True
        except BridgeError as e:
            log.warning("ping failed: %s", e)
            return False

    def _convert_png_to_webp(self, path: str) -> str:
        """Convert a local PNG file to WebP and delete the original."""
        if not path.lower().endswith(".png"):
            return path
        try:
            # Import Pillow here to avoid hard dependency failure if not installed
            from PIL import Image
        except ImportError:
            log.warning("Pillow not installed; skipping WebP conversion.")
            return path

        webp_path = path[:-4] + ".webp"
        try:
            with Image.open(path) as img:
                # Convert to RGB if it's RGBA but we want a smaller file,
                # but WebP supports alpha. We'll keep it as is.
                img.save(webp_path, "WEBP", quality=85)
            # Remove original PNG to save space
            if os.path.exists(path):
                os.remove(path)
            return webp_path
        except Exception as e:
            log.error("Failed to convert %s to webp: %s", path, e)
            return path
