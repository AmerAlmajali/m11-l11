"""Observability layer for the M10 backend.

This module is where you (the learner) declare the three Prometheus metric
families and implement the three ASGI middleware classes that the autograder
exercises through the FastAPI app.

What lives here, and why:

  - Three metric families. A counter for request volume by (path, status), a
    histogram for request latency by path, and a gauge for in-flight requests.
    Together they answer "how much traffic, how slow, how concurrent."

  - Three middlewares. A request-id layer that attaches a per-request
    correlation id to the response and to the logging context. A
    structured-logging layer that emits one JSON line per response. A metrics
    layer that increments the counter, observes the latency histogram, and
    brackets the request with the in-flight gauge.

  Ordering matters: request-id is outermost (so it wraps the logging line),
  logging is middle, metrics is innermost (closest to the route).

Where to put what:

  - Declarations at MODULE SCOPE. If you declare a Counter / Histogram / Gauge
    inside a function or inside a middleware __call__, you will hit
    `Duplicated timeseries in CollectorRegistry` on the second request --
    every request re-runs the function. Module scope means the registry sees
    the declaration once at import time.

  - Label cardinality matters. The Lab's `requests_total` Counter uses
    exactly two labels: {path, status}. Do NOT add user-id, query-text,
    full-URL, or any other unbounded label.

Methodology pointers:

  - Reading sections 6-10 cover middleware, metric types, label cardinality.
  - See Common Pitfalls #1-#4 in the lab guide.
"""

import json
import logging
import time
import uuid
from contextvars import ContextVar

from prometheus_client import Counter, Gauge, Histogram

requests_total = Counter(
    "requests_total",
    "Total HTTP requests by path and status code.",
    ["path", "status"],
)

request_latency_seconds = Histogram(
    "request_latency_seconds",
    "HTTP request latency in seconds by path.",
    ["path"],
    # Default Prometheus latency buckets:
    # .005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10
)

inflight_requests = Gauge(
    "inflight_requests",
    "Number of HTTP requests currently being processed.",
)

request_id_var: ContextVar[str] = ContextVar("request_id_var", default="")

_logger = logging.getLogger("m11.api")
# TODO: import Counter, Histogram, Gauge from prometheus_client.

# TODO: declare the three metric families at module scope.
#
#   requests_total           — Counter, labels (path, status)
#   request_latency_seconds  — Histogram, label (path); use the default
#                              Prometheus latency buckets.
#   inflight_requests        — Gauge, no labels.
#
# Do not over-label — see the cardinality discussion in the M11 reading.


# TODO: implement RequestIdMiddleware (ASGI middleware class).
#
#   - __init__(self, app): store app.
#   - __call__(self, scope, receive, send): generate a request id, store it
#     somewhere the logging layer can read (a ContextVar is the standard
#     pattern), and arrange for the outbound response to carry an
#     `X-Request-ID` header.
#
#   The autograder asserts the response header is present and at least 8
#   characters long.


# TODO: implement StructuredLoggingMiddleware (ASGI middleware class).
#
#   - On response, emit one JSON line containing the keys:
#       request_id, path, status, latency_ms
#     plus any other keys you find useful. The autograder asserts the four
#     keys above are present and parseable as JSON.


# TODO: implement MetricsMiddleware (ASGI middleware class).
#
#   - On request: increment inflight_requests.
#   - Around the route handler: time the request.
#   - On response: increment requests_total with the (path, status) label
#     pair, observe the latency histogram, decrement inflight_requests.
#
#   Do not include high-cardinality labels (no user id, no query string).
# ---------------------------------------------------------------------------
# RequestIdMiddleware
# ---------------------------------------------------------------------------


class RequestIdMiddleware:
    """Outermost middleware layer.

    Generates a hex UUID for every incoming request, stores it in the
    request_id_var ContextVar so the logging layer can read it, and
    injects an X-Request-ID header into the outbound response.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex
        request_id_var.set(request_id)

        async def send_with_header(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-request-id", request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_header)


# ---------------------------------------------------------------------------
# StructuredLoggingMiddleware
# ---------------------------------------------------------------------------


class StructuredLoggingMiddleware:
    """Middle middleware layer.

    Times the request and emits one JSON log line at INFO level via the
    m11.api logger. Required keys: request_id, path, status, latency_ms.
    Also logs ts (ISO timestamp) and level for easy ingestion.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        start = time.perf_counter()
        status_code = 500  # fallback if send is never called

        async def capture_status(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message.get("status", 500)
            await send(message)

        try:
            await self.app(scope, receive, capture_status)
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000
            log_line = json.dumps(
                {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "level": "INFO",
                    "request_id": request_id_var.get(),
                    "path": path,
                    "status": status_code,
                    "latency_ms": round(elapsed_ms, 3),
                }
            )
            _logger.info(log_line)


# ---------------------------------------------------------------------------
# MetricsMiddleware
# ---------------------------------------------------------------------------


class MetricsMiddleware:
    """Innermost middleware layer (closest to the route handler).

    - Increments inflight_requests on entry; decrements in finally.
    - Times the full handler execution.
    - On response: increments requests_total and observes
      request_latency_seconds.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        status_code = 500
        inflight_requests.inc()
        start = time.perf_counter()

        async def capture_status(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message.get("status", 500)
            await send(message)

        try:
            await self.app(scope, receive, capture_status)
        finally:
            elapsed = time.perf_counter() - start
            requests_total.labels(path=path, status=str(status_code)).inc()
            request_latency_seconds.labels(path=path).observe(elapsed)
            inflight_requests.dec()
