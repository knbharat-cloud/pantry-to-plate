"""Observability for Pantry-to-Plate.

* Structured JSON logs for every agent, model and tool step (with invocation id, OpenTelemetry
  trace id, latency, token usage and truncated tool args/results).
* PII redaction (see ``pii.py``, on unless ``PII_REDACTION=false``): every log field is scrubbed
  before it is emitted (tool args/results *before* truncation) and the JSON handler re-checks
  each record; ``trace_before_model_scrub`` scrubs user text sent to the model; every exported
  span goes through a redacting exporter and ADK's raw message capture in spans is switched off.
  Counted in ``pii.redactions`` (logs), ``pii.redactions.model_input`` and
  ``pii.redactions.spans``.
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

from . import pii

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


class PiiRedactingFilter(logging.Filter):
    """Handler filter: last line of defence for records that bypass ``log_event``.

    Redacts the message and structured ``fields`` of every record the JSON handler emits,
    including records propagated from child loggers. Never drops a record.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if not pii.redaction_enabled():
            return True
        try:
            message, count = pii.redact_text(record.getMessage())
            if count:
                record.msg, record.args = message, None
            fields = getattr(record, "fields", None)
            if fields:
                record.fields, n_fields = pii.redact_with_count(fields, stringify_unknown=True)
                count += n_fields
            if count:
                METRICS.inc("pii.redactions", count)
        except Exception:  # noqa: BLE001 - observability must never break the agent
            pass
        return True


def configure_logging(level: Optional[str] = None) -> None:
    level = (level or os.getenv("LOG_LEVEL", "INFO")).upper()
    if any(getattr(h, "_pantry", False) for h in logger.handlers):
        logger.setLevel(level)
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(PiiRedactingFilter())
    handler._pantry = True  # type: ignore[attr-defined]
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False


def _scrub(value: Any) -> Any:
    """Redacts PII in ``value`` (str or nested structure) if enabled; counts ``pii.redactions``."""
    if not pii.redaction_enabled():
        return value
    redacted, count = pii.redact_with_count(value, stringify_unknown=True)
    if count:
        METRICS.inc("pii.redactions", count)
    return redacted


def _truncate(value: Any) -> Any:
    # Redact *before* cutting, so truncation can never leave a partial email/card behind.
    text = _scrub(value) if isinstance(value, str) else json.dumps(_scrub(value), default=str)
    return text if len(text) <= _MAX_FIELD_CHARS else text[:_MAX_FIELD_CHARS] + "...<truncated>"


def _trace_id() -> Optional[str]:
    try:
        from opentelemetry import trace

        ctx = trace.get_current_span().get_span_context()
        return format(ctx.trace_id, "032x") if ctx and ctx.trace_id else None
    except Exception:  # noqa: BLE001 - observability must never break the agent
        return None


def log_event(event: str, **fields: Any) -> None:
    """Emits one structured log line. Every field value is PII-redacted first (if enabled)."""
    if fields:
        fields = _scrub(fields)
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


def trace_before_model_scrub(callback_context: Any, llm_request: Any) -> None:
    """before_model hook: redacts PII from user text sent to the model (copy-on-write).

    Session history is never mutated (see ``pii.scrub_llm_request``). Always returns None so the
    model call proceeds; a scrubber failure is counted and logged, never raised.
    """
    agent = getattr(callback_context, "agent_name", None)
    invocation_id = getattr(callback_context, "invocation_id", None)
    try:
        count = pii.scrub_llm_request(llm_request)
    except Exception as exc:  # noqa: BLE001 - observability must never break the agent
        METRICS.inc("pii.scrub_errors")
        log_event("pii_scrub_failed", agent=agent, invocation_id=invocation_id,
                  error=type(exc).__name__)
        return None
    if count > 0:
        METRICS.inc("pii.redactions.model_input", count)
        log_event("pii_scrubbed", agent=agent, invocation_id=invocation_id, count=count)
    return None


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
# ADK copies full LLM requests/responses and tool args/results into span attributes unless
# ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS is "false" (default "true");
# OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT is the GenAI semantic-convention switch.
_CONTENT_CAPTURE_ENV_VARS = ("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS",
                             "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT")


def setup_tracing() -> str:
    """Configures an OpenTelemetry exporter for ADK's built-in spans. Returns the mode used.

    With PII redaction on (the default), raw message content is kept out of spans (an explicit
    ``ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS`` setting still wins; this applies even when tracing is
    "disabled" here, in case another tracer provider is active) and every exporter is wrapped in
    ``pii.make_redacting_exporter`` so remaining attributes are scrubbed before export.
    """
    redacting = pii.redaction_enabled()
    if redacting:
        for var in _CONTENT_CAPTURE_ENV_VARS:
            os.environ.setdefault(var, "false")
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
    if redacting:
        try:
            pii.redacting_exporter_class()  # fail fast (no tracing) rather than export raw spans
        except Exception as exc:  # noqa: BLE001
            log_event("tracing_unavailable", reason=f"PII-redacting exporter unavailable: {exc!r}")
            return "unavailable"

    def _exporter(inner: Any) -> Any:
        if not redacting:
            return inner
        return pii.make_redacting_exporter(
            inner, on_redact=lambda n: METRICS.inc("pii.redactions.spans", n))

    provider = TracerProvider()
    mode = "console"
    if want_cloud:
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

            provider.add_span_processor(BatchSpanProcessor(_exporter(CloudTraceSpanExporter())))
            mode = "cloud_trace"
        except ImportError:
            log_event("tracing_unavailable", reason="pip install '.[tracing]' for Cloud Trace")
    if want_console or mode != "cloud_trace":
        provider.add_span_processor(BatchSpanProcessor(_exporter(ConsoleSpanExporter())))
    trace.set_tracer_provider(provider)
    log_event("tracing_enabled", mode=mode, pii_redaction=redacting)
    return mode
