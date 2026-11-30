"""Grocery ordering with human-in-the-loop (HITL) approval.

``place_grocery_order`` spends (synthetic) money, so the agent wires it as
``FunctionTool(place_grocery_order, require_confirmation=True)``: ADK pauses the run and emits an
``adk_request_confirmation`` event; the tool only executes after the user approves it (CLI prompt,
ADK web UI dialog, or a FunctionResponse ``{"confirmed": true}`` over the API).

``allergy_removal_needs_confirmation`` is a *dynamic* HITL policy for ``save_preferences``: removing
a previously saved allergy is safety-critical, so the user must confirm it explicitly.
"""

import hashlib
import json
from typing import Any, Optional

from .common import (
    GROCERY_KEY,
    MEAL_PLAN_KEY,
    ORDERS_KEY,
    ToolContext,
    error,
    get_pantry_from_state,
    get_preferences_from_state,
    norm,
    norm_allergens,
    ok,
)
from .grocery import shopping_needs

DELIVERY_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
DEMO_STORE = "FreshMart (synthetic demo store)"
MAX_ORDERS_KEPT = 10


def place_grocery_order(tool_context: ToolContext, delivery_day: str = "Saturday") -> dict:
    """Places the grocery order for the current approved meal plan with the demo store.

    This action spends money, so the user is always asked to approve it before it runs.
    Only call it when the user explicitly asks to order or buy the groceries.

    Args:
        delivery_day: Preferred delivery day of the week, e.g. "Saturday".

    Returns:
        A dict with status and the order (order_id, delivery_day, item_count, total_cost_usd).
    """
    plan = tool_context.state.get(MEAL_PLAN_KEY)
    if not plan or not plan.get("approved"):
        return error("There is no approved meal plan yet. Ask me to plan your meals first.")
    day = norm(delivery_day).title()
    if day not in DELIVERY_DAYS:
        return error(f"delivery_day must be a day of the week, e.g. {DELIVERY_DAYS[5]}.")
    grocery = tool_context.state.get(GROCERY_KEY) or shopping_needs(
        plan, get_pantry_from_state(tool_context.state))
    items = [item for aisle in grocery["by_aisle"].values() for item in aisle]
    if not items:
        return error("Nothing to order: your pantry already covers this plan.")
    fingerprint = json.dumps([plan["meals"], items, day], sort_keys=True, default=str)
    order = {
        "order_id": "ord-" + hashlib.sha256(fingerprint.encode()).hexdigest()[:10],
        "store": DEMO_STORE,
        "delivery_day": day,
        "item_count": len(items),
        "total_cost_usd": grocery["total_cost_usd"],
        "meals": [m["name"] for m in plan["meals"]],
        "status": "placed",
    }
    orders = list(tool_context.state.get(ORDERS_KEY) or [])
    orders.append(order)
    tool_context.state[ORDERS_KEY] = orders[-MAX_ORDERS_KEPT:]
    return ok(order=order, note="Synthetic demo order - nothing was actually purchased.")


def list_orders(tool_context: ToolContext) -> dict:
    """Lists the user's recent (synthetic) grocery orders, newest last.

    Returns:
        A dict with status and orders.
    """
    return ok(orders=list(tool_context.state.get(ORDERS_KEY) or []))


def allergy_removal_needs_confirmation(
    allergies: Optional[list[str]] = None,
    tool_context: Optional[ToolContext] = None,
    **_: Any,
) -> bool:
    """HITL policy for save_preferences: confirm when a saved allergy would be removed."""
    if allergies is None or tool_context is None:
        return False
    current = set(get_preferences_from_state(tool_context.state)["allergies"])
    return bool(current - set(norm_allergens(allergies)))
