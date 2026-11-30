"""Pantry inventory tools (what the user already has at home)."""

from .common import PANTRY_KEY, ToolContext, error, get_pantry_from_state, norm, ok, prices


def check_pantry(tool_context: ToolContext) -> dict:
    """Lists what is currently in the user's pantry/fridge.

    Returns:
        A dict with status and items mapping ingredient name -> {"qty", "unit"}.
    """
    return ok(items=get_pantry_from_state(tool_context.state))


def update_pantry(item: str, quantity: float, tool_context: ToolContext, mode: str = "add") -> dict:
    """Adds, removes or sets the quantity of an ingredient in the pantry.

    Args:
        item: Ingredient name, e.g. "eggs" or "rice". Must be a known grocery item.
        quantity: Amount in the item's standard unit (g, ml or pcs - see the response).
        mode: "add" to increase, "remove" to decrease, or "set" to overwrite the quantity.

    Returns:
        A dict with status and the item's new quantity and unit.
    """
    name = norm(item)
    catalog = prices()
    if name not in catalog:
        close = [k for k in catalog if name in k or k in name]
        return error(f"Unknown item '{item}'.", suggestions=close[:5])
    if quantity < 0:
        return error("quantity must be >= 0.")
    mode = norm(mode)
    if mode not in {"add", "remove", "set"}:
        return error("mode must be one of add, remove, set.")
    pantry = get_pantry_from_state(tool_context.state)
    unit = catalog[name]["unit"]
    current = pantry.get(name, {"qty": 0, "unit": unit})["qty"]
    new_qty = {"add": current + quantity, "remove": current - quantity, "set": quantity}[mode]
    new_qty = max(0, round(new_qty, 2))
    if new_qty == 0:
        pantry.pop(name, None)
    else:
        pantry[name] = {"qty": new_qty, "unit": unit}
    tool_context.state[PANTRY_KEY] = pantry
    return ok(item=name, qty=new_qty, unit=unit)
