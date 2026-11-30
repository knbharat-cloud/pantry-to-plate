"""PII redaction for logs, model input and traces (pure Python; OpenTelemetry is optional).

Pantry-to-Plate only needs pantry items, dietary preferences and budgets, so anything that looks
like personal data or a credential is actively scrubbed before it leaves the process:

* **Logs** - ``observability.log_event`` redacts every structured field (tool args/results are
  redacted *before* truncation, so a cut can never leave half an email behind) and the JSON log
  handler re-checks every record as a last line of defence.
* **Model input** - ``scrub_llm_request`` (a before-model callback) redacts the text of user
  turns copy-on-write: session events are never mutated, and model turns, thoughts/thought
  signatures and function calls/responses are passed through untouched.
* **Traces** - ``make_redacting_exporter`` wraps every OpenTelemetry span exporter so span names,
  attributes, event attributes and error descriptions are redacted before export. If a span
  cannot be redacted, its content attributes are dropped instead of leaked.
  ``observability.setup_tracing`` additionally switches off ADK's copying of raw LLM
  requests/responses into span attributes (``ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false``).

Detected: emails, phone numbers (US and international), Luhn-valid payment card numbers, US SSNs,
IPv4 addresses, street addresses and secrets (Google API keys, GitHub/Slack/AWS tokens, JWTs,
``Authorization``/``Bearer`` credentials, ``password=...``-style assignments, private keys). The
patterns are tuned so ordinary meal-planning text ("5 dinners for 2 under $60", "400 g",
"2026-11-30", "r003", "520 kcal") is never touched.

Redaction is on by default; set ``PII_REDACTION=false`` to turn it off (e.g. local debugging with
synthetic data). ``redact_text``/``redact`` always redact when called directly - the toggle
governs the integration points (logs, model input and span export).
"""

from __future__ import annotations

import copy
import inspect
import os
import re
import threading
from collections import Counter
from collections.abc import Callable, Mapping
from typing import Any, NamedTuple, Optional, Union

_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def redaction_enabled() -> bool:
    """True unless ``PII_REDACTION`` is set to a false-like value. Read on every call."""
    return os.getenv("PII_REDACTION", "true").strip().lower() not in _FALSE_VALUES


#: Setting at import time; prefer ``redaction_enabled()``, which follows later env changes.
PII_REDACTION_ENABLED = redaction_enabled()

EMAIL_TOKEN = "[REDACTED_EMAIL]"
PHONE_TOKEN = "[REDACTED_PHONE]"
CARD_TOKEN = "[REDACTED_CARD]"
SSN_TOKEN = "[REDACTED_SSN]"
IP_TOKEN = "[REDACTED_IP]"
SECRET_TOKEN = "[REDACTED_SECRET]"
ADDRESS_TOKEN = "[REDACTED_ADDRESS]"
_TOKEN_PREFIX = "[REDACTED_"


# --- Validators -------------------------------------------------------------------------------
def _luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        digit = ord(char) - 48
        if index % 2:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0


def _looks_like_token(value: str) -> bool:
    """Credential-shaped, as opposed to prose ("bearer tokens", "authorization: required")."""
    return len(value) >= 6 and (len(value) >= 20 or any(c.isdigit() for c in value))


# --- Payment cards: any run of >= 13 digits with single space/dash separators is a candidate;
# only windows with a real card layout, a card-network first digit and a valid Luhn checksum
# are replaced, so other numbers in the same run (quantities, order numbers) are kept. Runs
# glued to letters (hex trace ids, base64) are not candidates.
_CARD_CANDIDATE = re.compile(r"(?<!\w)[0-9](?:[ -]?[0-9]){12,}(?!\w)")
_DIGIT_RUN = re.compile(r"[0-9]+")


def _card_layout(sizes: list[int]) -> bool:
    """One block of 13-19 digits, 4-4-4-4(-1..4), or Amex / Diners 4-6-5 / 4-6-4."""
    if not 13 <= sum(sizes) <= 19:
        return False
    if len(sizes) == 1:
        return True
    if all(size == 4 for size in sizes[:-1]) and sizes[-1] <= 4:
        return True
    return sizes in ([4, 6, 5], [4, 6, 4])


