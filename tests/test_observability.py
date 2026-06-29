"""YOUR tests for the observability layer.

Per the lab guide, write at least 3 substantive tests, each with at least
1 assertion. The autograder enforces only the structure (3+ test functions,
each with an `assert` and a non-stub body); the specific behaviors you
choose to verify are up to you.

You name the tests, you decide what to assert, you choose the test
strategy (TestClient + header inspection? caplog + log parsing?
/metrics scrape + counter delta?). The placeholders below show one
possible split (one test per middleware), but you are free to pick any
three behaviors that exercise meaningful properties of your
instrumentation -- e.g. test that the request-id flows across two
sequential requests with distinct ids, test that the metrics counter
reflects a 500 response status correctly, test that the structured log
line carries the X-Request-ID matching the response header.

The autograder does not import your test function names; rename them
freely.
"""

import json
import logging
import re

import pytest
from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def _scrape_counter(path: str) -> float:
    """Return the current requests_total value for the given path, or 0.0."""
    body = client.get("/metrics").text
    pattern = re.compile(
        r'^requests_total\{[^}]*path="' + re.escape(path) + r'"[^}]*\}\s+([0-9.eE+-]+)',
        re.MULTILINE,
    )
    m = pattern.search(body)
    return float(m.group(1)) if m else 0.0


def test_request_id_header_is_set_and_non_empty():
    # TODO: write a meaningful test of your observability layer here.
    # Coverage requirement 1: X-Request-ID header is present and non-empty
    # after a request.
    resp = client.get("/healthz")

    header = resp.headers.get("x-request-id") or resp.headers.get("X-Request-ID")
    assert header is not None, "X-Request-ID header missing from response"
    assert len(header) >= 8, f"X-Request-ID too short: {header!r}"


def test_requests_total_counter_increments_after_request():
    # TODO: write a meaningful test of your observability layer here.
    # Coverage requirement 2: requests_total counter increments for the
    # (path, status) label pair after a request.
    before = _scrape_counter("/healthz")
    client.get("/healthz")
    after = _scrape_counter("/healthz")

    assert after >= before + 1, (
        f"requests_total for /healthz did not increment "
        f"(before={before}, after={after})"
    )


def test_structured_log_contains_matching_request_id(caplog):
    # TODO: write a meaningful test of your observability layer here.
    # Coverage requirement 3: the JSON log line emitted during a request
    # carries the same request_id that appears in the X-Request-ID header.
    with caplog.at_level(logging.INFO):
        resp = client.get("/healthz")

    response_id = resp.headers.get("x-request-id") or resp.headers.get("X-Request-ID")
    assert response_id, "X-Request-ID header missing — cannot verify log correlation"

    matched = False
    for record in caplog.records:
        try:
            obj = json.loads(record.getMessage())
        except (ValueError, TypeError):
            continue
        if obj.get("request_id") == response_id:
            matched = True
            break

    assert matched, (
        f"No JSON log line carried request_id={response_id!r}. "
        "Check that StructuredLoggingMiddleware reads from request_id_var "
        "and that RequestIdMiddleware is outermost."
    )
