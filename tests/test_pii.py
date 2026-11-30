"""Offline tests for PII redaction (pii.py) and its wiring into logs, model input and traces.

No google-adk or network needed; OpenTelemetry tests are skipped when opentelemetry-sdk is not
installed. All values are synthetic: example.com emails, 555-01xx phone numbers, documentation
IP ranges, well-known Luhn-valid test card numbers, and fake credentials assembled at runtime.
"""

import ast
import contextlib
import copy
import json
import logging
import os
import pathlib
import time
from types import SimpleNamespace

import pytest

from pantry_to_plate import observability as obs
from pantry_to_plate import pii

ROOT = pathlib.Path(__file__).resolve().parent.parent
EMAIL = "jamie.cook+meals@example.com"
PHONE_US = "(415) 555-0134"
CARD = "4111 1111 1111 1111"
_TRACING_ENV = {
    "ENABLE_CLOUD_TRACE": None,
    "OTEL_CONSOLE_EXPORT": None,
    "PII_REDACTION": None,
    "ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS": None,
    "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT": None,
}


@pytest.fixture(autouse=True)
def reset_metrics():
    obs.METRICS.reset()
    pii.reset_redaction_stats()
    with env(PII_REDACTION=None):  # redaction on by default, whatever the ambient env says
        yield
    obs.METRICS.reset()
    pii.reset_redaction_stats()


@contextlib.contextmanager
def env(**values):
    """Temporarily sets (str) or unsets (None) environment variables."""
    saved = {name: os.environ.get(name) for name in values}
    try:
        for name, value in values.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record):
        self.records.append(record)


@contextlib.contextmanager
def captured_logs():
    capture = _Capture()
    old_level = obs.logger.level
    obs.logger.addHandler(capture)
    obs.logger.setLevel(logging.INFO)
    try:
        yield capture
    finally:
        obs.logger.removeHandler(capture)
        obs.logger.setLevel(old_level)


def _part(text=None, **overrides):
    fields = {"text": text, "function_call": None, "function_response": None, "thought": None,
              "thought_signature": None}
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _user(*parts):
    return SimpleNamespace(role="user", parts=list(parts))


# --- Detection --------------------------------------------------------------------------------


def test_email_is_redacted():
    assert pii.redact_text(f"Send the list to {EMAIL}.") == (
        "Send the list to [REDACTED_EMAIL].", 1)


def test_phone_numbers_are_redacted():
    for phone in (PHONE_US, "415-555-0134", "415.555.0134", "+1 415 555 0134",
                  "+1 (415) 555-0134", "+44 20 7946 0958", "+91 98765 43210"):
        assert pii.redact_text(f"call me on {phone} after 6") == (
            "call me on [REDACTED_PHONE] after 6", 1), phone
    assert pii.redact_text("my mobile is 4155550134") == ("my mobile is [REDACTED_PHONE]", 1)


def test_luhn_valid_card_numbers_are_redacted():
    for card in (CARD, "4111-1111-1111-1111", "4111111111111111", "5555 5555 5555 4444",
                 "3782 822463 10005", "6011111111111117"):
        assert pii.redact_text(f"card {card} exp 12/29") == (
            "card [REDACTED_CARD] exp 12/29", 1), card
    # Neighbouring numbers in the same digit run are kept.
    assert pii.redact_text(f"Order 12 {CARD}") == ("Order 12 [REDACTED_CARD]", 1)


def test_luhn_invalid_or_embedded_numbers_are_not_redacted():
    for text in ("4111 1111 1111 1112", "4111111111111112", "ref 1764468000123",
                 "span id ab4111111111111111cd"):  # digits glued to hex letters: an id
        assert pii.redact_text(text) == (text, 0), text


def test_ssn_is_redacted():
    assert pii.redact_text("SSN 123-45-6789 on file") == ("SSN [REDACTED_SSN] on file", 1)
    assert pii.redact_text("social security number 123456789") == (
        "social security number [REDACTED_SSN]", 1)


