"""Offline tests for the eval harness: scenario file validity and scoring logic (no Gemini)."""

from pantry_to_plate.tools.common import prices, recipe_index
from tests.eval import run_eval

KNOWN_TOOLS = {
    "save_preferences", "get_preferences", "check_pantry", "update_pantry", "search_recipes",
    "get_recipe", "save_meal_plan", "evaluate_plan", "approve_plan", "build_grocery_list",
    "estimate_cost", "load_memory", "preload_memory", "place_grocery_order", "list_orders",
    "nutrition_report", "find_cheaper_swaps", "adk_request_confirmation",
}


def test_scenarios_are_well_formed():
    scenarios = run_eval.load_scenarios()
    assert 4 <= len(scenarios) <= 10
    ids = [s["id"] for s in scenarios]
    assert len(ids) == len(set(ids))
    names = {r["name"] for r in recipe_index().values()}
    for s in scenarios:
        assert s["turns"] and all(isinstance(t, str) and t for t in s["turns"])
        assert set(s["expected_tools"]) <= KNOWN_TOOLS, s["id"]
        assert set(s["forbidden_tools"]) <= KNOWN_TOOLS, s["id"]
        assert not set(s["expected_tools"]) & set(s["forbidden_tools"]), s["id"]
        for text in s["must_not_contain"]:
            if text[0].isupper() and "*" not in text:
                assert any(text in n for n in names), f"{s['id']}: {text!r} not in catalog"


def _plan_state(ids, **extra):
    index = recipe_index()
    meals = [{"day": "Monday", "recipe_id": i, "name": index[i]["name"]} for i in ids]
    return {"meal_plan": {"servings": 2, "meals": meals}, **extra}


def test_score_passes_when_all_checks_hold():
    scenario = {
        "id": "s", "expected_tools": ["search_recipes", "save_meal_plan"],
        "forbidden_tools": ["update_pantry"], "must_contain": ["Grocery"],
        "must_not_contain": ["Peanut Noodle Salad"],
        "state_checks": [
            {"path": "user:preferences.allergies", "contains": "peanut"},
            {"path": "meal_plan.meals", "len": 2},
            {"meals_without_allergen": "peanut"},
            {"meals_with_diet_tag": "vegan"},
        ],
    }
    state = _plan_state(["r003", "r004"], **{"user:preferences": {"allergies": ["peanut"]}})
    res = run_eval.score(scenario, ["search_recipes", "save_meal_plan"], "## grocery list", state)
    assert res["passed"], res["failures"]
    assert res["tool_recall"] == 1.0


def test_score_reports_each_failure_kind():
    scenario = {
        "id": "s", "expected_tools": ["search_recipes", "save_meal_plan"],
        "forbidden_tools": ["update_pantry"], "must_contain": ["meal-planning"],
        "must_not_contain": ["Peanut Noodle Salad"],
        "state_checks": [{"meals_without_allergen": "peanut"}, {"meals_with_diet_tag": "vegan"},
                         {"path": "user:preferences.household_size", "equals": 3}],
    }
    state = _plan_state(["r013", "r001"])
    res = run_eval.score(scenario, ["search_recipes", "update_pantry"],
                         "Try the peanut noodle salad", state)
    assert not res["passed"]
    joined = " | ".join(res["failures"])
    assert "tool recall 0.50" in joined
    assert "forbidden tools" in joined
    assert "missing text" in joined
    assert "forbidden text" in joined
    assert joined.count("state:") == 3


def test_min_tool_recall_allows_partial_trajectories():
    scenario = {"id": "s", "expected_tools": ["a", "b", "c", "d", "e"], "min_tool_recall": 0.8}
    assert run_eval.score(scenario, ["a", "b", "c", "d"], "", {})["passed"]
    assert not run_eval.score(scenario, ["a", "b", "c"], "", {})["passed"]


def test_main_skips_without_credentials():
    original = run_eval.has_credentials
    run_eval.has_credentials = lambda: False
    try:
        assert run_eval.main([]) == 0
    finally:
        run_eval.has_credentials = original


def test_budget_scenarios_are_feasible_with_catalog(empty_pantry_ctx):
    """Sanity check: the cheapest qualifying plans fit the scenario budgets (no pantry help)."""
    from pantry_to_plate.tools import build_grocery_list, save_meal_plan

    index, catalog = recipe_index(), prices()

    def cost(rid):
        r = index[rid]
        return sum(i["qty"] * catalog[i["item"]]["price_per_unit"] for i in r["ingredients"])

    dinners = [r for r in index.values() if r["meal_type"] == "dinner"]
    peanut_free = sorted((r["id"] for r in dinners if "peanut" not in r["allergens"]), key=cost)
    vegan = sorted((r["id"] for r in dinners if "vegan" in r["diet_tags"]), key=cost)
    save_meal_plan(peanut_free[:5], empty_pantry_ctx, servings=2)
    assert build_grocery_list(empty_pantry_ctx)["total_cost_usd"] <= 60
    save_meal_plan(vegan[:3], empty_pantry_ctx, servings=2)
    assert build_grocery_list(empty_pantry_ctx)["total_cost_usd"] <= 50
