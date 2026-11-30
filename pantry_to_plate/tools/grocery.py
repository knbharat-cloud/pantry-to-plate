"""Grocery list and cost estimation tools."""

from collections import defaultdict
from typing import Any

from .common import (
    GROCERY_KEY,
    MEAL_PLAN_KEY,
    ToolContext,
    error,
    get_pantry_from_state,
    ok,
    prices,
    recipe_index,
)


def required_ingredients(plan: dict[str, Any]) -> dict[str, float]:
    """Total quantity of each ingredient needed for a plan, scaled to its servings."""
    totals: dict[str, float] = defaultdict(float)
    index = recipe_index()
    servings = plan["servings"]
    for meal in plan["meals"]:
        recipe = index[meal["recipe_id"]]
        factor = servings / recipe["servings"]
        for ing in recipe["ingredients"]:
            totals[ing["item"]] += ing["qty"] * factor
    return dict(totals)


def shopping_needs(plan: dict[str, Any], pantry: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Pure function: what must be bought (after subtracting pantry) and what it costs."""
    catalog = prices()
    to_buy: dict[str, list[dict[str, Any]]] = defaultdict(list)
    from_pantry = []
    total = 0.0
    for item, qty in sorted(required_ingredients(plan).items()):
        have = pantry.get(item, {}).get("qty", 0)
        need = max(0.0, qty - have)
        info = catalog[item]
        if have:
            from_pantry.append({"item": item, "use_qty": round(min(have, qty), 1), "unit": info["unit"]})
        if need <= 0:
            continue
        cost = round(need * info["price_per_unit"], 2)
        total += cost
        to_buy[info["aisle"]].append(
            {"item": item, "qty": round(need, 1), "unit": info["unit"], "est_cost_usd": cost}
        )
    return {
        "by_aisle": dict(sorted(to_buy.items())),
        "from_pantry": from_pantry,
        "total_cost_usd": round(total, 2),
    }


def estimate_cost(tool_context: ToolContext) -> dict:
    """Estimates the grocery cost of the current meal plan, after using what is in the pantry.

    Returns:
        A dict with status, total_cost_usd and a per-meal cost breakdown (before pantry savings).
    """
    plan = tool_context.state.get(MEAL_PLAN_KEY)
    if not plan:
        return error("There is no meal plan yet. Create one with save_meal_plan first.")
    catalog = prices()
    index = recipe_index()
    per_meal = []
    for meal in plan["meals"]:
        r = index[meal["recipe_id"]]
        factor = plan["servings"] / r["servings"]
        c = sum(i["qty"] * factor * catalog[i["item"]]["price_per_unit"] for i in r["ingredients"])
        per_meal.append({"day": meal["day"], "name": r["name"], "cost_usd": round(c, 2)})
    needs = shopping_needs(plan, get_pantry_from_state(tool_context.state))
    gross = round(sum(m["cost_usd"] for m in per_meal), 2)
    return ok(
        total_cost_usd=needs["total_cost_usd"],
        cost_before_pantry_usd=gross,
        pantry_savings_usd=round(gross - needs["total_cost_usd"], 2),
        per_meal=per_meal,
    )


def build_grocery_list(tool_context: ToolContext) -> dict:
    """Builds the shopping list for the current meal plan: sums ingredients across all meals,
    subtracts what is already in the pantry, and groups the remainder by store aisle.

    Returns:
        A dict with status, by_aisle (aisle -> items with qty, unit, est_cost_usd),
        from_pantry (items covered by the pantry) and total_cost_usd.
    """
    plan = tool_context.state.get(MEAL_PLAN_KEY)
    if not plan:
        return error("There is no meal plan yet. Create one with save_meal_plan first.")
    needs = shopping_needs(plan, get_pantry_from_state(tool_context.state))
    tool_context.state[GROCERY_KEY] = needs
    return ok(**needs)
