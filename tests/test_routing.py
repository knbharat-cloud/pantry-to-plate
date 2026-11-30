"""Offline tests for model routing (no google-adk or network needed)."""

import asyncio
import os
from types import SimpleNamespace

from pantry_to_plate import routing
from pantry_to_plate.observability import METRICS
from pantry_to_plate.tools import evaluate_plan, save_meal_plan, save_preferences
from pantry_to_plate.tools.common import PLAN_REJECTIONS_KEY


def _cb_ctx(state, invocation_id="inv-1", agent="planner_agent"):
    return SimpleNamespace(state=state, invocation_id=invocation_id, agent_name=agent)


def test_static_tiers_match_task_difficulty():
    models = routing.tier_models()
    assert routing.model_name_for("concierge") == models[routing.BALANCED]
    for cheap in ("profile_agent", "critic_agent", "grocery_agent", "nutrition_agent",
                  "savings_agent", "compaction_summarizer"):
        assert routing.model_name_for(cheap) == models[routing.FAST], cheap
    assert routing.model_name_for("unknown_agent") == models[routing.BALANCED]


def test_tier_env_overrides_are_read_at_call_time():
    old = os.environ.get("PANTRY_SMART_MODEL")
    os.environ["PANTRY_SMART_MODEL"] = "my-smart-model"
    try:
        assert routing.tier_models()[routing.SMART] == "my-smart-model"
    finally:
        if old is None:
            os.environ.pop("PANTRY_SMART_MODEL", None)
        else:
            os.environ["PANTRY_SMART_MODEL"] = old


def test_planner_defaults_to_balanced(ctx):
    assert routing.choose_planner_tier(ctx.state, "inv-1") == (routing.BALANCED, "default")


def test_planner_escalates_after_critic_rejection_in_same_invocation(ctx):
    ctx.invocation_id = "inv-7"
    save_preferences(ctx, weekly_budget_usd=5)
    save_meal_plan(["r005", "r030"], ctx)  # salmon + shrimp: far over a $5 budget
    assert evaluate_plan(ctx)["is_valid"] is False
    assert ctx.state[PLAN_REJECTIONS_KEY] == {"invocation_id": "inv-7", "count": 1}
    evaluate_plan(ctx)
    assert ctx.state[PLAN_REJECTIONS_KEY]["count"] == 2
    tier, reason = routing.choose_planner_tier(ctx.state, "inv-7")
    assert tier == routing.SMART and "critic_rejected" in reason
    # A rejection from an earlier user turn does not escalate a new invocation.
    assert routing.choose_planner_tier(ctx.state, "inv-8")[0] == routing.BALANCED


def test_highly_constrained_profile_goes_to_smart_tier(ctx):
    save_preferences(ctx, allergies=["peanut", "shellfish"], diet="vegetarian",
                     max_prep_minutes=30)
    assert routing.constraint_count(ctx.state["user:preferences"]) == 4
    assert routing.choose_planner_tier(ctx.state, "inv-1")[0] == routing.SMART


def test_route_planner_model_rewrites_request_model(ctx):
    METRICS.reset()
    request = SimpleNamespace(model="placeholder")
    assert routing.route_planner_model(_cb_ctx(ctx.state), request) is None
    assert request.model == routing.tier_models()[routing.BALANCED]
    assert METRICS.snapshot()["counters"]["model_routing.balanced"] == 1


def test_should_fallback_classifies_errors():
    assert routing.should_fallback(SimpleNamespace(code=404))
    assert routing.should_fallback(RuntimeError("429 RESOURCE_EXHAUSTED"))
    assert routing.should_fallback(RuntimeError("models/x is not found for API version"))
    assert not routing.should_fallback(ValueError("bad function arguments"))


def test_fallback_skips_when_already_on_balanced_model():
    request = SimpleNamespace(model=routing.tier_models()[routing.BALANCED])
    result = asyncio.run(routing.model_fallback_on_error(
        _cb_ctx({}), request, RuntimeError("503 UNAVAILABLE")))
    assert result is None


def test_fallback_skips_non_retryable_errors():
    request = SimpleNamespace(model="gemini-fast")
    result = asyncio.run(routing.model_fallback_on_error(
        _cb_ctx({}), request, ValueError("invalid schema")))
    assert result is None and request.model == "gemini-fast"