def test_ipv4_is_redacted_but_versions_are_not():
    assert pii.redact_text("client 203.0.113.42 connected") == (
        "client [REDACTED_IP] connected", 1)
    for text in ("google-adk 2.15.1", "999.1.1.1", "1.2.3.4.5"):
        assert pii.redact_text(text) == (text, 0), text


def test_secrets_are_redacted():
    google_key = "AIza" + "Sy" + "0" * 33
    github_token = "ghp_" + "a1B2" * 9
    aws_key = "AKIA" + "Z" * 16
    jwt = "eyJ" + "hbGciOiJub25l" + ".eyJ" + "zdWIiOiJ4In0" + "." + "c2lnbmF0dXJlX3g"
    cases = {
        f"key={google_key}": google_key,
        f"export GITHUB_TOKEN={github_token}": github_token,
        f"aws {aws_key}": aws_key,
        f"jwt {jwt}": jwt,
        "Authorization: Bearer abc123.def456-ghi789": "abc123.def456-ghi789",
        "Bearer abc123def": "abc123def",
        "password=hunter2-synthetic": "hunter2-synthetic",
        '{"api_key": "synthetic key 42"}': "synthetic key 42",
    }
    for text, secret in cases.items():
        out, count = pii.redact_text(text)
        assert secret not in out and "[REDACTED_SECRET]" in out and count == 1, (text, out)
    block = "-----BEGIN " + "PRIVATE KEY-----\nMIIsynthetic\n-----END " + "PRIVATE KEY-----"
    assert pii.redact_text(f"key: {block}") == ("key: [REDACTED_SECRET]", 1)


def test_street_addresses_are_redacted():
    for address in ("123 Main Street", "42 Elm St.", "1600 Pennsylvania Avenue",
                    "77 Sunset Blvd", "9 Oak Lane", "350 5th Ave", "221B Baker Street",
                    "500 N Michigan Ave", "12 Old Mill Rd, Apt 4B", "PO Box 1234"):
        assert pii.redact_text(f"Deliver to {address} tomorrow") == (
            "Deliver to [REDACTED_ADDRESS] tomorrow", 1), address


MEAL_PLANNING_TEXT = (
    "$60", "5 dinners for 2", "r003", "400 g", "2026-11-30", "1-12", "household of 3",
    "under $1,250", "30 min", "520 kcal",
    "Plan 5 dinners for 2 under $60 this week, I'm allergic to peanuts",
    "Swap r003 for r017; use 400 g rice and 2 cans (400 g) tomatoes",
    "Week of 2026-11-30: servings 1-12, prep 25-30 min, 520 kcal, 42 g protein",
    "Household of 3, budget under $1,250 a month, bake at 200C for 30 min",
    "Garlic Butter Chicken & Broccoli serves 2 at $4.15 per serving",
    "Order #1042 total $63.40 for 14 items at 2026-11-30T02:07:50Z",
    "Plan 3 Dinners For Next Week with basic pantry-staples and salt/pepper",
    "Secret ingredient: love. Docs mention bearer tokens.",
    '{"tokens.total": 120, "llm_calls": 3, "latency_ms": 1234.5, "model": "gemini-2.5-flash"}',
)


def test_meal_planning_text_is_not_redacted():
    for text in MEAL_PLANNING_TEXT:
        assert pii.redact_text(text) == (text, 0), text


def test_bundled_recipe_data_has_no_false_positives():
    for path in sorted((ROOT / "pantry_to_plate" / "data").glob("*.json")):
        data = json.loads(path.read_text())
        redacted, count = pii.redact_with_count(data)
        assert count == 0, path.name
        assert redacted == data, path.name


def test_redaction_is_idempotent():
    once, count = pii.redact_text(f"{EMAIL} / {PHONE_US} / {CARD} / 123 Main Street")
    assert count == 4
    assert pii.redact_text(once) == (once, 0)


