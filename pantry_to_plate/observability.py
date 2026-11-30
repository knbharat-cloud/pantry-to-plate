"""Observability for Pantry-to-Plate.

* Structured JSON logs for every agent, model and tool step (with invocation id, OpenTelemetry
  trace id, latency, token usage and truncated tool args/results).
* A tiny in-process metrics registry (counters + latency sums) exposed at ``/metrics``.
* OpenTelemetry setup: ADK already emits spans for agent runs, LLM calls and tool calls; we
  export them to Google Cloud Trace when ``ENABLE_CLOUD_TRACE=true`` or to the console when
  ``OTEL_CONSOLE_EXPORT=true``.
"""

import json
import logging
import os
import sys
import threading
import time
from collections import defaultdict
from typing import Any, Optional

LOGGER_NAME = "pantry_to_plate"
_MAX_FIELD_CHARS = 500

logger = logging.getLogger(LOGGER_NAME)


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON (Cloud Logging friendly)."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "severity": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
        }
        payload.update(getattr(record, "fields", {}) or {})
        return json.dumps(payload, default=str)


def configure_logging(level: Optional[str] = None) -> None:
    level = (level or os.getenv("LOG_LEVEL", "INFO")).upper()
    if any(getattr(h, "_pantry", False) for h in logger.handlers):
        logger.setLevel(level)
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    handler._pantry = True  # type: ignore[attr-defined]
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False


def _truncate(value: Any) -> Any:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= _MAX_FIELD_CHARS else text[:_MAX_FIELD_CHARS] + "...<truncated>"


def _trace_id() -> Optional[str]:
    try:
        from opentelemetry import trace

        ctx = trace.get_current_span().get_span_context()
        return format(ctx.trace_id, "032x") if ctx and ctx.trace_id else None
    except Exception:  # noqa: BLE001 - observability must never break the agent
        return None


def log_event(event: str, **fields: Any) -> None:
    fields = {"event": event, "trace_id": _trace_id(), **fields}
    logger.info(event, extra={"fields": fields})


