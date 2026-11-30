"""Strategic model routing for Pantry-to-Plate.

Each agent is matched to a model tier by task difficulty, and the planner is re-routed at run time.
Every tier can be overridden with an environment variable:

| Tier     | Env var              | Default                 | Used for                                    |
|----------|----------------------|-------------------------|---------------------------------------------|
| fast     | PANTRY_FAST_MODEL    | gemini-3.5-flash-lite   | extraction, verification, formatting,       |
|          |                      |                         | parallel insights, compaction summaries     |
| balanced | PANTRY_MODEL         | gemini-3.5-flash        | conversation + tool orchestration (concierge)|
|          |                      |                         | and the first planning attempt              |
| smart    | PANTRY_SMART_MODEL   | gemini-3.5-pro          | hard constraint satisfaction: planner       |
|          |                      |                         | retries / highly constrained profiles       |

Dynamic behaviour:
* ``route_planner_model`` (before_model_callback) escalates the planner to the smart tier when the
  critic already rejected a draft in this invocation, or when the profile has many hard constraints.
* ``model_fallback_on_error`` (on_model_error_callback) retries a failed call once on the balanced
  model when a routed model is unavailable or overloaded (404 / 429 / 5xx), so an unavailable tier
  degrades gracefully instead of breaking the pipeline.
* Every model is built with HTTP retry + exponential backoff for transient errors.
"""

import os
from typing import Any, Optional

from . import observability as obs
from .tools.common import PLAN_REJECTIONS_KEY, get_preferences_from_state

FAST, BALANCED, SMART = "fast", "balanced", "smart"

DEFAULT_TIER_MODELS = {
    FAST: "gemini-3.5-flash-lite",
    BALANCED: "gemini-3.5-flash",
    SMART: "gemini-3.5-pro",
}
TIER_ENV_VARS = {FAST: "PANTRY_FAST_MODEL", BALANCED: "PANTRY_MODEL", SMART: "PANTRY_SMART_MODEL"}

# Static routing table: agent -> tier (cost/latency matched to how hard the agent's job is).
AGENT_TIERS = {
    "concierge": BALANCED,  # open-ended conversation, delegation, HITL tools
    "profile_agent": FAST,  # summarise state into a constraints brief
    "planner_agent": BALANCED,  # constraint satisfaction; escalates to SMART dynamically
    "critic_agent": FAST,  # tool-driven verification (evaluate_plan does the real checking)
    "nutrition_agent": FAST,  # summarise a deterministic nutrition report
    "savings_agent": FAST,  # summarise deterministic swap suggestions
    "grocery_agent": FAST,  # format tool output as Markdown
    "compaction_summarizer": FAST,  # summarise old events for context compaction
}

# A profile with at least this many hard constraints goes straight to the smart tier.
COMPLEX_PROFILE_THRESHOLD = 4
RETRYABLE_HTTP_STATUS = [408, 429, 500, 502, 503, 504]
_FALLBACK_MARKERS = (
    "not found", "not_found", "404", "is not supported", "unsupported model",
    "resource_exhausted", "429", "unavailable", "503", "overloaded", "500", "internal",
)


def tier_models() -> dict[str, str]:
    """Resolved model name per tier (env overrides applied at call time)."""
    return {tier: os.getenv(TIER_ENV_VARS[tier], DEFAULT_TIER_MODELS[tier]) for tier in TIER_ENV_VARS}


def model_name_for(agent_name: str) -> str:
    return tier_models()[AGENT_TIERS.get(agent_name, BALANCED)]


def build_model(agent_name: str) -> Any:
    """ADK Gemini model for the agent's tier, with retry + exponential backoff."""
    from google.adk.models import Gemini
    from google.genai import types

    return Gemini(
        model=model_name_for(agent_name),
        retry_options=types.HttpRetryOptions(
            attempts=3,
            initial_delay=1.0,
            max_delay=10.0,
            exp_base=2.0,
            http_status_codes=RETRYABLE_HTTP_STATUS,
        ),
    )


def constraint_count(prefs: dict) -> int:
    """Number of hard constraints in a preference profile."""
    return (
        len(prefs.get("allergies") or [])
        + len(prefs.get("disliked_ingredients") or [])
        + sum(1 for key in ("diet", "max_prep_minutes", "calorie_target_per_meal") if prefs.get(key))
    )


def choose_planner_tier(state: Any, invocation_id: Optional[str]) -> tuple[str, str]:
    """Pure routing decision for the planner. Returns (tier, reason)."""
    rejections = state.get(PLAN_REJECTIONS_KEY) or {}
    if rejections.get("count") and rejections.get("invocation_id") == invocation_id:
        return SMART, f"critic_rejected_{rejections['count']}_draft(s)"
    n = constraint_count(get_preferences_from_state(state))
    if n >= COMPLEX_PROFILE_THRESHOLD:
        return SMART, f"{n}_hard_constraints"
    return BALANCED, "default"


def route_planner_model(callback_context: Any, llm_request: Any) -> None:
    """before_model_callback: picks the planner's model for this call (never short-circuits)."""
    tier, reason = choose_planner_tier(callback_context.state, callback_context.invocation_id)
    model = tier_models()[tier]
    llm_request.model = model
    obs.METRICS.inc(f"model_routing.{tier}")
    obs.log_event("model_routed", agent=callback_context.agent_name,
                  invocation_id=callback_context.invocation_id, tier=tier, model=model,
                  reason=reason)
    return None


def should_fallback(error: Exception) -> bool:
    code = getattr(error, "code", None) or getattr(error, "status_code", None)
    if isinstance(code, int) and (code in (404, 429) or code >= 500):
        return True
    text = f"{type(error).__name__} {error}".lower()
    return any(marker in text for marker in _FALLBACK_MARKERS)


async def model_fallback_on_error(callback_context: Any, llm_request: Any,
                                  error: Exception) -> Optional[Any]:
    """on_model_error_callback: retry once on the balanced model, else let the error surface."""
    fallback = tier_models()[BALANCED]
    failed = getattr(llm_request, "model", None)
    if failed == fallback or not should_fallback(error):
        return None
    obs.METRICS.inc("model_fallbacks")
    obs.log_event("model_fallback", agent=callback_context.agent_name,
                  invocation_id=callback_context.invocation_id, failed_model=failed,
                  fallback_model=fallback, error=str(error)[:300])
    try:
        from google.adk.models import Gemini

        llm_request.model = fallback
        final = None
        async for response in Gemini(model=fallback).generate_content_async(llm_request,
                                                                            stream=False):
            final = response
        return final
    except Exception as exc:  # noqa: BLE001 - surface the original error instead
        obs.log_event("model_fallback_failed", agent=callback_context.agent_name,
                      error=str(exc)[:300])
        return None
