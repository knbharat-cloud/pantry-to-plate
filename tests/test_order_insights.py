"""Offline tests for HITL ordering tools and the parallel insights tools."""

from pantry_to_plate.tools import (
    allergy_removal_needs_confirmation,
    approve_plan,
    build_grocery_list,
    evaluate_plan,
    find_cheaper_swaps,
    list_orders,
    nutrition_report,
    place_grocery_order,
    save_meal_plan,
    save_preferences,
)
from pantry_to_plate.tools.common import ORDERS_KEY
from pantry_to_plate.tools.insights import meal_cost
from pantry_to_plate.tools.common import recipe_index


def _approved_plan(ctx, ids=("r004", "r007", "r006")):
    save_preferences(ctx, weekly_budget_usd=60)
    save_meal_plan(list(ids), ctx)
    assert evaluate_plan(ctx)["is_valid"]
    assert approve_plan(ctx)["status"] == "success"
    build_grocery_list(ctx)


def test_order_requires_an_approved_plan(ctx):
    res = place_grocery_order(ctx)
    assert res["status"] == "error" and "approved meal plan" in res["error_message"]
    save_meal_plan(["r004"], ctx)  # draft, not approved
    assert place_grocery_order(ctx)["status"] == "error"


def test_order_is_placed_and_recorded(ctx):
    _approved_plan(ctx)
    res = place_grocery_order(ctx, delivery_day="sunday")
    assert res["status"] == "success"
    order = res["order"]
    assert order["delivery_day"] == "Sunday" and order["order_id"].startswith("ord-")
    assert order["total_cost_usd"] == ctx.state["grocery_list"]["total_cost_usd"]
    assert list_orders(ctx)["orders"] == [order]
    assert ctx.state[ORDERS_KEY][-1]["status"] == "placed"


def test_order_rejects_bad_delivery_day(ctx):
    _approved_plan(ctx)
    assert place_grocery_order(ctx, delivery_day="someday")["status"] == "error"


def test_allergy_removal_policy_requires_confirmation(ctx):
    save_preferences(ctx, allergies=["peanuts", "shellfish"])
    assert allergy_removal_needs_confirmation(allergies=["shellfish"], tool_context=ctx)
    assert not allergy_removal_needs_confirmation(allergies=["peanut", "shellfish", "egg"],
                                                  tool_context=ctx)
    assert not allergy_removal_needs_confirmation(allergies=None, tool_context=ctx)
    assert not allergy_removal_needs_confirmation(allergies=["egg"], tool_context=None)


def test_nutrition_report_summarises_plan(ctx):
    save_preferences(ctx, calorie_target_per_meal=500)
    save_meal_plan(["r001", "r003", "r007"], ctx)
    report = nutrition_report(ctx)
    assert report["status"] == "success"
    assert len(report["per_meal"]) == 3
    index = recipe_index()
    expected = round(sum(index[r]["calories_per_serving"] for r in ("r001", "r003", "r007")) / 3)
    assert report["avg_calories_per_serving"] == expected
    assert any("target" in note for note in report["notes"])


def test_nutrition_report_needs_a_plan(ctx):
    assert nutrition_report(ctx)["status"] == "error"


def test_cheaper_swaps_respect_constraints_and_save_money(ctx):
    save_preferences(ctx, allergies=["peanut"], diet="vegetarian")
    save_meal_plan(["r010", "r014", "r003"], ctx)  # risotto, primavera, chickpea curry
    res = find_cheaper_swaps(ctx, max_swaps=3, min_savings_usd=0.5)
    assert res["status"] == "success"
    index = recipe_index()
    planned = {"r010", "r014", "r003"}
    for swap in res["swaps"]:
        recipe = index[swap["swap_id"]]
        assert swap["swap_id"] not in planned
        assert "peanut" not in recipe["allergens"]
        assert "vegetarian" in recipe["diet_tags"] or "vegan" in recipe["diet_tags"]
        assert swap["savings_usd"] >= 0.5
        assert swap["swap_cost_usd"] == meal_cost(recipe, 2)
    assert res["potential_savings_usd"] == round(sum(s["savings_usd"] for s in res["swaps"]), 2)


def test_cheaper_swaps_suggest_cheap_staples_for_expensive_meals(ctx):
    save_meal_plan(["r005", "r030"], ctx)  # salmon, shrimp
    swaps = find_cheaper_swaps(ctx)["swaps"]
    assert swaps and swaps[0]["current"] == "Lemon Herb Salmon & Potatoes"
    assert len({s["swap_id"] for s in swaps}) == len(swaps)  # no duplicate suggestions