def _redact_cards(match: re.Match) -> tuple[str, int]:
    text = match.group(0)
    runs = [m.span() for m in _DIGIT_RUN.finditer(text)]
    pieces: list[str] = []
    last = count = i = 0
    while i < len(runs):
        end = None
        for j in range(min(len(runs), i + 5), i, -1):
            window = runs[i:j]
            if not _card_layout([e - s for s, e in window]):
                continue
            digits = "".join(text[s:e] for s, e in window)
            if digits[0] in "23456" and _luhn_valid(digits):
                end = j
                break
        if end is None:
            i += 1
            continue
        pieces += [text[last:runs[i][0]], CARD_TOKEN]
        last, count, i = runs[end - 1][1], count + 1, end
    if not count:
        return text, 0
    pieces.append(text[last:])
    return "".join(pieces), count


# --- Phone numbers ----------------------------------------------------------------------------
# International: "+" then 10-15 digits with optional separators.
_PHONE_INTL = re.compile(r"(?<![\w+])\+[0-9][0-9 ().-]{7,22}[0-9](?![0-9])")


def _redact_intl_phone(match: re.Match) -> tuple[str, int]:
    """Redacts the longest leading run of 10-15 digits that ends on a digit-group boundary."""
    text = match.group(0)
    digits, cut = 0, None
    for index, char in enumerate(text):
        if char not in "0123456789":
            continue
        digits += 1
        if digits > 15:
            break
        if digits >= 10 and (index + 1 == len(text) or text[index + 1] not in "0123456789"):
            cut = index + 1
    if cut is None:
        return text, 0
    return PHONE_TOKEN + text[cut:], 1


# --- Patterns ---------------------------------------------------------------------------------
_KEY_CHARS = r"[A-Za-z0-9_-]"
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----", re.DOTALL)
_GOOGLE_API_KEY = re.compile(r"AIza[0-9A-Za-z_-]{35}")
_GITHUB_TOKEN = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,})")
_SLACK_TOKEN = re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")
_AWS_ACCESS_KEY = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_JWT = re.compile(rf"\beyJ{_KEY_CHARS}{{5,}}\.eyJ{_KEY_CHARS}{{5,}}\.{_KEY_CHARS}{{10,}}")
_AUTH_PREFIX = r"""(?i)(?<![a-z0-9])(?:proxy-)?authorization["']?\s*[:=]\s*["']?"""
_AUTH_SCHEME = re.compile(  # Authorization: Bearer|Basic|Token <credential> -> keep the scheme
    _AUTH_PREFIX + r"""(?:bearer|basic|token|digest|negotiate)\s+([^\s"',;]{4,})""")
_AUTH_RAW = re.compile(_AUTH_PREFIX + r"""([^\s"',;]{6,})""")  # Authorization: <credential>
_BEARER = re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/-]*[A-Za-z0-9_~+/]=*)")
_CREDENTIAL = re.compile(  # api_key=..., "password": "...", DB_PASSWORD=...
    r"""(?i)(?<![a-z0-9])(?:api[_-]?key|apikey|access[_-]?token|auth[_-]?token|"""
    r"""refresh[_-]?token|id[_-]?token|client[_-]?secret|secret[_-]?key|private[_-]?key|"""
    r"""password|passwd|pwd)["']?\s*[:=]\s*"""
    r"""(?:"([^"\n]{1,256})"|'([^'\n]{1,256})'|([^\s"',;&]{4,}))""")
_EMAIL = re.compile(r"(?<![\w.%+-])[\w.%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}(?![\w-])")
_SSN = re.compile(r"(?<![0-9])[0-9]{3}-[0-9]{2}-[0-9]{4}(?![0-9])")
_SSN_CONTEXT = re.compile(
    r"(?i)\b(?:ssn|social security(?: number| no\.?)?)\b[^0-9\n]{0,10}?"
    r"([0-9]{3} ?[0-9]{2} ?[0-9]{4})(?![0-9])")
_PHONE_NANP = re.compile(  # (415) 555-0134, 415-555-0134, 415.555.0134, +1 415 555 0134
    r"(?<![0-9+])(?:\+?1[ .-]?)?(?:\([0-9]{3}\)[ .-]?|[0-9]{3}[ .-])[0-9]{3}[ .-][0-9]{4}(?![0-9])")
_PHONE_CONTEXT = re.compile(  # "call me at 4155550134"
    r"(?i)\b(?:phone|tel|telephone|mobile|cell|call|whatsapp|sms|fax)\b[^0-9\n]{0,16}?"
    r"(\+?[0-9]{10,15})(?![0-9])")
