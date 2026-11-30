"""Offline walkthrough of the tool layer (no LLM, no API key needed).

Mimics what the agents do: save preferences -> search -> save plan -> evaluate/fix -> approve ->
grocery list. Handy for demos and for sanity-checking the synthetic data.

    python scripts/offline_demo.py
"""

import json
import pathlib
import sys
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from pantry_to_plate.tools import (  # noqa: E402
    approve_plan,
    build_grocery_list,
    estimate_cost,
    evaluate_plan,
    find_cheaper_swaps,
    nutrition_report,
    place_grocery_order,
    save_meal_plan,
    save_preferences,
    search_recipes,
)


class Ctx:
    def __init__(self) -> None:
        self.state: dict = {}
        self.actions = SimpleNamespace(escalate=False)
        self.invocation_id = "demo-invocation"


def show(title: str, payload: dict) -> None:
    print(f"\n=== {title} ===")
    print(json.dumps(payload, indent=2)[:1500])


def main() -> None:
    ctx = Ctx()
    show("save_preferences", save_preferences(
        ctx, allergies=["peanuts"], household_size=2, weekly_budget_usd=25))
    found = search_recipes(ctx, meal_type="dinner", limit=5)
    show("search_recipes", found)

    # Deliberately expensive first draft (salmon + shrimp) to show the critic loop.
    save_meal_plan(["r005", "r030", "r001"], ctx)
    first = evaluate_plan(ctx)
    show("evaluate_plan (draft 1)", first)
    show("approve_plan (draft 1)", approve_plan(ctx))

    cheap = [r["id"] for r in found["recipes"]][:3]
    save_meal_plan(cheap, ctx)
    show("evaluate_plan (draft 2)", evaluate_plan(ctx))
    show("approve_plan (draft 2)", approve_plan(ctx))
    print("loop escalate flag:", ctx.actions.escalate)
    show("nutrition_report (parallel analyst)", nutrition_report(ctx))
    show("find_cheaper_swaps (parallel analyst)", find_cheaper_swaps(ctx))
    show("build_grocery_list", build_grocery_list(ctx))
    show("estimate_cost", estimate_cost(ctx))
    # In the real agent this call is gated by human approval (require_confirmation=True).
    show("place_grocery_order (after human approval)", place_grocery_order(ctx, "Saturday"))


if __name__ == "__main__":
    main()
