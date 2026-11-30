"""Pantry-to-Plate: a multi-agent meal planner and grocery list builder built with Google ADK."""

try:
    from . import agent  # noqa: F401  (exposes `agent.root_agent` for `adk web` / `adk run`)
except ModuleNotFoundError as exc:  # pragma: no cover
    # Allow the pure-Python tools to be imported (e.g. offline unit tests) without google-adk.
    if not (exc.name or "").startswith("google"):
        raise