def test_redaction_stays_fast_on_large_inputs():
    start = time.perf_counter()
    for blob in ("A1b2C3d4+/" * 20000, "1" * 100000, "1 " * 50000, "a@" * 50000,
                 "Main " * 40000 + "1", "+1" * 50000):
        pii.redact_text(blob)
    assert time.perf_counter() - start < 10  # linear-time patterns (no catastrophic backtracking)


# --- redact() on structures -------------------------------------------------------------------


def test_redact_nested_structures_returns_a_redacted_copy():
    original = {
        "note": f"email {EMAIL}",
        "contacts": [PHONE_US, ("+44 20 7946 0958", 3)],
        "meta": {"budget": 60, "vegan": True, "ip": "198.51.100.7", "none": None},
    }
    snapshot = copy.deepcopy(original)
    redacted, count = pii.redact_with_count(original)
    assert count == 4
    assert redacted == {
        "note": "email [REDACTED_EMAIL]",
        "contacts": ["[REDACTED_PHONE]", ("[REDACTED_PHONE]", 3)],
        "meta": {"budget": 60, "vegan": True, "ip": "[REDACTED_IP]", "none": None},
    }
    assert original == snapshot
    assert pii.redact(original) == redacted
    stats = pii.redaction_stats()  # module-level counters accumulate across calls
    assert stats["EMAIL"] == 2 and stats["PHONE"] == 4 and stats["IP"] == 2


# --- Model input ------------------------------------------------------------------------------


def test_scrub_llm_request_redacts_user_text_on_a_copy():
    user_part = _part(f"I'm at 123 Main Street, email {EMAIL}")
    call_part = _part(function_call=SimpleNamespace(name="save_preferences",
                                                    args={"note": EMAIL}))
    user = _user(user_part, call_part)
    contents = [user]
    request = SimpleNamespace(contents=contents)
    assert pii.scrub_llm_request(request) == 2
    new_user = request.contents[0]
    assert new_user.parts[0].text == "I'm at [REDACTED_ADDRESS], email [REDACTED_EMAIL]"
    # The originals (session events) are never mutated.
    assert request.contents is not contents and contents == [user]
    assert new_user is not user and new_user.parts[0] is not user_part
    assert user_part.text == f"I'm at 123 Main Street, email {EMAIL}"
    # Function-call parts are passed through untouched.
    assert new_user.parts[1].function_call.args == {"note": EMAIL}


def test_scrub_llm_request_never_touches_model_turns():
    model = SimpleNamespace(role="model", parts=[_part(f"Noted, I'll email {EMAIL}")])
    user = _user(_part(f"My number is {PHONE_US}"))
    request = SimpleNamespace(contents=[model, user])
    assert pii.scrub_llm_request(request) == 1
    assert request.contents[0] is model
    assert model.parts[0].text == f"Noted, I'll email {EMAIL}"
    assert request.contents[1].parts[0].text == "My number is [REDACTED_PHONE]"


def test_scrub_llm_request_skips_thoughts_and_thought_signatures():
    thought = _part(f"The user said {EMAIL}", thought=True)
    signed = _part(f"Plan for {EMAIL}", thought_signature=b"opaque-signature")
    contents = [_user(thought, signed)]
    request = SimpleNamespace(contents=contents)
    assert pii.scrub_llm_request(request) == 0
    assert request.contents is contents
    assert thought.text == f"The user said {EMAIL}" and signed.text == f"Plan for {EMAIL}"


def test_scrub_llm_request_skips_function_responses():
    response = _part(function_response=SimpleNamespace(name="get_profile",
                                                       response={"email": EMAIL}))
    contents = [_user(response)]
    request = SimpleNamespace(contents=contents)
    assert pii.scrub_llm_request(request) == 0
    assert request.contents is contents
    assert response.function_response.response == {"email": EMAIL}


