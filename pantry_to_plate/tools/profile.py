"""User preference tools (long-lived, `user:`-scoped state)."""

from typing import Optional

from .common import (
    PAST_MEALS_KEY,
    PREFS_KEY,
    ToolContext,
    error,
    get_preferences_from_state,
    norm,
    norm_allergens,
    norm_list,
    ok,
)

VALID_DIETS = {"vegetarian", "vegan", "gluten free"}


def save_preferences(
    tool_context: ToolContext,
    allergies: Optional[list[str]] = None,
    diet: Optional[str] = None,
    disliked_ingredients: Optional[list[str]] = None,
    household_size: Optional[int] = None,
    weekly_budget_usd: Optional[float] = None,
    max_prep_minutes: Optional[int] = None,
    calorie_target_per_meal: Optional[int] = None,
) -> dict:
    """Saves or updates the user's food preferences so they are remembered across sessions.

    Only the fields you pass are changed; omitted fields keep their previous values.

    Args:
        allergies: Allergens to always avoid, e.g. ["peanut", "shellfish", "dairy", "gluten"].
        diet: One of "vegetarian", "vegan", "gluten_free", or "none" to clear it.
        disliked_ingredients: Ingredients the user does not want, e.g. ["mushrooms"].
        household_size: Number of people eating each meal (1-12).
        weekly_budget_usd: Grocery budget in US dollars for the plan (must be > 0).
        max_prep_minutes: Maximum preparation time per recipe in minutes.
        calorie_target_per_meal: Approximate calories per serving the user is aiming for.

    Returns:
        A dict with status and the full, updated preferences.
    """
    prefs = get_preferences_from_state(tool_context.state)
    if allergies is not None:
        prefs["allergies"] = norm_allergens(allergies)
    if diet is not None:
        d = norm(diet)
        if d in {"none", "", "omnivore", "no preference"}:
            prefs["diet"] = None
        elif d in VALID_DIETS:
            prefs["diet"] = d.replace(" ", "_")
        else:
            return error(f"Unknown diet '{diet}'. Use vegetarian, vegan, gluten_free or none.")
    if disliked_ingredients is not None:
        prefs["disliked_ingredients"] = norm_list(disliked_ingredients)
    if household_size is not None:
        if not 1 <= int(household_size) <= 12:
            return error("household_size must be between 1 and 12.")
        prefs["household_size"] = int(household_size)
    if weekly_budget_usd is not None:
        if float(weekly_budget_usd) <= 0:
            return error("weekly_budget_usd must be greater than 0.")
        prefs["weekly_budget_usd"] = round(float(weekly_budget_usd), 2)
    if max_prep_minutes is not None:
        prefs["max_prep_minutes"] = int(max_prep_minutes) if max_prep_minutes > 0 else None
    if calorie_target_per_meal is not None:
        prefs["calorie_target_per_meal"] = (
            int(calorie_target_per_meal) if calorie_target_per_meal > 0 else None
        )
    tool_context.state[PREFS_KEY] = prefs
    return ok(preferences=prefs)


def get_preferences(tool_context: ToolContext) -> dict:
    """Returns the user's saved food preferences and recently planned meals.

    Returns:
        A dict with status, preferences (allergies, diet, budget, household size, ...) and
        recent_meals (names of meals planned before, used to avoid repeats).
    """
    return ok(
        preferences=get_preferences_from_state(tool_context.state),
        recent_meals=list(tool_context.state.get(PAST_MEALS_KEY) or []),
    )