# --- Metrics ----------------------------------------------------------------------------------
class Metrics:
    """Thread-safe counters and latency aggregates. Good enough for a demo /metrics endpoint."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.counters: dict[str, int] = defaultdict(int)
        self.latency_ms_sum: dict[str, float] = defaultdict(float)
        self.latency_count: dict[str, int] = defaultdict(int)

    def inc(self, name: str, value: int = 1) -> None:
        with self._lock:
            self.counters[name] += value

    def observe_ms(self, name: str, ms: float) -> None:
        with self._lock:
            self.latency_ms_sum[name] += ms
            self.latency_count[name] += 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "counters": dict(self.counters),
                "latency_ms_avg": {
                    k: round(self.latency_ms_sum[k] / self.latency_count[k], 1)
                    for k in self.latency_count
                },
            }

    def reset(self) -> None:
        with self._lock:
            self.counters.clear()
            self.latency_ms_sum.clear()
            self.latency_count.clear()


METRICS = Metrics()
_starts: dict[tuple, float] = {}


def _start(key: tuple) -> None:
    _starts[key] = time.perf_counter()


def _stop(key: tuple) -> Optional[float]:
    t0 = _starts.pop(key, None)
    return round((time.perf_counter() - t0) * 1000, 1) if t0 is not None else None


# --- ADK callbacks ----------------------------------------------------------------------------
# These are composed with guardrail callbacks in callbacks.py and attached to every agent.
def trace_before_agent(callback_context: Any) -> None:
    key = ("agent", callback_context.invocation_id, callback_context.agent_name)
    _start(key)
    METRICS.inc(f"agent_runs.{callback_context.agent_name}")
    log_event("agent_start", agent=callback_context.agent_name,
              invocation_id=callback_context.invocation_id)


def trace_after_agent(callback_context: Any) -> None:
    key = ("agent", callback_context.invocation_id, callback_context.agent_name)
    ms = _stop(key)
    if ms is not None:
        METRICS.observe_ms(f"agent.{callback_context.agent_name}", ms)
    log_event("agent_end", agent=callback_context.agent_name,
              invocation_id=callback_context.invocation_id, latency_ms=ms)


def trace_before_model(callback_context: Any, llm_request: Any) -> None:
    key = ("model", callback_context.invocation_id, callback_context.agent_name)
    _start(key)
    METRICS.inc("llm_calls")
    log_event("llm_request", agent=callback_context.agent_name,
              invocation_id=callback_context.invocation_id,
              model=getattr(llm_request, "model", None),
              num_contents=len(getattr(llm_request, "contents", None) or []))


def trace_after_model(callback_context: Any, llm_response: Any) -> None:
    key = ("model", callback_context.invocation_id, callback_context.agent_name)
    ms = _stop(key)
    if ms is not None:
        METRICS.observe_ms("llm", ms)
    usage = getattr(llm_response, "usage_metadata", None)
    tokens = {
        "prompt_tokens": getattr(usage, "prompt_token_count", None),
        "output_tokens": getattr(usage, "candidates_token_count", None),
        "total_tokens": getattr(usage, "total_token_count", None),
    }
    if tokens["total_tokens"]:
        METRICS.inc("tokens.total", int(tokens["total_tokens"]))
    calls = []
    content = getattr(llm_response, "content", None)
    for part in getattr(content, "parts", None) or []:
        fc = getattr(part, "function_call", None)
        if fc:
            calls.append(fc.name)
    log_event("llm_response", agent=callback_context.agent_name,
              invocation_id=callback_context.invocation_id, latency_ms=ms,
              function_calls=calls, error_code=getattr(llm_response, "error_code", None),
              **tokens)


def _tool_key(tool: Any, tool_context: Any) -> tuple:
    return ("tool", getattr(tool_context, "function_call_id", None) or id(tool_context), tool.name)


def trace_before_tool(tool: Any, args: dict, tool_context: Any) -> None:
    _start(_tool_key(tool, tool_context))
    METRICS.inc(f"tool_calls.{tool.name}")
    log_event("tool_start", tool=tool.name, agent=getattr(tool_context, "agent_name", None),
              invocation_id=getattr(tool_context, "invocation_id", None), args=_truncate(args))


def trace_after_tool(tool: Any, args: dict, tool_context: Any, tool_response: Any) -> None:
    ms = _stop(_tool_key(tool, tool_context))
    if ms is not None:
        METRICS.observe_ms(f"tool.{tool.name}", ms)
    status = tool_response.get("status") if isinstance(tool_response, dict) else None
    if status == "error":
        METRICS.inc(f"tool_errors.{tool.name}")
    log_event("tool_end", tool=tool.name, agent=getattr(tool_context, "agent_name", None),
              invocation_id=getattr(tool_context, "invocation_id", None), latency_ms=ms,
              status=status, result=_truncate(tool_response))


# --- OpenTelemetry ----------------------------------------------------------------------------
def setup_tracing() -> str:
    """Configures an OpenTelemetry exporter for ADK's built-in spans. Returns the mode used."""
    want_cloud = os.getenv("ENABLE_CLOUD_TRACE", "false").lower() == "true"
    want_console = os.getenv("OTEL_CONSOLE_EXPORT", "false").lower() == "true"
    if not (want_cloud or want_console):
        return "disabled"
    try:
        from opentelemetry import trace
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
    except ImportError:
        log_event("tracing_unavailable", reason="opentelemetry-sdk not installed")
        return "unavailable"
    provider = TracerProvider()
    mode = "console"
    if want_cloud:
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

            provider.add_span_processor(BatchSpanProcessor(CloudTraceSpanExporter()))
            mode = "cloud_trace"
        except ImportError:
            log_event("tracing_unavailable", reason="pip install '.[tracing]' for Cloud Trace")
    if want_console or mode != "cloud_trace":
        provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    trace.set_tracer_provider(provider)
    log_event("tracing_enabled", mode=mode)
    return mode