_OCTET = r"(?:25[0-5]|2[0-4][0-9]|1[0-9]{2}|[1-9]?[0-9])"
_IPV4 = re.compile(rf"(?<![0-9.]){_OCTET}(?:\.{_OCTET}){{3}}(?![0-9]|\.[0-9])")
_STREET_SUFFIX = ("Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|"
                  "Terrace|Ter|Parkway|Pkwy|Highway|Hwy")
_ADDRESS = re.compile(
    r"(?<![\w$.,/-])[0-9]{1,6}[A-Za-z]?\s+"                             # 123, 221B
    r"(?:(?:[NSEW]|North|South|East|West)\.?\s+)?"                      # optional direction
    r"(?:(?:[A-Z][A-Za-z'-]*|[0-9]{1,3}(?:st|nd|rd|th))\.?\s+){1,4}?"   # Main, 5th, Old Mill
    rf"(?i:{_STREET_SUFFIX})\b\.?"                                      # Street, St., Ave
    r"(?:,?\s+(?:Apt|Apartment|Suite|Ste|Unit|\#)\.?\s*[A-Za-z0-9-]{1,6}\b)?")
_PO_BOX = re.compile(r"(?i)\bP\.?\s?O\.?\s*Box\s+[0-9]{1,6}\b")

# Cheap pre-filter: every rule needs a digit, an "@" or one of these secret markers.
_MAYBE_SENSITIVE = re.compile(
    r"[0-9@]|AIza|gh[pousr]_|github_pat_|xox[abposr]-|eyJ|AKIA|ASIA|-----BEGIN"
    r"|(?i:bearer|authorization|key|token|secret|passw|pwd)")

_Group = Union[int, tuple[int, ...]]


class _Rule(NamedTuple):
    kind: str
    pattern: re.Pattern
    token: str
    group: _Group = 0  # capture group(s) to replace; the first one that matched wins
    validate: Optional[Callable[[str], bool]] = None
    handler: Optional[Callable[[re.Match], tuple[str, int]]] = None


# Order matters: secrets, email, cards (Luhn), SSN, phone, IP, address - so that e.g. a card
# number is never half-eaten by the phone pattern.
_RULES: tuple[_Rule, ...] = (
    _Rule("SECRET", _PRIVATE_KEY, SECRET_TOKEN),
    _Rule("SECRET", _GOOGLE_API_KEY, SECRET_TOKEN),
    _Rule("SECRET", _GITHUB_TOKEN, SECRET_TOKEN),
    _Rule("SECRET", _SLACK_TOKEN, SECRET_TOKEN),
    _Rule("SECRET", _AWS_ACCESS_KEY, SECRET_TOKEN),
    _Rule("SECRET", _JWT, SECRET_TOKEN),
    _Rule("SECRET", _AUTH_SCHEME, SECRET_TOKEN, group=1),
    _Rule("SECRET", _AUTH_RAW, SECRET_TOKEN, group=1, validate=_looks_like_token),
    _Rule("SECRET", _BEARER, SECRET_TOKEN, group=1, validate=_looks_like_token),
    _Rule("SECRET", _CREDENTIAL, SECRET_TOKEN, group=(1, 2, 3)),
    _Rule("EMAIL", _EMAIL, EMAIL_TOKEN),
    _Rule("CARD", _CARD_CANDIDATE, CARD_TOKEN, handler=_redact_cards),
    _Rule("SSN", _SSN, SSN_TOKEN),
    _Rule("SSN", _SSN_CONTEXT, SSN_TOKEN, group=1),
    _Rule("PHONE", _PHONE_INTL, PHONE_TOKEN, handler=_redact_intl_phone),
    _Rule("PHONE", _PHONE_NANP, PHONE_TOKEN),
    _Rule("PHONE", _PHONE_CONTEXT, PHONE_TOKEN, group=1),
    _Rule("IP", _IPV4, IP_TOKEN),
    _Rule("ADDRESS", _ADDRESS, ADDRESS_TOKEN),
    _Rule("ADDRESS", _PO_BOX, ADDRESS_TOKEN),
)

# Module-level redaction counters by kind (plus span fallback/drop events), for diagnostics.
_stats: Counter = Counter()
_stats_lock = threading.Lock()


