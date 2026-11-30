"""Meal plan creation, validation and approval tools (used by the planner/critic loop)."""

from typing import Optional

from .common import (
    MAX_PAST_MEALS,
    MEAL_PLAN_KEY,
    PAST_MEALS_KEY,
    PLAN_EVAL_KEY,
    PLAN_REJECTIONS_KEY,
    ToolContext,
    error,
    get_pantry_from_state,
    get_preferences_from_state,
    norm,
    norm_allergens,
    ok,
    recipe_index,
)
from .grocery import shopping_needs

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
CALORIE_TOLERANCE = 0.25  # +/- 25% around the user's per-meal target


def save_meal_plan(
    recipe_ids: list[str],
    tool_context: ToolContext,
    servings: Optional[int] = None,
) -> dict:
    """Saves (or replaces) the draft meal plan: one recipe per day, in order starting Monday.

    Args:
        recipe_ids: Recipe ids from search_recipes, one per day (1-7 items), e.g.
            ["r003", "r007", "r012"].
        servings: Servings per meal. Defaults to the user's household size.

    Returns:
        A dict with status and the saved plan (day, recipe_id, name for each meal).
    """
    if not recipe_ids:
        return error("recipe_ids must contain at least one recipe id.")
    if len(recipe_ids) > 7:
        return error("A plan can contain at most 7 meals (one per day).")
    index = recipe_index()
    unknown = [rid for rid in recipe_ids if norm(rid) not in index]
    if unknown:
        return error(f"Unknown recipe ids: {unknown}. Use search_recipes to find valid ids.")
    prefs = get_preferences_from_state(tool_context.state)
    servings = int(servings or prefs["household_size"])
    if not 1 <= servings <= 12:
        return error("servings must be between 1 and 12.")
    meals = [
        {"day": DAYS[i], "recipe_id": norm(rid), "name": index[norm(rid)]["name"]}
        for i, rid in enumerate(recipe_ids)
    ]
    plan = {"servings": servings, "meals": meals}
    tool_context.state[MEAL_PLAN_KEY] = plan
    tool_context.state[PLAN_EVAL_KEY] = None  # any previous evaluation is now stale
    return ok(plan=plan)


def check_plan(plan: dict, prefs: dict, pantry: dict, past_meals: list[str]) -> dict:
    """Pure validation of a plan against the user's constraints. Returns issues + metrics."""
    index = recipe_index()
    blocking: list[str] = []
    warnings: list[str] = []
    allergies = set(norm_allergens(prefs.get("allergies")))
    disliked = prefs.get("disliked_ingredients") or []
    diet = prefs.get("diet")
    target = prefs.get("calorie_target_per_meal")
    max_prep = prefs.get("max_prep_minutes")

    names = [m["name"] for m in plan["meals"]]
    dupes = sorted({n for n in names if names.count(n) > 1})
    if dupes:
        blocking.append(f"Duplicate meals in the plan: {dupes}. Choose distinct recipes.")

    for meal in plan["meals"]:
        r = index[meal["recipe_id"]]
        hit = allergies & set(r["allergens"])
        if hit:
            blocking.append(f"{meal['day']}: '{r['name']}' contains allergen(s) {sorted(hit)}.")
        if diet:
            ok_diet = diet in r["diet_tags"] or (diet == "vegetarian" and "vegan" in r["diet_tags"])
            if not ok_diet:
                blocking.append(f"{meal['day']}: '{r['name']}' is not {diet}.")
        items = [i["item"] for i in r["ingredients"]]
        bad = sorted({d for d in disliked for it in items if d in it})
        if bad:
            blocking.append(f"{meal['day']}: '{r['name']}' uses disliked ingredient(s) {bad}.")
        if max_prep and r["prep_minutes"] > max_prep:
            warnings.append(
                f"{meal['day']}: '{r['name']}' takes {r['prep_minutes']} min (> {max_prep})."
            )
        if target:
            kcal = r["calories_per_serving"]
            if abs(kcal - target) > target * CALORIE_TOLERANCE:
                warnings.append(
                    f"{meal['day']}: '{r['name']}' is {kcal} kcal/serving (target ~{target})."
                )
        if r["name"] in past_meals:
            warnings.append(f"{meal['day']}: '{r['name']}' was planned recently.")

    needs = shopping_needs(plan, pantry)
    budget = prefs.get("weekly_budget_usd")
    cost = needs["total_cost_usd"]
    if budget and cost > budget:
        blocking.append(
            f"Estimated grocery cost ${cost:.2f} exceeds the budget ${budget:.2f} by "
            f"${cost - budget:.2f}. Swap in cheaper recipes (e.g. lentils, beans, tofu)."
        )

    avg_kcal = round(sum(index[m["recipe_id"]]["calories_per_serving"] for m in plan["meals"])
                     / len(plan["meals"]))
    return {
        "is_valid": not blocking,
        "blocking_issues": blocking,
        "warnings": warnings,
        "metrics": {
            "meals": len(plan["meals"]),
            "servings": plan["servings"],
            "estimated_cost_usd": cost,
            "budget_usd": budget,
            "avg_calories_per_serving": avg_kcal,
        },
    }


def evaluate_plan(tool_context: ToolContext) -> dict:
    """Checks the current draft meal plan against the user's allergies, diet, dislikes,
    budget, prep-time and calorie targets, and recent meals.

    Returns:
        A dict with status, is_valid, blocking_issues (must be fixed), warnings (nice to fix)
        and metrics (estimated cost, budget, average calories).
    """
    plan = tool_context.state.get(MEAL_PLAN_KEY)
    if not plan:
        return error("There is no meal plan yet. The planner must call save_meal_plan first.")
    result = check_plan(
        plan,
        get_preferences_from_state(tool_context.state),
        get_pantry_from_state(tool_context.state),
        list(tool_context.state.get(PAST_MEALS_KEY) or []),
    )
    tool_context.state[PLAN_EVAL_KEY] = result
    if not result["is_valid"]:
        # Track rejections per invocation so the router can escalate the planner's model.
        invocation_id = getattr(tool_context, "invocation_id", None)
        previous = tool_context.state.get(PLAN_REJECTIONS_KEY) or {}
        count = previous.get("count", 0) + 1 if previous.get("invocation_id") == invocation_id else 1
        tool_context.state[PLAN_REJECTIONS_KEY] = {"invocation_id": invocation_id, "count": count}
    return ok(**result)


def approve_plan(tool_context: ToolContext) -> dict:
    """Approves the current meal plan and ends the refinement loop. Only call this after
    evaluate_plan returned is_valid=true for the current plan.

    Returns:
        A dict with status and the approved plan, or an error if the plan is not valid.
    """
    plan = tool_context.state.get(MEAL_PLAN_KEY)
    evaluation = tool_context.state.get(PLAN_EVAL_KEY)
    if not plan:
        return error("There is no meal plan to approve.")
    if not evaluation:
        return error("Call evaluate_plan on the current plan before approving it.")
    if not evaluation["is_valid"]:
        return error("The plan has blocking issues.", blocking_issues=evaluation["blocking_issues"])
    past = list(tool_context.state.get(PAST_MEALS_KEY) or [])
    past.extend(m["name"] for m in plan["meals"])
    tool_context.state[PAST_MEALS_KEY] = past[-MAX_PAST_MEALS:]
    plan = {**plan, "approved": True}
    tool_context.state[MEAL_PLAN_KEY] = plan
    # Escalating tells the enclosing LoopAgent to stop iterating.
    tool_context.actions.escalate = True
    return ok(plan=plan)
