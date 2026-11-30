"""Pantry-to-Plate agent graph, packaged as an ADK ``App``.

    concierge (LlmAgent, balanced tier) .................... coordinator + HITL tools
      ├── tools: save/get_preferences*, check/update_pantry, search_recipes, get_recipe,
      │          place_grocery_order (always needs approval), list_orders,
      │          preload_memory + load_memory (long-term memory)
      │          (* removing a saved allergy needs approval)
      └── meal_plan_pipeline (SequentialAgent)
            ├── profile_agent (fast) ................... -> state["constraints"]
            ├── plan_refinement_loop (LoopAgent, max 3)
            │     ├── planner_agent (balanced -> smart on retry) -> state["meal_plan"]
            │     └── critic_agent (fast) .............. evaluate_plan; approve_plan = exit loop
            ├── plan_insights (ParallelAgent)
            │     ├── nutrition_agent (fast) ........... -> state["nutrition_notes"]
            │     └── savings_agent (fast) ............. -> state["savings_tips"]
            └── grocery_agent (fast) ................... final Markdown answer

App-level features: events compaction + Gemini context caching (context.py). Callbacks on every
agent: structured tracing, guardrails, sliding window, PII scrubbing, model fallback.
"""

from google.adk.agents import LlmAgent, LoopAgent, ParallelAgent, SequentialAgent
from google.adk.apps import App
from google.adk.tools import FunctionTool, load_memory, preload_memory
from google.genai import types

from . import callbacks as cb
from . import prompts
from .context import build_context_cache_config, build_events_compaction_config
from .observability import configure_logging
from .routing import build_model
from .tools import (
    allergy_removal_needs_confirmation,
    approve_plan,
    build_grocery_list,
    check_pantry,
    estimate_cost,
    evaluate_plan,
    find_cheaper_swaps,
    get_preferences,
    get_recipe,
    list_orders,
    nutrition_report,
    place_grocery_order,
    save_meal_plan,
    save_preferences,
    search_recipes,
    update_pantry,
)

configure_logging()

APP_NAME = "pantry_to_plate"

_TRACED = dict(
    before_agent_callback=cb.before_agent,
    after_agent_callback=cb.after_agent,
    before_model_callback=cb.before_model,
    after_model_callback=cb.after_model,
    on_model_error_callback=cb.on_model_error,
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
    model=build_model("profile_agent"),
    description="Turns saved preferences, pantry contents and the request into a constraints brief.",
    instruction=prompts.PROFILE,
    tools=[get_preferences, check_pantry],
    output_key="constraints",
    generate_content_config=_config(0.1),
    **_TRACED,
)

planner_agent = LlmAgent(
    name="planner_agent",
    model=build_model("planner_agent"),
    description="Selects catalog recipes that satisfy the constraints and saves a draft plan.",
    instruction=prompts.PLANNER,
    tools=[search_recipes, get_recipe, save_meal_plan],
    output_key="planner_notes",
    generate_content_config=_config(0.7),
    **{**_TRACED, "before_model_callback": cb.planner_before_model},
)

critic_agent = LlmAgent(
    name="critic_agent",
    model=build_model("critic_agent"),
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

nutrition_agent = LlmAgent(
    name="nutrition_agent",
    model=build_model("nutrition_agent"),
    description="Summarises the approved plan's nutrition.",
    instruction=prompts.NUTRITION,
    tools=[nutrition_report],
    output_key="nutrition_notes",
    generate_content_config=_config(0.2),
    **_TRACED,
)

savings_agent = LlmAgent(
    name="savings_agent",
    model=build_model("savings_agent"),
    description="Suggests cheaper recipe swaps that respect the user's constraints.",
    instruction=prompts.SAVINGS,
    tools=[find_cheaper_swaps],
    output_key="savings_tips",
    generate_content_config=_config(0.2),
    **_TRACED,
)

plan_insights = ParallelAgent(
    name="plan_insights",
    description="Runs the nutrition and savings analysts concurrently on the approved plan.",
    sub_agents=[nutrition_agent, savings_agent],
    before_agent_callback=cb.before_agent,
    after_agent_callback=cb.after_agent,
)

grocery_agent = LlmAgent(
    name="grocery_agent",
    model=build_model("grocery_agent"),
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
        "validates meals in a loop, adds nutrition and savings insights in parallel, then builds "
        "the shopping list. Use for any request to plan meals or make a grocery list."
    ),
    sub_agents=[profile_agent, plan_refinement_loop, plan_insights, grocery_agent],
    before_agent_callback=cb.before_agent,
    after_agent_callback=cb.after_agent,
)

root_agent = LlmAgent(
    name="concierge",
    model=build_model("concierge"),
    description="Pantry-to-Plate meal-planning concierge.",
    instruction=prompts.COORDINATOR,
    tools=[
        # Human-in-the-loop: removing a saved allergy must be approved by the user.
        FunctionTool(save_preferences, require_confirmation=allergy_removal_needs_confirmation),
        get_preferences,
        check_pantry,
        update_pantry,
        search_recipes,
        get_recipe,
        # Human-in-the-loop: placing an order always requires explicit approval.
        FunctionTool(place_grocery_order, require_confirmation=True),
        list_orders,
        preload_memory,  # proactively recalls relevant past conversations each turn
        load_memory,  # explicit memory search on demand
    ],
    sub_agents=[meal_plan_pipeline],
    generate_content_config=_config(0.4),
    before_agent_callback=cb.before_agent,
    after_agent_callback=cb.coordinator_after_agent,
    before_model_callback=cb.coordinator_before_model,
    after_model_callback=cb.after_model,
    on_model_error_callback=cb.on_model_error,
    before_tool_callback=cb.before_tool,
    after_tool_callback=cb.after_tool,
)

app = App(
    name=APP_NAME,
    root_agent=root_agent,
    events_compaction_config=build_events_compaction_config(),
    context_cache_config=build_context_cache_config(),
)
