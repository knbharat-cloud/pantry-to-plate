"""Offline unit tests for save_meal_plan / evaluate_plan / approve_plan (planner-critic loop)."""

from pantry_to_plate.tools import (
    approve_plan,
    build_grocery_list,
    evaluate_plan,
    save_meal_plan,
    save_preferences,
)
from pantry_to_plate.tools.common import (
    MAX_PAST_MEALS,
    MEAL_PLAN_KEY,
    PAST_MEALS_KEY,
    PLAN_EVAL_KEY,
)

VALID_VEGAN_PLAN = ["r003", "r004", "r007", "r012", "r027"]


def _generous_budget(ctx, **prefs):
    save_preferences(ctx, weekly_budget_usd=1000, **prefs)


# --- save_meal_plan ---------------------------------------------------------------------------


def test_save_meal_plan_assigns_days_and_defaults_servings(ctx):
    save_preferences(ctx, household_size=4)
    res = save_meal_plan(["R003", "r004"], ctx)
    assert res["status"] == "success"
    plan = ctx.state[MEAL_PLAN_KEY]
    assert plan["servings"] == 4
    assert [m["day"] for m in plan["meals"]] == ["Monday", "Tuesday"]
    assert plan["meals"][0] == {
        "day": "Monday",
        "recipe_id": "r003",
        "name": "Chickpea Coconut Curry",
    }


def test_save_meal_plan_explicit_servings(ctx):
    assert save_meal_plan(["r003"], ctx, servings=6)["plan"]["servings"] == 6
    assert save_meal_plan(["r003"], ctx, servings=13)["status"] == "error"


def test_save_meal_plan_rejects_unknown_ids(ctx):
    res = save_meal_plan(["r003", "r999"], ctx)
    assert res["status"] == "error"
    assert "r999" in res["error_message"]
    assert MEAL_PLAN_KEY not in ctx.state


def test_save_meal_plan_rejects_empty_and_more_than_seven(ctx):
    assert save_meal_plan([], ctx)["status"] == "error"
    eight = [f"r{n:03d}" for n in range(1, 9)]
    assert save_meal_plan(eight, ctx)["status"] == "error"
    assert save_meal_plan(eight[:7], ctx)["status"] == "success"


def test_save_meal_plan_invalidates_previous_evaluation(ctx):
    _generous_budget(ctx)
    save_meal_plan(["r003"], ctx)
    evaluate_plan(ctx)
    assert ctx.state[PLAN_EVAL_KEY] is not None
    save_meal_plan(["r004"], ctx)
    assert ctx.state[PLAN_EVAL_KEY] is None


# --- evaluate_plan ----------------------------------------------------------------------------


def test_evaluate_plan_requires_plan(ctx):
    assert evaluate_plan(ctx)["status"] == "error"


def test_evaluate_valid_plan(ctx):
    _generous_budget(ctx, allergies=["peanut"], diet="vegan")
    save_meal_plan(VALID_VEGAN_PLAN, ctx)
    res = evaluate_plan(ctx)
    assert res["status"] == "success"
    assert res["is_valid"] is True
    assert res["blocking_issues"] == []
    assert res["metrics"]["meals"] == 5
    assert res["metrics"]["budget_usd"] == 1000
    assert ctx.state[PLAN_EVAL_KEY]["is_valid"] is True


def test_evaluate_blocks_allergens(ctx):
    _generous_budget(ctx, allergies=["peanut"])
    save_meal_plan(["r003", "r013"], ctx)
    res = evaluate_plan(ctx)
    assert res["is_valid"] is False
    assert any("Peanut Noodle Salad" in i and "peanut" in i for i in res["blocking_issues"])


def test_evaluate_blocks_diet_violations(ctx):
    _generous_budget(ctx, diet="vegetarian")
    save_meal_plan(["r003", "r010", "r001"], ctx)  # vegan ok, vegetarian ok, chicken not
    res = evaluate_plan(ctx)
    assert res["is_valid"] is False
    assert len(res["blocking_issues"]) == 1
    assert "Garlic Butter Chicken" in res["blocking_issues"][0]


def test_evaluate_blocks_disliked_ingredients(ctx):
    _generous_budget(ctx, disliked_ingredients=["mushrooms"])
    save_meal_plan(["r010"], ctx)
    res = evaluate_plan(ctx)
    assert res["is_valid"] is False
    assert any("mushrooms" in i for i in res["blocking_issues"])


