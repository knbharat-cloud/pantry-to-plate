"""Deterministic plan insights, computed in parallel by the nutrition and savings agents."""

from typing import Any

from .common import (
    MEAL_PLAN_KEY,
    ToolContext,
    error,
    get_preferences_from_state,
    norm_allergens,
    norm_list,
    ok,
    prices,
    recipe_index,
    recipes,
)

HIGH_PROTEIN_G = 30
LOW_PROTEIN_AVG_G = 20


def meal_cost(recipe: dict[str, Any], servings: int) -> float:
    """Cost of cooking a recipe for ``servings`` people at catalog prices (ignores pantry)."""
    catalog = prices()
    factor = servings / recipe["servings"]
    return round(sum(i["qty"] * factor * catalog[i["item"]]["price_per_unit"]
                     for i in recipe["ingredients"]), 2)


def _produce_items(recipe: dict[str, Any]) -> int:
    catalog = prices()
    return sum(1 for i in recipe["ingredients"] if catalog[i["item"]]["aisle"] == "produce")


def nutrition_report(tool_context: ToolContext) -> dict:
    """Summarises the nutrition of the current meal plan: calories and protein per serving,
    produce-rich meals, cuisine variety and total prep time, with notes vs the user's targets.

    Returns:
        A dict with status, per_meal details, averages and notes.
    """
    plan = tool_context.state.get(MEAL_PLAN_KEY)
    if not plan:
        return error("There is no meal plan yet.")
    index = recipe_index()
    prefs = get_preferences_from_state(tool_context.state)
    meals = [index[m["recipe_id"]] for m in plan["meals"]]
    per_meal = [
        {
            "day": m["day"],
            "name": r["name"],
            "calories": r["calories_per_serving"],
            "protein_g": r["protein_g_per_serving"],
            "produce_items": _produce_items(r),
            "prep_minutes": r["prep_minutes"],
        }
        for m, r in zip(plan["meals"], meals, strict=True)
    ]
    avg_kcal = round(sum(r["calories_per_serving"] for r in meals) / len(meals))
    avg_protein = round(sum(r["protein_g_per_serving"] for r in meals) / len(meals), 1)
    notes = []
    if avg_protein < LOW_PROTEIN_AVG_G:
        notes.append(f"Average protein is low ({avg_protein} g/serving); consider tofu, eggs or "
                     "legume-heavy swaps.")
    target = prefs.get("calorie_target_per_meal")
    if target:
        notes.append(f"Average {avg_kcal} kcal/serving vs target ~{target} kcal.")
    cuisines = sorted({r["cuisine"] for r in meals})
    if len(cuisines) == 1 and len(meals) > 2:
        notes.append(f"All meals are {cuisines[0]}; variety could be improved.")
    return ok(
        per_meal=per_meal,
        avg_calories_per_serving=avg_kcal,
        avg_protein_g_per_serving=avg_protein,
        high_protein_meals=sum(1 for r in meals if r["protein_g_per_serving"] >= HIGH_PROTEIN_G),
        produce_rich_meals=sum(1 for r in meals if _produce_items(r) >= 2),
        cuisines=cuisines,
        total_prep_minutes=sum(r["prep_minutes"] for r in meals),
        notes=notes,
    )


def _allowed(recipe: dict[str, Any], prefs: dict[str, Any]) -> bool:
    if set(norm_allergens(prefs.get("allergies"))) & set(recipe["allergens"]):
        return False
    diet = prefs.get("diet")
    if diet and diet not in recipe["diet_tags"] and not (
            diet == "vegetarian" and "vegan" in recipe["diet_tags"]):
        return False
    items = [i["item"] for i in recipe["ingredients"]]
    disliked = norm_list(prefs.get("disliked_ingredients"))
    if any(d in item for d in disliked for item in items):
        return False
    max_prep = prefs.get("max_prep_minutes")
    return not (max_prep and recipe["prep_minutes"] > max_prep)


def find_cheaper_swaps(tool_context: ToolContext, max_swaps: int = 3,
                       min_savings_usd: float = 1.0) -> dict:
    """Finds cheaper catalog recipes that could replace the most expensive meals in the plan,
    while still respecting the user's allergies, diet, dislikes and prep-time limit.

    Args:
        max_swaps: Maximum number of swap suggestions (1-7).
        min_savings_usd: Only suggest swaps that save at least this much for the plan's servings.

    Returns:
        A dict with status, swaps (day, current, swap_id, swap_name, savings_usd) and
        potential_savings_usd.
    """
    plan = tool_context.state.get(MEAL_PLAN_KEY)
    if not plan:
        return error("There is no meal plan yet.")
    max_swaps = max(1, min(int(max_swaps), 7))
    index = recipe_index()
    prefs = get_preferences_from_state(tool_context.state)
    servings = plan["servings"]
    planned_ids = {m["recipe_id"] for m in plan["meals"]}
    used: set[str] = set()
    ranked = sorted(plan["meals"], key=lambda m: -meal_cost(index[m["recipe_id"]], servings))
    swaps = []
    for meal in ranked:
        current = index[meal["recipe_id"]]
        current_cost = meal_cost(current, servings)
        candidates = [
            r for r in recipes()
            if r["meal_type"] == current["meal_type"] and r["id"] not in planned_ids
            and r["id"] not in used and _allowed(r, prefs)
        ]
        if not candidates:
            continue
        best = min(candidates, key=lambda r: meal_cost(r, servings))
        savings = round(current_cost - meal_cost(best, servings), 2)
        if savings >= min_savings_usd:
            used.add(best["id"])
            swaps.append({
                "day": meal["day"],
                "current": current["name"],
                "current_cost_usd": current_cost,
                "swap_id": best["id"],
                "swap_name": best["name"],
                "swap_cost_usd": meal_cost(best, servings),
                "savings_usd": savings,
            })
        if len(swaps) >= max_swaps:
            break
    return ok(swaps=swaps, potential_savings_usd=round(sum(s["savings_usd"] for s in swaps), 2))
