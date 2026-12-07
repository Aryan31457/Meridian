from __future__ import annotations

import asyncio
import logging

import structlog
from prometheus_client import Counter, Gauge, Histogram

REQUESTS_TOTAL = Counter(
    "meridian_requests_total",
    "Total LLM requests processed by the gateway",
    ["project_id", "provider", "model", "status_code", "cache_status"],
)

REQUEST_LATENCY_MS = Histogram(
    "meridian_request_latency_ms",
    "End-to-end gateway request latency in milliseconds",
    ["provider", "model", "stream"],
    buckets=(5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 15000),
)

GATEWAY_OVERHEAD_MS = Histogram(
    "meridian_gateway_overhead_ms",
    "Gateway processing overhead excluding upstream provider latency",
    ["stage"],
    buckets=(0.5, 1, 2, 5, 10, 20, 50, 100),
)

TTFT_MS = Histogram(
    "meridian_ttft_ms",
    "Time to first token in milliseconds",
    ["provider", "model"],
    buckets=(5, 10, 25, 50, 100, 250, 500, 1000, 3000),
)

EVENT_LOOP_LAG_SECONDS = Histogram(
    "meridian_event_loop_lag_seconds",
    "Event loop scheduling lag in seconds",
    buckets=(0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.25),
)

EVENTS_DROPPED_TOTAL = Counter(
    "meridian_events_dropped_total",
    "Events dropped due to queue overflow or bus outage",
    ["topic"],
)

ACTIVE_STREAMS = Gauge(
    "meridian_active_streams",
    "Number of currently open streaming responses",
    ["provider"],
)

PLUGIN_ERRORS_TOTAL = Counter(
    "meridian_plugin_errors_total",
    "Plugin timeouts or unhandled exceptions",
    ["kind", "name", "outcome"],
)

CIRCUIT_STATE = Gauge(
    "meridian_circuit_breaker_state",
    "Circuit breaker state (0=closed, 1=open, 2=half_open)",
    ["provider", "model"],
)

COST_USD_TOTAL = Counter(
    "meridian_cost_usd_total",
    "Accumulated USD spend",
    ["project_id", "provider", "model"],
)


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO))
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, level.upper(), logging.INFO)
        ),
        cache_logger_on_first_use=True,
    )


async def loop_lag_monitor(interval: float = 0.1) -> None:
    """Measure asyncio event-loop stall duration and record to Prometheus."""
    loop = asyncio.get_running_loop()
    while True:
        t0 = loop.time()
        await asyncio.sleep(interval)
        lag = max(0.0, loop.time() - t0 - interval)
        EVENT_LOOP_LAG_SECONDS.observe(lag)