def _record(counts: Mapping[str, int]) -> None:
    with _stats_lock:
        _stats.update(counts)


def redaction_stats() -> dict[str, int]:
    """Redactions performed in this process, by kind (e.g. ``{"EMAIL": 3, "PHONE": 1}``)."""
    with _stats_lock:
        return dict(_stats)


def reset_redaction_stats() -> None:
    with _stats_lock:
        _stats.clear()


def _apply_rule(rule: _Rule, text: str) -> tuple[str, int]:
    count = 0

    def replace(match: re.Match) -> str:
        nonlocal count
        if rule.handler is not None:
            replaced, n = rule.handler(match)
            count += n
            return replaced
        groups = rule.group if isinstance(rule.group, tuple) else (rule.group,)
        group = next((g for g in groups if match.group(g) is not None), None)
        if group is None:
            return match.group(0)
        value = match.group(group)
        if _TOKEN_PREFIX in value or (rule.validate is not None and not rule.validate(value)):
            return match.group(0)
        count += 1
        whole, offset = match.group(0), match.start(0)
        start, end = match.span(group)
        return whole[: start - offset] + rule.token + whole[end - offset:]

    redacted = rule.pattern.sub(replace, text)
    return (redacted, count) if count else (text, 0)


def redact_text(text: str) -> tuple[str, int]:
    """Redacts PII and secrets in ``text``. Returns ``(redacted_text, number_of_redactions)``.

    Idempotent: replacement tokens never match again, so re-redacting counts 0.
    """
    if not isinstance(text, str) or not text or not _MAYBE_SENSITIVE.search(text):
        return text, 0
    by_kind: Counter = Counter()
    for rule in _RULES:
        text, count = _apply_rule(rule, text)
        if count:
            by_kind[rule.kind] += count
    total = sum(by_kind.values())
    if total:
        _record(by_kind)
    return text, total


_MAX_DEPTH = 32


def _redact_obj(obj: Any, stringify_unknown: bool, depth: int) -> tuple[Any, int]:
    if obj is None or isinstance(obj, (bool, int, float, bytes)):
        return obj, 0
    if isinstance(obj, str):
        return redact_text(obj)
    if depth >= _MAX_DEPTH:  # pathological nesting: flatten to text rather than skip it
        return redact_text(str(obj))
    if isinstance(obj, Mapping):
        out, total = {}, 0
        for key, value in obj.items():
            new_key, n_key = redact_text(key) if isinstance(key, str) else (key, 0)
            new_value, n_value = _redact_obj(value, stringify_unknown, depth + 1)
            out[new_key] = new_value
            total += n_key + n_value
        return out, total
    if isinstance(obj, (list, tuple, set, frozenset)):
        items, total = [], 0
        for item in obj:
            new_item, n = _redact_obj(item, stringify_unknown, depth + 1)
            items.append(new_item)
            total += n
        if isinstance(obj, list):
            return items, total
        if isinstance(obj, tuple):
            return (type(obj)(*items) if hasattr(obj, "_fields") else tuple(items)), total
        return type(obj)(items), total
    if stringify_unknown:  # e.g. log fields that the JSON formatter would str() anyway
        return redact_text(str(obj))
    return obj, 0


def redact_with_count(obj: Any, *, stringify_unknown: bool = False) -> tuple[Any, int]:
    """Recursively redacts strings in dicts/lists/tuples/sets. Returns ``(copy, count)``.

    Dict keys are redacted too; numbers, booleans, None and bytes are returned as-is. Other
    objects are returned unchanged, or as redacted ``str(obj)`` when ``stringify_unknown``.
    """
    return _redact_obj(obj, stringify_unknown, 0)


def redact(obj: Any) -> Any:
    """Redacted copy of ``obj`` (see ``redact_with_count``); totals go to ``redaction_stats``."""
    return redact_with_count(obj)[0]


# --- Model input ------------------------------------------------------------------------------
def _passthrough_part(part: Any) -> bool:
    """Parts that must reach the model byte-for-byte: tool traffic and thoughts/signatures."""
    return (getattr(part, "function_call", None) is not None
            or getattr(part, "function_response", None) is not None
            or bool(getattr(part, "thought", None))
            or bool(getattr(part, "thought_signature", None)))


