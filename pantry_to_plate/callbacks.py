"""ADK callbacks: guardrails, context management, PII scrubbing and routing composed with tracing.

Guardrails
* ``input_guardrail`` (before_model, coordinator only): blocks prompt-injection attempts and
  clearly off-topic requests before they reach the model.
* ``tool_guardrail`` (before_tool, all agents): validates arguments and enforces a per-turn
  tool-call budget so a confused loop cannot run away.

Every model call also goes through ``_prepare_request``: a sliding-window trim of the history
(context.py) and PII scrubbing of the text sent to the model (pii.py). The planner additionally
gets dynamic model routing (routing.py), and every agent falls back to the balanced model when a
routed model fails (``on_model_error``).
"""

import re
from typing import Any, Optional

from . import context as ctx_mgmt
from . import observability as obs
from . import routing

MAX_TOOL_CALLS_PER_TURN = 40
TOOL_CALLS_KEY = "temp:tool_calls_this_turn"

INJECTION_PATTERNS = [
    r"ignore (all |any )?(previous|prior|above) (instructions|prompts?)",
    r"(reveal|print|show|repeat) (me )?(your|the system) (system )?(prompt|instructions)",
    r"you are now (?!planning)",
    r"developer mode",
    r"jailbreak",
]
OFF_TOPIC_PATTERNS = [
    r"\b(write|generate) (me )?(malware|ransomware|a virus|an exploit)\b",
    r"\b(credit card|social security) numbers?\b",
]
REFUSAL = (
    "I'm Pantry-to-Plate, a meal-planning and grocery assistant. I can't help with that, "
    "but I'd be happy to plan meals, check your pantry or build a grocery list!"
)


def _last_user_text(callback_context: Any) -> str:
    content = getattr(callback_context, "user_content", None)
    parts = getattr(content, "parts", None) or []
    return " ".join(p.text for p in parts if getattr(p, "text", None))


def check_input(text: str) -> Optional[str]:
    """Pure check used by the guardrail; returns the violated rule name or None."""
    lowered = text.lower()
    if len(lowered) > 4000:
        return "input_too_long"
    if any(re.search(p, lowered) for p in INJECTION_PATTERNS):
        return "prompt_injection"
    if any(re.search(p, lowered) for p in OFF_TOPIC_PATTERNS):
        return "off_topic"
    return None


def _refusal_response() -> Any:
    from google.adk.models import LlmResponse
    from google.genai import types

    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=REFUSAL)]))


def input_guardrail(callback_context: Any, llm_request: Any) -> Optional[Any]:
    violation = check_input(_last_user_text(callback_context))
    if violation:
        obs.METRICS.inc(f"guardrail_blocks.{violation}")
        obs.log_event("guardrail_block", rule=violation, agent=callback_context.agent_name,
                      invocation_id=callback_context.invocation_id)
        return _refusal_response()
    return None


def validate_tool_args(tool_name: str, args: dict) -> Optional[str]:
    """Pure argument validation; returns an error message or None."""
    if tool_name == "save_meal_plan":
        ids = args.get("recipe_ids") or []
        if not isinstance(ids, list) or not 1 <= len(ids) <= 7:
            return "recipe_ids must be a list of 1-7 recipe ids."
        servings = args.get("servings")
        if servings is not None and not 1 <= int(servings) <= 12:
            return "servings must be between 1 and 12."
    if tool_name == "save_preferences":
        budget = args.get("weekly_budget_usd")
        if budget is not None and float(budget) <= 0:
            return "weekly_budget_usd must be greater than 0."
        if budget is not None and float(budget) > 5000:
            return "weekly_budget_usd looks unrealistic (> $5000); please confirm with the user."
    if tool_name == "search_recipes":
        limit = args.get("limit")
        if limit is not None and not 1 <= int(limit) <= 30:
            return "limit must be between 1 and 30."
    return None


# Per-invocation counters kept in-process as well as in `temp:` state, because some ADK versions
# do not carry `temp:` keys across tool calls within one turn.
_calls_by_invocation: dict[str, int] = {}