def test_scrub_llm_request_is_a_noop_without_pii_or_contents():
    contents = [_user(_part("Plan 5 dinners for 2 under $60"))]
    request = SimpleNamespace(contents=contents)
    assert pii.scrub_llm_request(request) == 0
    assert request.contents is contents
    assert pii.scrub_llm_request(None) == 0
    assert pii.scrub_llm_request(SimpleNamespace(contents=None)) == 0
    assert pii.scrub_llm_request(SimpleNamespace(model="m", contents=[1, 2])) == 0


def test_scrub_llm_request_with_genai_types():
    types = pytest.importorskip("google.genai.types")
    user = types.Content(role="user", parts=[types.Part(text=f"Text me at {PHONE_US}")])
    call = types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(
        name="save_preferences", args={"phone": PHONE_US}))])
    request = SimpleNamespace(contents=[user, call])
    assert pii.scrub_llm_request(request) == 1
    assert request.contents[0].parts[0].text == "Text me at [REDACTED_PHONE]"
    assert user.parts[0].text == f"Text me at {PHONE_US}"
    assert request.contents[1] is call


def test_env_toggle_disables_redaction():
    with env(PII_REDACTION="false"):
        assert pii.redaction_enabled() is False
        contents = [_user(_part(f"email {EMAIL}"))]
        request = SimpleNamespace(contents=contents)
        assert pii.scrub_llm_request(request) == 0
        assert request.contents is contents
        with captured_logs() as logs:
            obs.log_event("user_note", note=f"email {EMAIL}")
        assert logs.records[-1].fields["note"] == f"email {EMAIL}"
        assert "pii.redactions" not in obs.METRICS.counters
    with env(PII_REDACTION=None):
        assert pii.redaction_enabled() is True


# --- Logs -------------------------------------------------------------------------------------


def test_log_event_redacts_every_field():
    with captured_logs() as logs:
        obs.log_event("user_note", note=f"reach me at {EMAIL} or {PHONE_US}",
                      nested={"ip": "198.51.100.7", "n": 3}, count=3)
    line = obs.JsonFormatter().format(logs.records[-1])
    assert EMAIL not in line and "555-0134" not in line and "198.51.100.7" not in line
    payload = json.loads(line)
    assert payload["note"] == "reach me at [REDACTED_EMAIL] or [REDACTED_PHONE]"
    assert payload["nested"] == {"ip": "[REDACTED_IP]", "n": 3}
    assert payload["count"] == 3
    assert obs.METRICS.counters["pii.redactions"] == 3


def test_tool_args_are_redacted_before_truncation():
    tool = SimpleNamespace(name="save_preferences")
    ctx = SimpleNamespace(function_call_id="fc-1", agent_name="profile_agent",
                          invocation_id="inv-1")
    note = "x" * 470 + f" contact {EMAIL} today"  # the email straddles the 500-char cut
    with captured_logs() as logs:
        obs.trace_before_tool(tool, {"note": note}, ctx)
    args = logs.records[-1].fields["args"]
    assert args.endswith("...<truncated>")
    assert "jamie" not in args and "example.com" not in args
    assert obs.METRICS.counters["pii.redactions"] == 1


def test_log_filter_scrubs_records_that_bypass_log_event():
    record = logging.LogRecord("pantry_to_plate.tools", logging.WARNING, __file__, 1,
                               "lookup failed for %s", (EMAIL,), None)
    record.fields = {"detail": PHONE_US}
    assert obs.PiiRedactingFilter().filter(record) is True
    assert record.getMessage() == "lookup failed for [REDACTED_EMAIL]"
    assert record.fields == {"detail": "[REDACTED_PHONE]"}
    assert obs.METRICS.counters["pii.redactions"] == 2