def scrub_llm_request(llm_request: Any) -> int:
    """Redacts PII in the text of user turns of an ADK ``LlmRequest``. Returns #redactions.

    Copy-on-write: user contents that contain PII are ``copy.deepcopy``-ed, redacted and swapped
    into a new ``llm_request.contents`` list, so the original objects (which may be session
    events) are never mutated. Only ``role == "user"`` contents are touched; model turns, parts
    with ``thought``/``thought_signature`` and function_call/function_response parts are left
    exactly as they are. Works with google.genai pydantic types and with simple fakes.
    """
    if llm_request is None or not redaction_enabled():
        return 0
    contents = getattr(llm_request, "contents", None)
    if not contents:
        return 0
    pending: dict[int, dict[int, str]] = {}
    total = 0
    for ci, content in enumerate(contents):
        if getattr(content, "role", None) != "user":
            continue
        for pi, part in enumerate(getattr(content, "parts", None) or ()):
            text = getattr(part, "text", None)
            if not isinstance(text, str) or not text or _passthrough_part(part):
                continue
            redacted, count = redact_text(text)
            if count:
                pending.setdefault(ci, {})[pi] = redacted
                total += count
    if not total:
        return 0
    new_contents = list(contents)
    for ci, texts in pending.items():
        content = copy.deepcopy(contents[ci])
        parts = content.parts
        for pi, text in texts.items():
            parts[pi].text = text
        new_contents[ci] = content
    llm_request.contents = new_contents
    return total


# --- OpenTelemetry ----------------------------------------------------------------------------
#: Attribute keys that carry conversation payloads; dropped if a span cannot be redacted.
CONTENT_ATTRIBUTE_MARKERS = (
    "content", "prompt", "completion", "llm_request", "llm_response", "tool_call.arguments",
    "tool_call.result", "tool_response",
    # ADK and OpenTelemetry GenAI semantic-convention spellings of the same payloads.
    "tool_call_args", "tool.call.arguments", "tool.call.result", "input.messages",
    "output.messages", "system_instructions", "gcp.vertex.agent.data",
)
_SPAN_FIELDS = ("name", "context", "parent", "resource", "attributes", "events", "links", "kind",
                "status", "start_time", "end_time", "instrumentation_scope")
_span_params: Optional[frozenset] = None


def is_content_attribute(key: str) -> bool:
    lowered = str(key).lower()
    return any(marker in lowered for marker in CONTENT_ATTRIBUTE_MARKERS)


def _redact_mapping(mapping: Any) -> tuple[Optional[dict], int]:
    if not mapping:
        return None, 0
    out, total = {}, 0
    for key, value in mapping.items():
        out[key], count = redact_with_count(value)
        total += count
    return (out, total) if total else (None, 0)


def _rebuild_span(span: Any, **overrides: Any) -> Any:
    from opentelemetry.sdk.trace import ReadableSpan

    global _span_params
    if _span_params is None:
        try:
            _span_params = frozenset(inspect.signature(ReadableSpan.__init__).parameters)
        except (TypeError, ValueError):
            _span_params = frozenset(_SPAN_FIELDS)
    fields = {
        "name": span.name,
        "context": span.get_span_context(),
        "parent": span.parent,
        "resource": span.resource,
        "attributes": dict(span.attributes or {}),
        "events": tuple(span.events or ()),
        "links": tuple(span.links or ()),
        "kind": span.kind,
        "status": span.status,
        "start_time": span.start_time,
        "end_time": span.end_time,
        "instrumentation_scope": getattr(span, "instrumentation_scope", None),
        # Deprecated twin of instrumentation_scope; the SDK still sets it on every span.
        "instrumentation_info": getattr(span, "_instrumentation_info", None),
    }
    fields.update(overrides)
    return ReadableSpan(**{k: v for k, v in fields.items() if k in _span_params})


