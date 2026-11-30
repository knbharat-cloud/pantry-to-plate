"""Recipe discovery tools over the synthetic recipe catalog."""

from typing import Optional

from .common import (
    PAST_MEALS_KEY,
    ToolContext,
    error,
    get_preferences_from_state,
    norm,
    norm_allergens,
    norm_list,
    ok,
    recipe_index,
    recipes,
)

MEAL_TYPES = {"breakfast", "lunch", "dinner"}


def _matches(
    recipe: dict,
    meal_type: Optional[str],
    diet: Optional[str],
    allergens: list[str],
    excluded: list[str],
    max_prep: Optional[int],
    query: Optional[str],
) -> bool:
    if meal_type and recipe["meal_type"] != meal_type:
        return False
    if diet and diet not in recipe["diet_tags"]:
        return False
    if set(allergens) & set(recipe["allergens"]):
        return False
    items = {i["item"] for i in recipe["ingredients"]}
    if any(ex in item for ex in excluded for item in items):
        return False
    if max_prep and recipe["prep_minutes"] > max_prep:
        return False
    if query:
        hay = norm(f"{recipe['name']} {recipe['cuisine']} {' '.join(items)}")
        if not all(tok in hay for tok in norm(query).split()):
            return False
    return True


def search_recipes(
    tool_context: ToolContext,
    meal_type: str = "dinner",
    diet: Optional[str] = None,
    query: Optional[str] = None,
    exclude_ingredients: Optional[list[str]] = None,
    max_prep_minutes: Optional[int] = None,
    limit: int = 10,
) -> dict:
    """Searches the recipe catalog. The user's saved allergies, diet and dislikes are ALWAYS
    applied automatically, so results are safe for the user.

    Args:
        meal_type: "breakfast", "lunch" or "dinner".
        diet: Optional extra diet filter: "vegetarian", "vegan" or "gluten_free".
        query: Optional free-text filter matched against name, cuisine and ingredients,
            e.g. "curry" or "mexican".
        exclude_ingredients: Optional extra ingredients to avoid for this search.
        max_prep_minutes: Optional maximum prep time in minutes.
        limit: Maximum number of results (1-30).

    Returns:
        A dict with status and a compact list of matching recipes (id, name, cuisine,
        prep_minutes, calories_per_serving, protein_g_per_serving, diet_tags). Recipes planned
        recently are flagged with recently_planned=true.
    """
    meal_type = norm(meal_type) if meal_type else None
    if meal_type and meal_type not in MEAL_TYPES:
        return error(f"meal_type must be one of {sorted(MEAL_TYPES)}.")
    prefs = get_preferences_from_state(tool_context.state)
    diet_filter = (norm(diet).replace(" ", "_") if diet else None) or prefs["diet"]
    allergens = norm_allergens(prefs["allergies"])
    excluded = norm_list((exclude_ingredients or []) + prefs["disliked_ingredients"])
    max_prep = max_prep_minutes or prefs["max_prep_minutes"]
    recent = set(tool_context.state.get(PAST_MEALS_KEY) or [])
    limit = max(1, min(int(limit), 30))

    results = []
    for r in recipes():
        # "vegan" recipes also satisfy "vegetarian".
        d = diet_filter
        if d == "vegetarian" and "vegan" in r["diet_tags"]:
            d = None
        if _matches(r, meal_type, d, allergens, excluded, max_prep, query):
            results.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "cuisine": r["cuisine"],
                    "prep_minutes": r["prep_minutes"],
                    "calories_per_serving": r["calories_per_serving"],
                    "protein_g_per_serving": r["protein_g_per_serving"],
                    "diet_tags": r["diet_tags"],
                    "recently_planned": r["name"] in recent,
                }
            )
    # Prefer variety: not-recently-planned first, then quicker recipes.
    results.sort(key=lambda x: (x["recently_planned"], x["prep_minutes"]))
    return ok(
        count=len(results[:limit]),
        total_matches=len(results),
        applied_filters={
            "meal_type": meal_type,
            "diet": diet_filter,
            "allergies": allergens,
            "excluded_ingredients": excluded,
            "max_prep_minutes": max_prep,
        },
        recipes=results[:limit],
    )


def get_recipe(recipe_id: str) -> dict:
    """Returns full details for one recipe: ingredients (for 2 servings), allergens, nutrition.

    Args:
        recipe_id: The recipe id returned by search_recipes, e.g. "r003".

    Returns:
        A dict with status and the full recipe.
    """
    recipe = recipe_index().get(norm(recipe_id))
    if not recipe:
        return error(f"No recipe with id '{recipe_id}'. Use search_recipes to find valid ids.")
    return ok(recipe=recipe)