def test_trace_before_model_scrub_counts_and_logs():
    ctx = SimpleNamespace(agent_name="concierge", invocation_id="inv-7")
    part = _part(f"Ship to 123 Main Street, card {CARD}")
    request = SimpleNamespace(model="gemini-2.5-flash", contents=[_user(part)])
    with captured_logs() as logs:
        assert obs.trace_before_model_scrub(ctx, request) is None
    assert obs.METRICS.counters["pii.redactions.model_input"] == 2
    event = logs.records[-1].fields
    assert event["event"] == "pii_scrubbed" and event["count"] == 2
    assert event["agent"] == "concierge" and event["invocation_id"] == "inv-7"
    assert request.contents[0].parts[0].text == "Ship to [REDACTED_ADDRESS], card [REDACTED_CARD]"
    assert part.text == f"Ship to 123 Main Street, card {CARD}"


def test_trace_before_model_scrub_is_silent_for_clean_requests():
    ctx = SimpleNamespace(agent_name="concierge", invocation_id="inv-8")
    request = SimpleNamespace(contents=[_user(_part("plan 3 dinners"))])
    with captured_logs() as logs:
        assert obs.trace_before_model_scrub(ctx, request) is None
        assert obs.trace_before_model_scrub(ctx, None) is None
    assert obs.METRICS.snapshot()["counters"] == {}
    assert logs.records == []


# --- Traces -----------------------------------------------------------------------------------


def test_pii_module_does_not_import_opentelemetry_or_adk_at_import_time():
    tree = ast.parse((ROOT / "pantry_to_plate" / "pii.py").read_text())
    modules = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            modules += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules.append(node.module or "")
    assert modules and not any(m.startswith(("opentelemetry", "google")) for m in modules)


def test_setup_tracing_turns_off_adk_message_capture():
    with env(**_TRACING_ENV):
        assert obs.setup_tracing() == "disabled"
        assert os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] == "false"
    with env(**{**_TRACING_ENV, "ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS": "true"}):
        obs.setup_tracing()
        assert os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] == "true"  # explicit wins
    with env(**{**_TRACING_ENV, "PII_REDACTION": "false"}):
        obs.setup_tracing()
        assert "ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS" not in os.environ


def _tracer_with_memory_exporter(on_redact=None):
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    memory = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(
        SimpleSpanProcessor(pii.make_redacting_exporter(memory, on_redact=on_redact)))
    return provider.get_tracer("test_pii"), memory, provider


def test_redacting_exporter_scrubs_attributes_events_and_status():
    redactions = []
    tracer, memory, provider = _tracer_with_memory_exporter(on_redact=redactions.append)
    llm_request = json.dumps({"contents": [{"role": "user", "parts": [
        {"text": f"I'm at 123 Main Street, call {PHONE_US}"}]}]})
    try:
        with tracer.start_as_current_span("call_llm") as span:
            trace_id = span.get_span_context().trace_id
            span.set_attribute("gcp.vertex.agent.llm_request", llm_request)
            span.set_attribute("gen_ai.request.model", "gemini-2.5-flash")
            span.set_attribute("gen_ai.usage.input_tokens", 42)
            span.set_attribute("app.contacts", [EMAIL, "vegan"])
            span.add_event("user_note", {"note": "SSN 123-45-6789"})
            raise ValueError(f"could not reach {EMAIL}")
    except ValueError:
        pass
    (exported,) = memory.get_finished_spans()
    provider.shutdown()
    attributes = dict(exported.attributes)
    events = [dict(event.attributes or {}) for event in exported.events]
    dump = json.dumps([attributes, events, exported.status.description], default=str)
    for raw in (EMAIL, "555-0134", "123-45-6789", "Main Street"):
        assert raw not in dump, raw
    assert "[REDACTED_ADDRESS]" in attributes["gcp.vertex.agent.llm_request"]
    assert "[REDACTED_PHONE]" in attributes["gcp.vertex.agent.llm_request"]
    assert attributes["gen_ai.request.model"] == "gemini-2.5-flash"
    assert attributes["gen_ai.usage.input_tokens"] == 42
    assert tuple(attributes["app.contacts"]) == ("[REDACTED_EMAIL]", "vegan")
    assert events[0] == {"note": "SSN [REDACTED_SSN]"}
    assert exported.status.description == "ValueError: could not reach [REDACTED_EMAIL]"
    assert exported.name == "call_llm" and exported.get_span_context().trace_id == trace_id
    assert sum(redactions) >= 6


