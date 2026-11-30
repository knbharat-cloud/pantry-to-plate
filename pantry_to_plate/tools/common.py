"""Shared helpers for tools: data loading, state keys and ADK ToolContext typing."""

import copy
import functools
import json
import pathlib
from typing import Any

try:  # Keep the pure-Python tool logic importable (and unit-testable) without ADK installed.
    from google.adk.tools.tool_context import ToolContext
except ImportError:  # pragma: no cover - exercised only in minimal environments
    ToolContext = Any  # type: ignore[misc,assignment]

DATA_DIR = pathlib.Path(__file__).resolve().parent.parent / "data"

# --- State keys -------------------------------------------------------------------------------
# `user:` prefixed keys are persisted per user across sessions by ADK session services.
# Un-prefixed keys live only for the current session (the plan being built).
# `temp:` keys live only for the current invocation.
PREFS_KEY = "user:preferences"
PANTRY_KEY = "user:pantry"
PAST_MEALS_KEY = "user:past_meals"
MEAL_PLAN_KEY = "meal_plan"
PLAN_EVAL_KEY = "plan_evaluation"
GROCERY_KEY = "grocery_list"
# {"invocation_id": ..., "count": n}: critic rejections in the current run (drives routing).
PLAN_REJECTIONS_KEY = "plan_rejections"
ORDERS_KEY = "user:orders"

DEFAULT_PREFERENCES: dict[str, Any] = {
    "allergies": [],
    "diet": None,  # e.g. "vegetarian", "vegan", "gluten_free"
    "disliked_ingredients": [],
    "household_size": 2,
    "weekly_budget_usd": 80.0,
    "max_prep_minutes": None,
    "calorie_target_per_meal": None,
}

MAX_PAST_MEALS = 21


@functools.lru_cache(maxsize=None)
def _load(name: str) -> Any:
    with open(DATA_DIR / name, encoding="utf-8") as f:
        return json.load(f)


def recipes() -> list[dict[str, Any]]:
    return _load("recipes.json")


def recipe_index() -> dict[str, dict[str, Any]]:
    return {r["id"]: r for r in recipes()}


def prices() -> dict[str, dict[str, Any]]:
    return _load("prices.json")


def default_pantry() -> dict[str, dict[str, Any]]:
    return copy.deepcopy(_load("default_pantry.json"))


def norm(text: str) -> str:
    return " ".join(text.strip().lower().replace("-", " ").replace("_", " ").split())


def norm_list(values: list[str] | None) -> list[str]:
    return sorted({norm(v) for v in (values or []) if v and v.strip()})


# Canonical allergen tags used in recipes.json, plus common user phrasings.
KNOWN_ALLERGENS = {"peanut", "tree nut", "dairy", "egg", "gluten", "soy", "fish", "shellfish"}
ALLERGEN_ALIASES = {
    "peanuts": "peanut", "groundnut": "peanut", "groundnuts": "peanut",
    "nut": "tree nut+peanut", "nuts": "tree nut+peanut", "tree nuts": "tree nut", "almond": "tree nut",
    "almonds": "tree nut", "milk": "dairy", "lactose": "dairy", "cheese": "dairy",
    "eggs": "egg", "wheat": "gluten", "soya": "soy", "soybean": "soy", "soybeans": "soy",
    "seafood": "shellfish", "shrimp": "shellfish", "prawns": "shellfish",
}


def norm_allergens(values: list[str] | None) -> list[str]:
    """Maps user phrasing (e.g. "Peanuts", "nuts", "milk") onto canonical allergen tags."""
    out = set()
    for v in norm_list(values):
        v = ALLERGEN_ALIASES.get(v, v)
        if v not in KNOWN_ALLERGENS and v.endswith("s") and v[:-1] in KNOWN_ALLERGENS:
            v = v[:-1]
        out.update(v.split("+"))  # e.g. "nuts" -> tree nut AND peanut, to be safe
    return sorted(out)


def get_preferences_from_state(state: Any) -> dict[str, Any]:
    prefs = dict(DEFAULT_PREFERENCES)
    prefs.update(state.get(PREFS_KEY) or {})
    return prefs


def get_pantry_from_state(state: Any) -> dict[str, dict[str, Any]]:
    pantry = state.get(PANTRY_KEY)
    if pantry is None:
        pantry = default_pantry()
        state[PANTRY_KEY] = pantry
    return copy.deepcopy(pantry)


def ok(**payload: Any) -> dict[str, Any]:
    return {"status": "success", **payload}


def error(message: str, **payload: Any) -> dict[str, Any]:
    return {"status": "error", "error_message": message, **payload}
