"""Structural tests for the agent graph and App. Skipped when google-adk is not installed."""

import pytest

pytest.importorskip("google.adk")

from google.adk.agents import LlmAgent, LoopAgent, ParallelAgent, SequentialAgent  # noqa: E402
from google.adk.apps import App  # noqa: E402
from google.adk.tools import FunctionTool  # noqa: E402

from pantry_to_plate import callbacks as cb  # noqa: E402
from pantry_to_plate import routing  # noqa: E402
from pantry_to_plate.agent import app, root_agent  # noqa: E402


def _tool_names(agent) -> set[str]:
    return {getattr(t, "name", None) or getattr(t, "__name__", None) for t in agent.tools}


def _tool(agent, name):
    return next(t for t in agent.tools if getattr(t, "name", None) == name)


def _walk(agent):
    yield agent
    for sub in agent.sub_agents:
        yield from _walk(sub)


def _by_name():
    return {a.name: a for a in _walk(root_agent)}


def test_app_wraps_root_agent_with_context_management():
    assert isinstance(app, App)
    assert app.name == "pantry_to_plate"
    assert app.root_agent is root_agent
    compaction = app.events_compaction_config
    assert compaction is not None and compaction.summarizer is not None
    assert compaction.compaction_interval >= 1 and compaction.overlap_size == 1
    assert compaction.token_threshold and compaction.event_retention_size
    assert app.context_cache_config is not None
    assert app.context_cache_config.min_tokens >= 1024


def test_root_agent_is_concierge_coordinator():
    assert isinstance(root_agent, LlmAgent)
    assert root_agent.name == "concierge"
    tools = _tool_names(root_agent)
    assert {"save_preferences", "get_preferences", "check_pantry", "update_pantry",
            "place_grocery_order", "list_orders", "load_memory", "preload_memory"} <= tools
    assert [a.name for a in root_agent.sub_agents] == ["meal_plan_pipeline"]


def test_human_in_the_loop_tools():
    order = _tool(root_agent, "place_grocery_order")
    assert isinstance(order, FunctionTool)
    assert order._require_confirmation is True  # always ask before spending money
    prefs = _tool(root_agent, "save_preferences")
    assert isinstance(prefs, FunctionTool)
    assert callable(prefs._require_confirmation)  # dynamic: removing an allergy needs approval


def test_pipeline_structure():
    pipeline = root_agent.sub_agents[0]
    assert isinstance(pipeline, SequentialAgent)
    assert [a.name for a in pipeline.sub_agents] == [
        "profile_agent",
        "plan_refinement_loop",
        "plan_insights",
        "grocery_agent",
    ]
    loop = pipeline.sub_agents[1]
    assert isinstance(loop, LoopAgent)
    assert loop.max_iterations == 3
    assert [a.name for a in loop.sub_agents] == ["planner_agent", "critic_agent"]
    insights = pipeline.sub_agents[2]
    assert isinstance(insights, ParallelAgent)
    assert [a.name for a in insights.sub_agents] == ["nutrition_agent", "savings_agent"]


def test_agent_tools_and_output_keys():
    agents = _by_name()
    assert agents["profile_agent"].output_key == "constraints"
    assert agents["critic_agent"].output_key == "critique"
    assert agents["nutrition_agent"].output_key == "nutrition_notes"
    assert agents["savings_agent"].output_key == "savings_tips"
    assert {"search_recipes", "save_meal_plan"} <= _tool_names(agents["planner_agent"])
    assert {"evaluate_plan", "approve_plan"} <= _tool_names(agents["critic_agent"])
    assert {"build_grocery_list", "estimate_cost"} <= _tool_names(agents["grocery_agent"])
    assert {"nutrition_report"} <= _tool_names(agents["nutrition_agent"])
    assert {"find_cheaper_swaps"} <= _tool_names(agents["savings_agent"])


def test_model_routing_tiers():
    agents = _by_name()
    models = routing.tier_models()
    for name, agent in agents.items():
        if isinstance(agent, LlmAgent):
            assert agent.model.model == routing.model_name_for(name), name
            assert agent.model.retry_options is not None, name
    assert agents["concierge"].model.model == models[routing.BALANCED]
    assert agents["grocery_agent"].model.model == models[routing.FAST]
    assert agents["planner_agent"].before_model_callback is cb.planner_before_model


def test_every_llm_agent_has_guardrail_tracing_and_fallback_callbacks():
    llm_agents = [a for a in _walk(root_agent) if isinstance(a, LlmAgent)]
    assert len(llm_agents) == 7
    for agent in llm_agents:
        assert agent.before_tool_callback is not None, agent.name
        assert agent.after_tool_callback is not None, agent.name
        assert agent.before_model_callback is not None, agent.name
        assert agent.after_model_callback is not None, agent.name
        assert agent.on_model_error_callback is cb.on_model_error, agent.name


def test_coordinator_uses_input_guardrail_and_memory_callback():
    assert root_agent.before_model_callback is cb.coordinator_before_model
    assert root_agent.after_agent_callback is cb.coordinator_after_agent


def test_agent_names_are_unique():
    names = [a.name for a in _walk(root_agent)]
    assert len(names) == len(set(names))