def test_redacting_exporter_passes_clean_spans_through_unchanged():
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    raw = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(raw))
    with provider.get_tracer("test_pii").start_as_current_span("execute_tool search") as span:
        span.set_attribute("gen_ai.tool.name", "search_recipes")
        span.set_attribute("gcp.vertex.agent.tool_call_args", '{"query": "curry", "limit": 5}')
    provider.shutdown()
    (clean,) = raw.get_finished_spans()
    inner = InMemorySpanExporter()
    pii.make_redacting_exporter(inner).export([clean])
    assert inner.get_finished_spans()[0] is clean  # nothing to redact: no copy is made


def test_redacting_exporter_drops_content_attributes_if_redaction_fails():
    tracer, memory, provider = _tracer_with_memory_exporter()
    original = pii._redact_span

    def broken(span):
        raise RuntimeError("synthetic redactor failure")

    pii._redact_span = broken
    try:
        with tracer.start_as_current_span("call_llm") as span:
            span.set_attribute("gcp.vertex.agent.llm_request", f"email {EMAIL}")
            span.set_attribute("gcp.vertex.agent.tool_response", f'{{"email": "{EMAIL}"}}')
            span.set_attribute("gen_ai.request.model", "gemini-2.5-flash")
            span.set_attribute("app.note", f"email {EMAIL}")
            span.add_event("user_note", {"note": EMAIL})
    finally:
        pii._redact_span = original
    (exported,) = memory.get_finished_spans()
    provider.shutdown()
    attributes = dict(exported.attributes)
    assert "gcp.vertex.agent.llm_request" not in attributes
    assert "gcp.vertex.agent.tool_response" not in attributes
    assert attributes["gen_ai.request.model"] == "gemini-2.5-flash"
    assert attributes["app.note"] == "email [REDACTED_EMAIL]"
    assert tuple(exported.events) == ()
    assert pii.redaction_stats()["span_fallback"] == 1


def test_redacting_exporter_delegates_shutdown_and_force_flush():
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace.export import SpanExporter

    calls = []

    class Inner:
        def export(self, spans):
            calls.append(("export", len(spans)))

        def shutdown(self):
            calls.append(("shutdown",))

        def force_flush(self, timeout_millis=30000):
            calls.append(("force_flush", timeout_millis))
            return True

    wrapper = pii.make_redacting_exporter(Inner())
    assert isinstance(wrapper, pii.RedactingSpanExporter)
    assert isinstance(wrapper, SpanExporter)
    assert wrapper.force_flush(1234) is True
    wrapper.shutdown()
    assert calls == [("force_flush", 1234), ("shutdown",)]


def test_setup_tracing_wraps_every_exporter():
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry import trace
    from opentelemetry.sdk.trace.export import ConsoleSpanExporter

    providers, wrapped = [], []
    real_set_provider, real_make = trace.set_tracer_provider, pii.make_redacting_exporter

    def spy_make(inner, **kwargs):
        wrapped.append(inner)
        return real_make(inner, **kwargs)

    trace.set_tracer_provider = providers.append
    pii.make_redacting_exporter = spy_make
    try:
        with env(**{**_TRACING_ENV, "OTEL_CONSOLE_EXPORT": "true"}):
            assert obs.setup_tracing() == "console"
            assert os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] == "false"
        with env(**{**_TRACING_ENV, "OTEL_CONSOLE_EXPORT": "true", "PII_REDACTION": "false"}):
            assert obs.setup_tracing() == "console"  # redaction off: exporter not wrapped
    finally:
        trace.set_tracer_provider, pii.make_redacting_exporter = real_set_provider, real_make
        for provider in providers:
            provider.shutdown()
    assert len(providers) == 2
    assert len(wrapped) == 1 and isinstance(wrapped[0], ConsoleSpanExporter)
