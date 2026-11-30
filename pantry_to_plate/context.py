"""Context-window management for Pantry-to-Plate.

The agent keeps prompts small and relevant with four complementary layers:

1. **Structured memory instead of raw history** - preferences, pantry and recent meals live in
   ``user:`` state and are injected into instructions; past conversations go to the ADK
   MemoryService and come back via ``preload_memory`` / ``load_memory``.
2. **Events compaction** (``App.events_compaction_config``) - every few turns ADK summarises older
   events with the fast model tier (``LlmEventSummarizer``); a token-threshold trigger acts as a
   safety net for very long sessions.
3. **Sliding window** (``sliding_window`` before_model_callback) - a hard cap on how many contents
   are sent per model call. It never splits a function_call / function_response pair and always
   starts on a real user turn.
4. **Context caching** (``App.context_cache_config``) - the static prefix (instructions + tool
   schemas) is cached by Gemini and reused across calls.
"""

import os
from typing import Any, Optional

from . import observability as obs

DEFAULT_MAX_CONTENTS = 40


def _enabled(env_var: str, default: str = "true") -> bool:
    return os.getenv(env_var, default).strip().lower() in {"1", "true", "yes", "on"}


def max_history_contents() -> int:
    return int(os.getenv("PANTRY_MAX_HISTORY_CONTENTS", str(DEFAULT_MAX_CONTENTS)))


def _is_user_text(content: Any) -> bool:
    """A plain user message: role=user, has text, and is not a function response."""
    if getattr(content, "role", None) != "user":
        return False
    parts = getattr(content, "parts", None) or []
    has_text = any(getattr(p, "text", None) for p in parts)
    has_fn_response = any(getattr(p, "function_response", None) for p in parts)
    return has_text and not has_fn_response


def trim_contents(contents: list, max_contents: int) -> list:
    """Keeps at most ``max_contents`` trailing contents, cut at a safe boundary.

    The cut point is moved forward to the first plain user message so the window never starts
    with an orphaned function response or a model turn (Gemini rejects those). If there is no
    safe cut point inside the window the original list is returned unchanged.
    """
    if max_contents <= 0 or len(contents) <= max_contents:
        return contents
    start = len(contents) - max_contents
    while start < len(contents) and not _is_user_text(contents[start]):
        start += 1
    if start >= len(contents):
        return contents
    return contents[start:]


def sliding_window(callback_context: Any, llm_request: Any,
                   max_contents: Optional[int] = None) -> int:
    """before_model_callback helper: trims ``llm_request.contents``. Returns #contents dropped."""
    limit = max_history_contents() if max_contents is None else max_contents
    contents = list(getattr(llm_request, "contents", None) or [])
    trimmed = trim_contents(contents, limit)
    dropped = len(contents) - len(trimmed)
    if dropped:
        llm_request.contents = trimmed
        obs.METRICS.inc("context.trimmed_contents", dropped)
        obs.log_event("context_trimmed", agent=getattr(callback_context, "agent_name", None),
                      invocation_id=getattr(callback_context, "invocation_id", None),
                      dropped=dropped, kept=len(trimmed))
    return dropped


def build_events_compaction_config() -> Optional[Any]:
    """ADK events compaction: summarise old turns with the fast model tier."""
    if not _enabled("PANTRY_COMPACTION"):
        return None
    from google.adk.apps.app import EventsCompactionConfig
    from google.adk.apps.llm_event_summarizer import LlmEventSummarizer

    from .routing import build_model

    return EventsCompactionConfig(
        summarizer=LlmEventSummarizer(llm=build_model("compaction_summarizer")),
        # Sliding-window trigger: every N new user turns, overlapping 1 turn for continuity.
        compaction_interval=int(os.getenv("PANTRY_COMPACTION_INTERVAL", "4")),
        overlap_size=1,
        # Token trigger: compact when a prompt reaches the threshold, keeping recent raw events.
        token_threshold=int(os.getenv("PANTRY_COMPACTION_TOKEN_THRESHOLD", "50000")),
        event_retention_size=int(os.getenv("PANTRY_COMPACTION_RETAIN_EVENTS", "12")),
    )


def build_context_cache_config() -> Optional[Any]:
    """Gemini context caching for the static prompt prefix (instructions + tool schemas)."""
    if not _enabled("PANTRY_CONTEXT_CACHE"):
        return None
    from google.adk.agents.context_cache_config import ContextCacheConfig

    return ContextCacheConfig(
        min_tokens=int(os.getenv("PANTRY_CACHE_MIN_TOKENS", "2048")),
        ttl_seconds=int(os.getenv("PANTRY_CACHE_TTL_SECONDS", "900")),
        cache_intervals=int(os.getenv("PANTRY_CACHE_INTERVALS", "8")),
    )