def test_evaluate_blocks_duplicates(ctx):
    _generous_budget(ctx)
    save_meal_plan(["r003", "r004", "r003"], ctx)
    res = evaluate_plan(ctx)
    assert res["is_valid"] is False
    assert any("Duplicate" in i for i in res["blocking_issues"])


def test_evaluate_blocks_over_budget(ctx):
    save_meal_plan(["r005", "r008", "r009", "r020"], ctx, servings=4)
    cost = build_grocery_list(ctx)["total_cost_usd"]
    save_preferences(ctx, weekly_budget_usd=round(cost / 2, 2))
    res = evaluate_plan(ctx)
    assert res["is_valid"] is False
    assert any("exceeds the budget" in i for i in res["blocking_issues"])
    assert res["metrics"]["estimated_cost_usd"] == cost

    save_preferences(ctx, weekly_budget_usd=cost + 1)
    assert evaluate_plan(ctx)["is_valid"] is True


def test_evaluate_warnings_do_not_block(ctx):
    _generous_budget(ctx, max_prep_minutes=20, calorie_target_per_meal=300)
    ctx.state[PAST_MEALS_KEY] = ["Black Bean Tacos"]
    save_meal_plan(["r004", "r012"], ctx)  # tacos: 480 kcal, 20 min; chili: 40 min
    res = evaluate_plan(ctx)
    assert res["is_valid"] is True
    text = " ".join(res["warnings"])
    assert "planned recently" in text
    assert "40 min" in text
    assert "kcal" in text


# --- approve_plan -----------------------------------------------------------------------------


def test_approve_requires_plan(ctx):
    res = approve_plan(ctx)
    assert res["status"] == "error"
    assert ctx.actions.escalate is False


def test_approve_refuses_without_evaluation(ctx):
    save_meal_plan(VALID_VEGAN_PLAN, ctx)
    res = approve_plan(ctx)
    assert res["status"] == "error"
    assert "evaluate_plan" in res["error_message"]
    assert ctx.actions.escalate is False


def test_approve_refuses_invalid_plan(ctx):
    _generous_budget(ctx, allergies=["peanut"])
    save_meal_plan(["r013"], ctx)
    evaluate_plan(ctx)
    res = approve_plan(ctx)
    assert res["status"] == "error"
    assert res["blocking_issues"]
    assert ctx.actions.escalate is False
    assert PAST_MEALS_KEY not in ctx.state


def test_approve_escalates_and_records_past_meals(ctx):
    _generous_budget(ctx)
    save_meal_plan(VALID_VEGAN_PLAN, ctx)
    evaluate_plan(ctx)
    res = approve_plan(ctx)
    assert res["status"] == "success"
    assert res["plan"]["approved"] is True
    assert ctx.state[MEAL_PLAN_KEY]["approved"] is True
    assert ctx.actions.escalate is True
    assert ctx.state[PAST_MEALS_KEY] == [m["name"] for m in res["plan"]["meals"]]


def test_approve_caps_past_meals(ctx):
    _generous_budget(ctx)
    old = [f"Old Meal {n}" for n in range(MAX_PAST_MEALS)]
    ctx.state[PAST_MEALS_KEY] = list(old)
    save_meal_plan(VALID_VEGAN_PLAN, ctx)
    evaluate_plan(ctx)
    approve_plan(ctx)
    past = ctx.state[PAST_MEALS_KEY]
    assert MAX_PAST_MEALS == 21
    assert len(past) == MAX_PAST_MEALS
    assert past[-5:] == [ctx.state[MEAL_PLAN_KEY]["meals"][i]["name"] for i in range(5)]
    assert past[0] == "Old Meal 5"  # the five oldest were dropped


def test_approved_meals_are_flagged_in_next_evaluation(ctx):
    _generous_budget(ctx)
    save_meal_plan(["r003"], ctx)
    evaluate_plan(ctx)
    approve_plan(ctx)
    save_meal_plan(["r003", "r004"], ctx)
    res = evaluate_plan(ctx)
    assert res["is_valid"] is True
    assert any("Chickpea Coconut Curry" in w and "recently" in w for w in res["warnings"])
