"""Pantry-to-Plate agent graph.

    concierge (LlmAgent, coordinator)
      ├── tools: save/get_preferences, check/update_pantry, search_recipes, get_recipe, load_memory
      └── meal_plan_pipeline (SequentialAgent)
            ├── profile_agent            -> state["constraints"]
            ├── plan_refinement_loop (LoopAgent, max 3)
            │     ├── planner_agent      -> state["meal_plan"]   (search, save_meal_plan)
            │     └── critic_agent       -> state["critique"]    (evaluate_plan, approve_plan=exit)
            └── grocery_agent            -> final Markdown answer (build_grocery_list, estimate_cost)
"""

import os

from google.adk.agents import LlmAgent, LoopAgent, SequentialAgent
from google.adk.tools import load_memory
from google.genai import types

from . import callbacks as cb
from . import prompts
from .observability import configure_logging
from .tools import (
    approve_plan,
    build_grocery_list,
    check_pantry,
    estimate_cost,
    evaluate_plan,
    get_preferences,
    get_recipe,
    save_meal_plan,
    save_preferences,
    search_recipes,
    update_pantry,
)

configure_logging()

MODEL = os.getenv("PANTRY_MODEL", "gemini-2.5-flash")

_TRACED = dict(
    before_agent_callback=cb.before_agent,
    after_agent_callback=cb.after_agent,
    before_model_callback=cb.before_model,
    after_model_callback=cb.after_model,
    before_tool_callback=cb.before_tool,
    after_tool_callback=cb.after_tool,
    # Pipeline workers follow the deterministic workflow; they must not hand control elsewhere.
    disallow_transfer_to_parent=True,
    disallow_transfer_to_peers=True,
)


def _config(temperature: float) -> types.GenerateContentConfig:
    return types.GenerateContentConfig(temperature=temperature)


profile_agent = LlmAgent(
    name="profile_agent",
    model=MODEL,
    description="Turns saved preferences, pantry contents and the request into a constraints brief.",
    instruction=prompts.PROFILE,
    tools=[get_preferences, check_pantry],
    output_key="constraints",
    generate_content_config=_config(0.1),
    **_TRACED,
)

planner_agent = LlmAgent(
    name="planner_agent",
    model=MODEL,
    description="Selects catalog recipes that satisfy the constraints and saves a draft plan.",
    instruction=prompts.PLANNER,
    tools=[search_recipes, get_recipe, save_meal_plan],
    output_key="planner_notes",
    generate_content_config=_config(0.7),
    **_TRACED,
)

critic_agent = LlmAgent(
    name="critic_agent",
    model=MODEL,
    description="Validates the draft plan with tools and either approves it or requests fixes.",
    instruction=prompts.CRITIC,
    tools=[evaluate_plan, approve_plan],
    output_key="critique",
    generate_content_config=_config(0.0),
    **_TRACED,
)

plan_refinement_loop = LoopAgent(
    name="plan_refinement_loop",
    description="Planner/critic loop that iterates until the plan is approved (max 3 rounds).",
    sub_agents=[planner_agent, critic_agent],
    max_iterations=3,
    before_agent_callback=cb.before_agent,
    after_agent_callback=cb.after_agent,
)

grocery_agent = LlmAgent(
    name="grocery_agent",
    model=MODEL,
    description="Builds the aisle-grouped grocery list and cost summary and presents the plan.",
    instruction=prompts.GROCERY,
    tools=[build_grocery_list, estimate_cost],
    output_key="final_summary",
    generate_content_config=_config(0.3),
    **_TRACED,
)

meal_plan_pipeline = SequentialAgent(
    name="meal_plan_pipeline",
    description=(
        "Creates a complete meal plan and grocery list: analyses constraints, plans and "
        "validates meals in a loop, then builds the shopping list. Use for any request to plan "
        "meals or make a grocery list."
    ),
    sub_agents=[profile_agent, plan_refinement_loop, grocery_agent],
    before_agent_callback=cb.before_agent,
    after_agent_callback=cb.after_agent,
)

root_agent = LlmAgent(
    name="concierge",
    model=MODEL,
    description="Pantry-to-Plate meal-planning concierge.",
    instruction=prompts.COORDINATOR,
    tools=[
        save_preferences,
        get_preferences,
        check_pantry,
        update_pantry,
        search_recipes,
        get_recipe,
        load_memory,
    ],
    sub_agents=[meal_plan_pipeline],
    generate_content_config=_config(0.4),
    before_agent_callback=cb.before_agent,
    after_agent_callback=cb.coordinator_after_agent,
    before_model_callback=cb.coordinator_before_model,
    after_model_callback=cb.after_model,
    before_tool_callback=cb.before_tool,
    after_tool_callback=cb.after_tool,
)
