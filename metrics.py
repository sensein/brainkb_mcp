"""Prometheus metrics for BrainKB's monitoring (sensein/monitor-braibkb-services).

Off unless MCP_METRICS_PORT is set. Then a separate plain-HTTP listener on that port serves /metrics:

  brainkb_mcp_http_requests_total{route, method, status}        requests, by route group (not raw paths)
  brainkb_mcp_http_request_duration_seconds{route}              time to the response's first bytes
  brainkb_mcp_tool_calls_total{tool, outcome}                   tool calls: ok | error
  brainkb_mcp_tool_call_duration_seconds{tool}                  tool run time

plus the Python process (CPU, memory, open files). A port of its own, not a path on the MCP port, because
the MCP port sits behind a public load balancer: publish MCP_METRICS_PORT only to the monitoring server
(security group), never through the load balancer. Nothing here records callers, arguments or results.
"""
from __future__ import annotations

import os
import sys
import time
from typing import Any

PORT = int(os.getenv("MCP_METRICS_PORT", "0") or 0)
ENABLED = PORT > 0

if ENABLED:
    from prometheus_client import Counter, Histogram, start_http_server

    _REQUESTS = Counter("brainkb_mcp_http_requests_total", "HTTP requests", ["route", "method", "status"])
    _LATENCY = Histogram("brainkb_mcp_http_request_duration_seconds", "Time to the response's first bytes",
                         ["route"], buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60))
    _TOOLS = Counter("brainkb_mcp_tool_calls_total", "Tool calls", ["tool", "outcome"])
    _TOOL_TIME = Histogram("brainkb_mcp_tool_call_duration_seconds", "Tool run time", ["tool"],
                           buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300, 1800))


def start() -> None:
    if ENABLED:
        start_http_server(PORT)
        print(f"[brainkb-mcp] Prometheus metrics on port {PORT} (/metrics)", file=sys.stderr, flush=True)


def _route(path: str) -> str:
    """A fixed set of labels, so arbitrary paths can't grow the series."""
    p = path.rstrip("/") or "/"
    if p == "/mcp" or p.endswith("/mcp"):
        return "/mcp"
    for prefix in ("/oauth", "/.well-known", "/upload", "/brainkb", "/status", "/healthz"):
        if p == prefix or p.startswith(prefix + "/"):
            return prefix
    return "/" if p == "/" else "other"


class HttpMetrics:
    """ASGI middleware: counts each HTTP request and times it to the response start. Pure ASGI, so
    streamed responses pass through unbuffered."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if not ENABLED or scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        route, method, start = _route(scope.get("path", "")), scope.get("method", "GET"), time.perf_counter()
        status = {"code": "500"}

        async def send_wrapper(message: Any) -> None:
            if message["type"] == "http.response.start":
                status["code"] = str(message.get("status", 500))
                _LATENCY.labels(route).observe(time.perf_counter() - start)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            _REQUESTS.labels(route, method, status["code"]).inc()


def tool_call(name: str, seconds: float, ok: bool) -> None:
    if ENABLED:
        _TOOLS.labels(name, "ok" if ok else "error").inc()
        _TOOL_TIME.labels(name).observe(seconds)
