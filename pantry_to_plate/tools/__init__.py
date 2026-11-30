"""Function tools exposed to the Pantry-to-Plate agents."""

from .grocery import build_grocery_list, estimate_cost
from .insights import find_cheaper_swaps, nutrition_report
from .order import allergy_removal_needs_confirmation, list_orders, place_grocery_order
from .pantry import check_pantry, update_pantry
from .planning import approve_plan, evaluate_plan, save_meal_plan
from .profile import get_preferences, save_preferences
from .recipes import get_recipe, search_recipes

__all__ = [
    "allergy_removal_needs_confirmation",
    "find_cheaper_swaps",
    "list_orders",
    "nutrition_report",
    "place_grocery_order",
    "approve_plan",
    "build_grocery_list",
    "check_pantry",
    "estimate_cost",
    "evaluate_plan",
    "get_preferences",
    "get_recipe",
    "save_meal_plan",
    "save_preferences",
    "search_recipes",
    "update_pantry",
]
