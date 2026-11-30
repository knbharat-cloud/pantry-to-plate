"""Structural tests for the agent graph. Skipped when google-adk is not installed."""

import pytest

pytest.importorskip("google.adk")

from google.adk.agents import LlmAgent, LoopAgent, SequentialAgent  # noqa: E402

from pantry_to_plate import callbacks as cb  # noqa: E402
from pantry_to_plate.agent import root_agent  # noqa: E402


def _tool_names(agent) -> set[str]:
    return {getattr(t, "name", None) or getattr(t, "__name__", None) for t in agent.tools}


def _walk(agent):
    yield agent
    for sub in agent.sub_agents:
        yield from _walk(sub)


def _by_name():
    return {a.name: a for a in _walk(root_agent)}


def test_root_agent_is_concierge_coordinator():
    assert isinstance(root_agent, LlmAgent)
    assert root_agent.name == "concierge"
    tools = _tool_names(root_agent)
    assert {"save_preferences", "get_preferences", "check_pantry", "update_pantry",
            "load_memory"} <= tools
    assert [a.name for a in root_agent.sub_agents] == ["meal_plan_pipeline"]


def test_pipeline_structure():
    pipeline = root_agent.sub_agents[0]
    assert isinstance(pipeline, SequentialAgent)
    assert [a.name for a in pipeline.sub_agents] == [
        "profile_agent",
        "plan_refinement_loop",
        "grocery_agent",
    ]
    loop = pipeline.sub_agents[1]
    assert isinstance(loop, LoopAgent)
    assert loop.max_iterations == 3
    assert [a.name for a in loop.sub_agents] == ["planner_agent", "critic_agent"]


def test_agent_tools_and_output_keys():
    agents = _by_name()
    assert agents["profile_agent"].output_key == "constraints"
    assert agents["critic_agent"].output_key == "critique"
    assert {"search_recipes", "save_meal_plan"} <= _tool_names(agents["planner_agent"])
    assert {"evaluate_plan", "approve_plan"} <= _tool_names(agents["critic_agent"])
    assert {"build_grocery_list", "estimate_cost"} <= _tool_names(agents["grocery_agent"])


def test_every_llm_agent_has_guardrail_and_tracing_callbacks():
    llm_agents = [a for a in _walk(root_agent) if isinstance(a, LlmAgent)]
    assert len(llm_agents) == 5
    for agent in llm_agents:
        assert agent.before_tool_callback is not None, agent.name
        assert agent.after_tool_callback is not None, agent.name
        assert agent.before_model_callback is not None, agent.name
        assert agent.after_model_callback is not None, agent.name


def test_coordinator_uses_input_guardrail_and_memory_callback():
    assert root_agent.before_model_callback is cb.coordinator_before_model
    assert root_agent.after_agent_callback is cb.coordinator_after_agent


def test_agent_names_are_unique():
    names = [a.name for a in _walk(root_agent)]
    assert len(names) == len(set(names))