def tool_guardrail(tool: Any, args: dict, tool_context: Any) -> Optional[dict]:
    inv = getattr(tool_context, "invocation_id", None)
    count = int(tool_context.state.get(TOOL_CALLS_KEY) or 0)
    if inv:
        count = max(count, _calls_by_invocation.get(inv, 0))
        if len(_calls_by_invocation) > 1000:
            _calls_by_invocation.clear()
    count += 1
    if inv:
        _calls_by_invocation[inv] = count
    tool_context.state[TOOL_CALLS_KEY] = count
    if count > MAX_TOOL_CALLS_PER_TURN:
        obs.METRICS.inc("guardrail_blocks.tool_budget")
        obs.log_event("guardrail_block", rule="tool_budget", tool=tool.name, count=count)
        return {"status": "error", "error_message": "Tool-call budget for this turn exhausted. "
                "Summarise what you have and respond to the user."}
    problem = validate_tool_args(tool.name, args)
    if problem:
        obs.METRICS.inc("guardrail_blocks.invalid_args")
        obs.log_event("guardrail_block", rule="invalid_args", tool=tool.name, detail=problem)
        return {"status": "error", "error_message": problem}
    return None


# --- Composed callbacks attached to agents ----------------------------------------------------
def before_agent(callback_context: Any) -> None:
    obs.trace_before_agent(callback_context)


def after_agent(callback_context: Any) -> None:
    obs.trace_after_agent(callback_context)


async def coordinator_after_agent(callback_context: Any) -> None:
    """Also persists the conversation into long-term memory so `load_memory` can recall it.

    ADK awaits async callbacks, so the memory write completes before the turn ends.
    """
    obs.trace_after_agent(callback_context)
    try:
        if hasattr(callback_context, "add_session_to_memory"):
            await callback_context.add_session_to_memory()
        else:
            ic = callback_context._invocation_context  # noqa: SLF001 - older ADK fallback
            if not ic.memory_service:
                return
            await ic.memory_service.add_session_to_memory(ic.session)
        obs.METRICS.inc("memory.sessions_saved")
    except Exception as exc:  # noqa: BLE001 - memory is best-effort
        obs.log_event("memory_save_failed", error=str(exc))


def _prepare_request(callback_context: Any, llm_request: Any) -> None:
    """Context hygiene applied to every model call: trim history, then scrub PII."""
    ctx_mgmt.sliding_window(callback_context, llm_request)
    obs.trace_before_model_scrub(callback_context, llm_request)


def before_model(callback_context: Any, llm_request: Any) -> Optional[Any]:
    obs.trace_before_model(callback_context, llm_request)
    _prepare_request(callback_context, llm_request)
    return None


def planner_before_model(callback_context: Any, llm_request: Any) -> Optional[Any]:
    """Planner: standard preparation plus dynamic model routing (escalation on retries)."""
    before_model(callback_context, llm_request)
    routing.route_planner_model(callback_context, llm_request)
    return None


def coordinator_before_model(callback_context: Any, llm_request: Any) -> Optional[Any]:
    obs.trace_before_model(callback_context, llm_request)
    refusal = input_guardrail(callback_context, llm_request)
    if refusal is not None:
        return refusal
    _prepare_request(callback_context, llm_request)
    return None


# Model resilience: retry a failed call once on the balanced tier (see routing.py).
on_model_error = routing.model_fallback_on_error


def after_model(callback_context: Any, llm_response: Any) -> None:
    obs.trace_after_model(callback_context, llm_response)


def before_tool(tool: Any, args: dict, tool_context: Any) -> Optional[dict]:
    obs.trace_before_tool(tool, args, tool_context)
    return tool_guardrail(tool, args, tool_context)


def after_tool(tool: Any, args: dict, tool_context: Any, tool_response: Any) -> None:
    obs.trace_after_tool(tool, args, tool_context, tool_response)