def _redact_span(span: Any) -> tuple[Any, int]:
    """``(span, 0)`` if the span holds no PII, else ``(redacted copy, #redactions)``."""
    from opentelemetry.sdk.trace import Event
    from opentelemetry.trace import Link, Status

    overrides: dict[str, Any] = {}
    total = 0
    name, count = redact_text(span.name)
    if count:
        overrides["name"], total = name, total + count
    attributes, count = _redact_mapping(span.attributes)
    if count:
        overrides["attributes"], total = attributes, total + count

    events, changed = [], 0
    for event in span.events or ():
        event_name, n_name = redact_text(event.name)
        event_attrs, n_attrs = _redact_mapping(event.attributes)
        if n_name or n_attrs:
            event = Event(name=event_name, timestamp=event.timestamp,
                          attributes=event_attrs if n_attrs else event.attributes)
            changed += n_name + n_attrs
        events.append(event)
    if changed:
        overrides["events"], total = tuple(events), total + changed

    links, changed = [], 0
    for link in span.links or ():
        link_attrs, count = _redact_mapping(link.attributes)
        if count:
            link = Link(link.context, link_attrs)
            changed += count
        links.append(link)
    if changed:
        overrides["links"], total = tuple(links), total + changed

    status = span.status
    description = getattr(status, "description", None)
    if description:
        description, count = redact_text(description)
        if count:  # e.g. "ValueError: could not reach <email>" recorded by OpenTelemetry
            overrides["status"], total = Status(status.status_code, description), total + count

    return (_rebuild_span(span, **overrides), total) if total else (span, 0)


def _strip_span(span: Any) -> Any:
    """Fallback when redaction fails: keep identity/timing, drop anything that may hold content."""
    from opentelemetry.trace import Status

    attributes = {}
    for key, value in dict(span.attributes or {}).items():
        if is_content_attribute(key):
            continue
        try:
            attributes[key] = redact(value)
        except Exception:  # noqa: BLE001 - cannot vouch for this value, so drop it
            continue
    try:
        name = redact_text(span.name)[0]
    except Exception:  # noqa: BLE001
        name = "span"
    return _rebuild_span(span, name=name, attributes=attributes, events=(), links=(),
                         status=Status(span.status.status_code))


_exporter_class: Optional[type] = None
_exporter_lock = threading.Lock()


def redacting_exporter_class() -> type:
    """The ``RedactingSpanExporter`` class (built on first use; needs opentelemetry-sdk)."""
    global _exporter_class
    with _exporter_lock:
        if _exporter_class is None:
            _exporter_class = _build_exporter_class()
    return _exporter_class


def _build_exporter_class() -> type:
    from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult

    class RedactingSpanExporter(SpanExporter):
        """Wraps a span exporter and redacts PII from every span before delegating to it.

        Clean spans are passed through as-is; spans with PII are rebuilt as ``ReadableSpan``
        copies with redacted name, attributes (strings and sequences of strings), event/link
        attributes and status description. If redaction fails, the span is exported without its
        content attributes, events and error text - and dropped if even that fails - but never
        exported unredacted.
        """

        def __init__(self, inner: Any, on_redact: Optional[Callable[[int], None]] = None):
            self.inner = inner
            self._on_redact = on_redact

        def export(self, spans: Any) -> Any:
            safe, redactions = [], 0
            for span in spans:
                try:
                    clean, count = _redact_span(span)
                except Exception:  # noqa: BLE001 - fall back to dropping content
                    try:
                        clean, count = _strip_span(span), 0
                        _record({"span_fallback": 1})
                    except Exception:  # noqa: BLE001 - drop rather than leak
                        _record({"span_dropped": 1})
                        continue
                safe.append(clean)
                redactions += count
            if redactions and self._on_redact is not None:
                try:
                    self._on_redact(redactions)
                except Exception:  # noqa: BLE001 - metrics must never break export
                    pass
            if not safe:
                return SpanExportResult.SUCCESS
            return self.inner.export(safe)

        def shutdown(self) -> None:
            return self.inner.shutdown()

        def force_flush(self, timeout_millis: int = 30000) -> bool:
            flush = getattr(self.inner, "force_flush", None)
            return True if flush is None else flush(timeout_millis)

    RedactingSpanExporter.__qualname__ = "RedactingSpanExporter"
    return RedactingSpanExporter


def make_redacting_exporter(inner: Any,
                            on_redact: Optional[Callable[[int], None]] = None) -> Any:
    """Wraps an OpenTelemetry ``SpanExporter`` so that PII is redacted before export.

    ``on_redact(n)`` is called with the number of redactions in each exported batch (used for
    the ``pii.redactions.spans`` metric). OpenTelemetry is imported here, not at module import.
    """
    return redacting_exporter_class()(inner, on_redact=on_redact)


def __getattr__(name: str) -> Any:  # PEP 562: lazy, OpenTelemetry-dependent attribute
    if name == "RedactingSpanExporter":
        return redacting_exporter_class()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
