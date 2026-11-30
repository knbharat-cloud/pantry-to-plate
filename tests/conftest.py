"""Shared fixtures for offline tests. These tests never call Gemini and do not need google-adk."""

import importlib.util
import pathlib
import sys
import types
from typing import Any

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# If google-adk is not installed, register `pantry_to_plate` as a bare package so importing
# `pantry_to_plate.tools` does not execute the package __init__ (which may import the ADK agent).
if "pantry_to_plate" not in sys.modules and importlib.util.find_spec("google.adk") is None:
    _pkg = types.ModuleType("pantry_to_plate")
    _pkg.__path__ = [str(ROOT / "pantry_to_plate")]
    sys.modules["pantry_to_plate"] = _pkg


class FakeToolContext:
    """Minimal stand-in for google.adk.tools.ToolContext: a dict state and an actions object."""

    def __init__(self, state: dict[str, Any] | None = None):
        self.state: dict[str, Any] = dict(state or {})
        self.actions = types.SimpleNamespace(escalate=False)


@pytest.fixture
def ctx() -> FakeToolContext:
    """A fresh tool context with empty state (default preferences and default pantry)."""
    return FakeToolContext()


@pytest.fixture
def empty_pantry_ctx() -> FakeToolContext:
    """A tool context whose pantry is explicitly empty, so nothing is subtracted."""
    return FakeToolContext({"user:pantry": {}})
